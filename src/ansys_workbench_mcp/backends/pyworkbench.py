"""Optional PyWorkbench (gRPC) backend."""

from __future__ import annotations

import inspect
import json
import time
import uuid
from pathlib import Path

from .. import scripts
from ..config import Settings
from ..install import AnsysInstall


class PyWorkbenchBackend:
    name = "pyworkbench"

    def __init__(self, install: AnsysInstall | None, settings: Settings, show_gui: bool = False):
        self.install = install
        self.settings = settings
        self.show_gui = show_gui
        self.wb = None
        self.started_at: float | None = None
        self.session_dir: Path | None = None

    @property
    def tmp_dir(self) -> Path:
        return self.session_dir / "tmp"

    def new_temp_path(self, prefix: str, suffix: str) -> str:
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        return str(self.tmp_dir / ("%s_%s%s" % (prefix, uuid.uuid4().hex[:10], suffix)))

    def start(self) -> dict:
        try:
            from ansys.workbench.core import launch_workbench
        except ImportError as e:
            raise RuntimeError("PyWorkbench is not installed: pip install ansys-workbench-core") from e
        self.settings.ensure_dirs()
        self.session_dir = self.settings.workdir / "sessions" / ("pywb-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"),
                                                                                uuid.uuid4().hex[:6]))
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        kwargs = {"show_gui": self.show_gui, "client_workdir": str(self.session_dir),
                  "server_workdir": str(self.session_dir / "server")}
        (self.session_dir / "server").mkdir(exist_ok=True)
        params = inspect.signature(launch_workbench).parameters
        if self.install and self.install.version:
            if "version" in params:
                kwargs["version"] = self.install.version
            elif "release" in params:
                kwargs["release"] = self.install.version
        kwargs = {k: v for k, v in kwargs.items() if k in params}
        self.wb = launch_workbench(**kwargs)
        self.started_at = time.time()
        return self.status()

    def is_alive(self) -> bool:
        return self.wb is not None

    def status(self) -> dict:
        return {
            "backend": self.name,
            "alive": self.is_alive(),
            "show_gui": self.show_gui,
            "session_dir": str(self.session_dir) if self.session_dir else None,
            "uptime_s": round(time.time() - self.started_at, 1) if self.started_at else None,
            "install": self.install.to_dict() if self.install else None,
        }

    def run(self, code: str, args: dict | None = None, label: str = "", timeout: float | None = None,
            shutdown: bool = False) -> dict:
        if self.wb is None:
            raise RuntimeError("PyWorkbench session not started")
        rid = uuid.uuid4().hex[:8]
        out = self.wb.run_script_string(scripts.pyworkbench_script(code, args, rid))
        if not out:
            return {"ok": False, "error": "PyWorkbench returned no output for '%s'" % label}
        try:
            return json.loads(out)
        except json.JSONDecodeError:
            return {"ok": True, "result": out}

    def stop(self, save: bool = False, force: bool = False) -> dict:
        saved = None
        if self.wb is not None:
            if save and not force:
                try:
                    resp = self.run("_mcp_result = mcp_save_project() if mcp_project_file() else None")
                    saved = resp.get("result")
                except Exception:
                    pass
            for attr in ("exit", "stop"):
                fn = getattr(self.wb, attr, None)
                if callable(fn):
                    try:
                        fn()
                        break
                    except Exception:
                        continue
            launcher = getattr(self.wb, "_launcher", None)
            if launcher is not None and hasattr(launcher, "exit"):
                try:
                    launcher.exit()
                except Exception:
                    pass
        self.wb = None
        return {"stopped": True, "saved": saved}
