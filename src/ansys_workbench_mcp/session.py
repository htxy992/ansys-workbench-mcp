"""Session (one Workbench instance) and job (long-running call) management."""

from __future__ import annotations

import logging
import queue
import threading
import time
import uuid
from collections import OrderedDict
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any, Callable

import anyio

from . import scripts
from .backends import ScriptError, unwrap
from .backends.bridge import BridgeBackend
from .backends.pyworkbench import PyWorkbenchBackend
from .config import Settings
from .install import pick_installation

log = logging.getLogger("ansys_workbench_mcp")


@dataclass
class Job:
    id: str
    label: str
    queue: str
    future: Future
    created: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None

    def summary(self) -> dict:
        now = time.time()
        if self.future.done():
            state = "failed" if self.future.exception() else "done"
        elif self.started:
            state = "running"
        else:
            state = "queued"
        d = {"job_id": self.id, "label": self.label, "state": state,
             "age_s": round(now - self.created, 1)}
        if self.started:
            d["run_s"] = round((self.finished or now) - self.started, 1)
        return d


class _DaemonExecutor:
    """Like ThreadPoolExecutor, but with daemon threads so a running solve never blocks
    the MCP server from exiting when the client closes."""

    def __init__(self, workers: int, name: str) -> None:
        self._q: "queue.Queue[tuple[Future, Callable[[], Any]]]" = queue.Queue()
        for i in range(workers):
            threading.Thread(target=self._loop, name="%s-%d" % (name, i), daemon=True).start()

    def submit(self, fn: Callable[[], Any]) -> Future:
        fut: Future = Future()
        self._q.put((fut, fn))
        return fut

    def _loop(self) -> None:
        while True:
            fut, fn = self._q.get()
            if not fut.set_running_or_notify_cancel():
                continue
            try:
                fut.set_result(fn())
            except BaseException as e:  # noqa: BLE001 - delivered to the caller via the future
                fut.set_exception(e)


class JobManager:
    """Serialises all Workbench calls on one worker thread; aux work runs separately."""

    def __init__(self) -> None:
        self._pools = {
            "wb": _DaemonExecutor(1, "wb"),
            "aux": _DaemonExecutor(2, "aux"),
        }
        self.jobs: "OrderedDict[str, Job]" = OrderedDict()
        self._lock = threading.Lock()

    def submit(self, label: str, fn: Callable[[], Any], queue: str = "wb") -> Job:
        job = Job(uuid.uuid4().hex[:8], label, queue, Future())

        def runner():
            job.started = time.time()
            try:
                return fn()
            finally:
                job.finished = time.time()

        with self._lock:
            job.future = self._pools[queue].submit(runner)
            self.jobs[job.id] = job
            while len(self.jobs) > 200:
                self.jobs.popitem(last=False)
        return job

    def get(self, job_id: str) -> Job:
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError("Unknown job id '%s' (jobs are forgotten when the MCP server restarts)" % job_id)
        return job

    def pending(self, queue: str = "wb") -> list[Job]:
        return [j for j in self.jobs.values() if j.queue == queue and not j.future.done()]

    async def wait(self, job: Job, seconds: float) -> bool:
        deadline = time.monotonic() + max(0.0, seconds)
        while not job.future.done():
            if time.monotonic() >= deadline:
                return False
            await anyio.sleep(0.15)
        return True


class SessionManager:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.backend = None
        self._lock = threading.RLock()

    # worker thread only
    def start(self, backend: str | None = None, version: str | None = None, show_gui: bool | None = None,
              attach: bool | None = None) -> dict:
        with self._lock:
            if self.backend is not None and self.backend.is_alive():
                st = self.backend.status()
                st["note"] = "A session is already running; stop it first to change backend/GUI settings."
                return st
            backend = (backend or self.settings.backend or "bridge").lower()
            show_gui = self.settings.show_gui if show_gui is None else show_gui
            attach = self.settings.attach_existing if attach is None else attach
            if backend == "bridge" and attach:
                d = BridgeBackend.find_attachable(self.settings)
                if d is not None:
                    try:
                        b = BridgeBackend(None, self.settings, show_gui=False, session_dir=d)
                        st = b.attach()
                        self.backend = b
                        st["note"] = "Re-attached to a Workbench session that was still running."
                        return st
                    except Exception as e:
                        log.warning("could not attach to %s: %s", d, e)
            install = pick_installation(version or self.settings.version or None)
            if backend == "bridge":
                b = BridgeBackend(install, self.settings, show_gui=show_gui)
            elif backend in ("pyworkbench", "pywb", "grpc"):
                b = PyWorkbenchBackend(install, self.settings, show_gui=show_gui)
            else:
                raise ValueError("backend must be 'bridge' or 'pyworkbench'")
            st = b.start()
            self.backend = b
            return st

    def ensure(self):
        with self._lock:
            if self.backend is None or not self.backend.is_alive():
                self.start()
            return self.backend

    def stop(self, save: bool = True, force: bool = False) -> dict:
        with self._lock:
            if self.backend is None:
                return {"stopped": False, "note": "no session"}
            try:
                res = self.backend.stop(save=save, force=force)
            finally:
                self.backend = None
            return res

    def status(self) -> dict:
        if self.backend is None:
            return {"running": False}
        st = self.backend.status()
        st["running"] = st.get("alive", False)
        return st

    def run_wb(self, code: str, args: dict | None = None, label: str = "") -> Any:
        b = self.ensure()
        resp = b.run(code, args, label=label)
        result = unwrap(resp, "Workbench")
        out = (resp.get("stdout") or "").strip()
        if out:
            if isinstance(result, dict):
                result = dict(result)
                result.setdefault("_stdout", out)
            else:
                result = {"result": result, "_stdout": out}
        return result

    def run_mech(self, code: str, args: dict | None = None, system: str | None = None,
                 component: str = "Model", label: str = "", edit: bool | None = None) -> Any:
        b = self.ensure()
        out_path = b.new_temp_path("mech", ".json")
        script = scripts.mech_script(code, args, out_path, self.settings.student_node_limit)
        mresp = self.run_wb(
            "_mcp_result = mcp_mech_send(**_mcp_args)",
            {"system": system, "component": component, "script": script, "out_path": out_path, "edit": edit},
            label=label or "mechanical",
        )
        if isinstance(mresp, dict) and "_stdout" in mresp and "ok" not in mresp:
            mresp = mresp.get("result", mresp)
        if not isinstance(mresp, dict):
            raise ScriptError("Mechanical", {"error": "unexpected reply: %r" % (mresp,)})
        result = unwrap(mresp, "Mechanical")
        out = (mresp.get("stdout") or "").strip()
        if out:
            if isinstance(result, dict):
                result = dict(result)
                result.setdefault("_stdout", out)
            else:
                result = {"result": result, "_stdout": out}
        return result

    def temp_path(self, prefix: str, suffix: str) -> str:
        return self.ensure().new_temp_path(prefix, suffix)
