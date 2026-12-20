from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class Settings:
    workdir: Path = field(
        default_factory=lambda: Path(os.environ.get("ANSYS_MCP_WORKDIR", str(Path.home() / "AnsysMCP"))).expanduser()
    )
    version: str = field(default_factory=lambda: os.environ.get("ANSYS_MCP_VERSION", "").strip())
    backend: str = field(default_factory=lambda: os.environ.get("ANSYS_MCP_BACKEND", "bridge").strip().lower())
    show_gui: bool = field(default_factory=lambda: _env_bool("ANSYS_MCP_SHOW_GUI", False))
    gui_pump: bool = field(default_factory=lambda: _env_bool("ANSYS_MCP_GUI_PUMP", True))
    max_wait: float = field(default_factory=lambda: _env_float("ANSYS_MCP_MAX_WAIT", 45.0))
    startup_timeout: float = field(default_factory=lambda: _env_float("ANSYS_MCP_STARTUP_TIMEOUT", 900.0))
    request_timeout: float = field(default_factory=lambda: _env_float("ANSYS_MCP_REQUEST_TIMEOUT", 6 * 3600.0))
    # save_close | close | keep
    on_exit: str = field(default_factory=lambda: os.environ.get("ANSYS_MCP_ON_EXIT", "save_close").strip().lower())
    attach_existing: bool = field(default_factory=lambda: _env_bool("ANSYS_MCP_ATTACH", True))
    student_node_limit: int = field(default_factory=lambda: _env_int("ANSYS_MCP_NODE_LIMIT", 128000))
    student_cell_limit: int = field(default_factory=lambda: _env_int("ANSYS_MCP_CELL_LIMIT", 1000000))

    def ensure_dirs(self) -> None:
        for sub in ("sessions", "exports", "scripts", "apdl"):
            (self.workdir / sub).mkdir(parents=True, exist_ok=True)

    @property
    def exports_dir(self) -> Path:
        return self.workdir / "exports"


settings = Settings()
