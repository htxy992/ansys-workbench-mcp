"""File-bridge backend: a journal inside RunWB2 executes request files."""

from __future__ import annotations

import itertools
import json
import os
import signal
import subprocess
import time
import uuid
from pathlib import Path

from .. import scripts
from ..config import Settings
from ..install import IS_WINDOWS, AnsysInstall

HEARTBEAT_STALE_S = 20.0
_counter = itertools.count(1)


def _read_json(path: Path):
    for _ in range(20):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (json.JSONDecodeError, PermissionError, OSError):
            time.sleep(0.05)
    return None


def _write_json_atomic(path: Path, obj) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj), encoding="utf-8")
    for _ in range(50):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05)
    raise OSError("could not write %s" % path)


def _tail(path: Path, n: int = 40) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines[-n:])
    except OSError:
        return ""


class BridgeBackend:
    name = "bridge"

    def __init__(self, install: AnsysInstall | None, settings: Settings, show_gui: bool = False,
                 session_dir: Path | None = None):
        self.install = install
        self.settings = settings
        self.show_gui = show_gui
        self.session_dir = Path(session_dir) if session_dir else None
        self.proc: subprocess.Popen | None = None
        self.pid: int | None = None
        self.started_at: float | None = None
        self.ready_info: dict | None = None
        self.attached = False

    @property
    def req_dir(self) -> Path:
        return self.session_dir / "requests"

    @property
    def resp_dir(self) -> Path:
        return self.session_dir / "responses"

    @property
    def tmp_dir(self) -> Path:
        return self.session_dir / "tmp"

    @property
    def log_path(self) -> Path:
        return self.session_dir / "workbench_console.log"

    def new_temp_path(self, prefix: str, suffix: str) -> str:
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        return str(self.tmp_dir / ("%s_%s%s" % (prefix, uuid.uuid4().hex[:10], suffix)))

    @staticmethod
    def find_attachable(settings: Settings) -> Path | None:
        """A session folder from an earlier server run whose bridge is still alive and idle/busy."""
        root = settings.workdir / "sessions"
        if not root.is_dir():
            return None
        best = None
        for d in root.iterdir():
            st = _read_json(d / "status.json") if d.is_dir() else None
            if not st or st.get("state") in ("stopped", None):
                continue
            if not (d / "ready.json").exists() or (d / "shutdown_requested").exists():
                continue
            if time.time() - float(st.get("time", 0)) > HEARTBEAT_STALE_S:
                continue
            if best is None or d.stat().st_mtime > best.stat().st_mtime:
                best = d
        return best

    def attach(self) -> dict:
        self.ready_info = _read_json(self.session_dir / "ready.json")
        if not self.ready_info:
            raise RuntimeError("session %s is not ready" % self.session_dir)
        self.pid = self.ready_info.get("pid")
        self.started_at = self.ready_info.get("time")
        self.attached = True
        if not self.is_alive():
            raise RuntimeError("bridge in %s is not alive" % self.session_dir)
        return self.status()

    def start(self) -> dict:
        if self.install is None or not self.install.runwb2:
            raise RuntimeError("No RunWB2 executable configured")
        self.settings.ensure_dirs()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.session_dir = self.settings.workdir / "sessions" / ("%s-%s" % (stamp, uuid.uuid4().hex[:6]))
        for d in (self.session_dir, self.req_dir, self.resp_dir, self.tmp_dir):
            d.mkdir(parents=True, exist_ok=True)
        helpers = self.session_dir / "wb_helpers.py"
        helpers.write_text(scripts.wb_helpers_source(), encoding="utf-8")
        journal = self.session_dir / "mcp_bridge.wbjn"
        journal.write_text(
            scripts.bridge_journal(str(self.session_dir), str(helpers), self.show_gui and self.settings.gui_pump),
            encoding="utf-8",
        )
        cmd = [self.install.runwb2, "-I" if self.show_gui else "-B", "-R", str(journal)]
        flags = 0
        if IS_WINDOWS:
            flags |= 0x00000200  # CREATE_NEW_PROCESS_GROUP
            if not self.show_gui:
                flags |= 0x08000000  # CREATE_NO_WINDOW
        log = open(self.log_path, "ab")
        self.proc = subprocess.Popen(
            cmd, cwd=str(self.session_dir), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            creationflags=flags,
        )
        log.close()
        self.pid = self.proc.pid
        self.started_at = time.time()
        (self.session_dir / "launch.json").write_text(json.dumps({"cmd": cmd, "pid": self.proc.pid}), encoding="utf-8")
        self._wait_ready()
        return self.status()

    def _wait_ready(self) -> None:
        deadline = time.time() + self.settings.startup_timeout
        exited_at = None
        ready = self.session_dir / "ready.json"
        while time.time() < deadline:
            if ready.exists():
                self.ready_info = _read_json(ready)
                if self.ready_info:
                    if self.ready_info.get("pid"):
                        self.pid = self.ready_info["pid"]
                    if self.ready_info.get("helpers_error"):
                        raise RuntimeError("Workbench started but the MCP helpers failed to load:\n"
                                           + self.ready_info["helpers_error"])
                    return
            if self.proc is not None and self.proc.poll() is not None:
                code = self.proc.returncode
                if code not in (0, None):
                    raise RuntimeError("Workbench exited with code %s before the bridge was ready.\n%s"
                                       % (code, _tail(self.log_path)))
                # RunWB2 can exit after spawning the real process
                exited_at = exited_at or time.time()
                if time.time() - exited_at > 180:
                    raise RuntimeError("Workbench launcher exited and the bridge never became ready.\n%s"
                                       % _tail(self.log_path))
            time.sleep(0.5)
        raise RuntimeError("Timed out after %.0f s waiting for Workbench to start. Log tail:\n%s"
                           % (self.settings.startup_timeout, _tail(self.log_path)))

    def heartbeat(self) -> dict | None:
        if not self.session_dir:
            return None
        return _read_json(self.session_dir / "status.json")

    def is_alive(self) -> bool:
        hb = self.heartbeat()
        if hb:
            if hb.get("state") == "stopped":
                return False
            if time.time() - float(hb.get("time", 0)) < HEARTBEAT_STALE_S:
                return True
        if self.proc is not None and self.proc.poll() is None:
            return self.ready_info is None or hb is None
        return False

    def status(self) -> dict:
        hb = self.heartbeat() or {}
        return {
            "backend": self.name,
            "alive": self.is_alive(),
            "attached_to_existing": self.attached,
            "show_gui": self.show_gui,
            "session_dir": str(self.session_dir) if self.session_dir else None,
            "pid": self.pid,
            "bridge_state": hb.get("state"),
            "busy_with": hb.get("label") if hb.get("state") == "busy" else None,
            "busy_for_s": round(time.time() - hb["since"], 1) if hb.get("state") == "busy" and hb.get("since") else None,
            "uptime_s": round(time.time() - self.started_at, 1) if self.started_at else None,
            "workbench_python": (self.ready_info or {}).get("python"),
            "install": self.install.to_dict() if self.install else None,
        }

    def run(self, code: str, args: dict | None = None, label: str = "", timeout: float | None = None,
            shutdown: bool = False) -> dict:
        if self.session_dir is None:
            raise RuntimeError("bridge not started")
        rid = "%06d_%s" % (next(_counter), uuid.uuid4().hex[:8])
        req = {"id": rid, "code": code, "args": args or {}, "label": label, "shutdown": shutdown}
        _write_json_atomic(self.req_dir / (rid + ".json"), req)
        resp_path = self.resp_dir / (rid + ".json")
        timeout = timeout or self.settings.request_timeout
        deadline = time.time() + timeout
        delay = 0.05
        last_alive_check = time.time()
        while True:
            if resp_path.exists():
                resp = _read_json(resp_path)
                if resp is not None:
                    try:
                        resp_path.unlink()
                    except OSError:
                        pass
                    return resp
            now = time.time()
            if now > deadline:
                raise TimeoutError("No answer from Workbench within %.0f s for '%s'" % (timeout, label or rid))
            if now - last_alive_check > 3.0:
                last_alive_check = now
                if not self.is_alive():
                    if shutdown:
                        return {"ok": True, "result": {"stopped": True}}
                    raise RuntimeError("Workbench is no longer running (session %s). Log tail:\n%s"
                                       % (self.session_dir, _tail(self.log_path)))
            time.sleep(delay)
            delay = min(delay * 1.5, 0.5)

    def stop(self, save: bool = False, force: bool = False) -> dict:
        result = {"stopped": False, "saved": None}
        if not force and self.is_alive():
            code = (
                "_mcp_result = {'saved': None}\n"
                "if _mcp_args.get('save') and mcp_project_file():\n"
                "    Save(Overwrite=True)\n"
                "    _mcp_result['saved'] = mcp_project_file()\n"
            )
            try:
                resp = self.run(code, {"save": save}, label="shutdown", timeout=600, shutdown=True)
                result["saved"] = (resp.get("result") or {}).get("saved")
                result["stopped"] = True
            except Exception as e:  # fall through to kill
                result["graceful_error"] = str(e)
        if not self.show_gui or force:
            for _ in range(60):
                if self.proc is None or self.proc.poll() is not None:
                    break
                time.sleep(0.5)
            if force or (self.proc is not None and self.proc.poll() is None):
                self._kill()
        result["stopped"] = True
        return result

    def _kill(self) -> None:
        pids = [p for p in {self.pid, self.proc.pid if self.proc else None} if p]
        for pid in pids:
            try:
                if IS_WINDOWS:
                    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=60)
                else:
                    os.kill(pid, signal.SIGTERM)
            except Exception:
                pass
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.kill()
            except Exception:
                pass
