"""Backends execute Workbench journal code and return the bridge response dict."""

from __future__ import annotations

from typing import Any, Protocol


class ScriptError(RuntimeError):
    """Raised when code inside Workbench or Mechanical raised an exception."""

    def __init__(self, where: str, resp: dict):
        self.where = where
        self.resp = resp
        tb = (resp.get("traceback") or "").strip().splitlines()
        tb_tail = "\n".join(tb[-25:])
        out = (resp.get("stdout") or "").strip()
        msg = "%s error: %s" % (where, resp.get("error") or "unknown error")
        if tb_tail:
            msg += "\n--- traceback (tail) ---\n" + tb_tail
        if out:
            msg += "\n--- stdout ---\n" + out[-3000:]
        super().__init__(msg)


class Backend(Protocol):
    name: str

    def start(self) -> dict: ...

    def run(self, code: str, args: dict | None = None, label: str = "", timeout: float | None = None) -> dict: ...

    def status(self) -> dict: ...

    def stop(self, save: bool = False, force: bool = False) -> dict: ...


def unwrap(resp: dict, where: str = "Workbench") -> Any:
    if not resp.get("ok"):
        raise ScriptError(where, resp)
    return resp.get("result")
