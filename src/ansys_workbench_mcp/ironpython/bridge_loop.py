# -*- coding: utf-8 -*-
import threading

_MCP_REQ_DIR = os.path.join(_MCP_SESSION_DIR, "requests")
_MCP_RESP_DIR = os.path.join(_MCP_SESSION_DIR, "responses")
_MCP_STATE = {"state": "starting", "request": None, "label": None, "since": time.time(), "stop": False}

for _d in (_MCP_REQ_DIR, _MCP_RESP_DIR):
    mcp_makedirs(_d)


def _mcp_pid():
    try:
        return os.getpid()
    except Exception:
        pass
    try:
        import System
        return System.Diagnostics.Process.GetCurrentProcess().Id
    except Exception:
        return None


_MCP_PID = _mcp_pid()
_MCP_STATUS_LOCK = threading.Lock()


def _mcp_write_status():
    _MCP_STATUS_LOCK.acquire()
    try:
        _mcp_write_status_unlocked()
    finally:
        _MCP_STATUS_LOCK.release()


def _mcp_write_status_unlocked():
    st = {
        "time": time.time(),
        "pid": _MCP_PID,
        "state": _MCP_STATE["state"],
        "request": _MCP_STATE["request"],
        "label": _MCP_STATE["label"],
        "since": _MCP_STATE["since"],
    }
    try:
        mcp_write_json(os.path.join(_MCP_SESSION_DIR, "status.json"), st)
    except Exception:
        pass


def _mcp_heartbeat():
    while not _MCP_STATE["stop"]:
        _mcp_write_status()
        time.sleep(2.0)


_mcp_hb = threading.Thread(target=_mcp_heartbeat)
_mcp_hb.daemon = True
_mcp_hb.start()

_mcp_pump = None
if _MCP_GUI_PUMP:
    try:
        import clr
        clr.AddReference("System.Windows.Forms")
        from System.Windows.Forms import Application as _McpWinFormsApp
        _mcp_pump = _McpWinFormsApp.DoEvents
    except Exception:
        _mcp_pump = None

_mcp_helpers_error = None
try:
    _f = codecs.open(_MCP_HELPERS_FILE, "r", "utf-8")
    try:
        _src = _f.read()
    finally:
        _f.close()
    exec(compile(_src.replace("\r\n", "\n"), _MCP_HELPERS_FILE, "exec"), globals())
except Exception as _e:
    _mcp_helpers_error = traceback.format_exc()

mcp_write_json(os.path.join(_MCP_SESSION_DIR, "ready.json"), {
    "time": time.time(),
    "pid": _MCP_PID,
    "python": sys.version,
    "helpers_error": _mcp_helpers_error,
})
_MCP_STATE["state"] = "idle"
_MCP_STATE["since"] = time.time()
_mcp_write_status()

while not _MCP_STATE["stop"]:
    try:
        _names = sorted([n for n in os.listdir(_MCP_REQ_DIR) if n.endswith(".json")])
    except Exception:
        _names = []
    if not _names:
        if _mcp_pump is not None:
            try:
                _mcp_pump()
            except Exception:
                pass
        time.sleep(_MCP_POLL_S)
        continue
    for _n in _names:
        _p = os.path.join(_MCP_REQ_DIR, _n)
        try:
            _req = mcp_read_json(_p)
        except Exception:
            time.sleep(0.2)
            continue
        mcp_remove(_p)
        _rid = _req.get("id") or _n[:-5]
        _MCP_STATE["state"] = "busy"
        _MCP_STATE["request"] = _rid
        _MCP_STATE["label"] = _req.get("label")
        _MCP_STATE["since"] = time.time()
        _mcp_write_status()
        _resp = mcp_execute_request(_req.get("code") or "", _req.get("args"), _rid)
        try:
            mcp_write_json(os.path.join(_MCP_RESP_DIR, _rid + ".json"), _resp)
        except Exception:
            mcp_write_json(os.path.join(_MCP_RESP_DIR, _rid + ".json"),
                           {"ok": False, "id": _rid, "error": "could not serialise response",
                            "traceback": traceback.format_exc()})
        _MCP_STATE["state"] = "idle"
        _MCP_STATE["request"] = None
        _MCP_STATE["label"] = None
        _MCP_STATE["since"] = time.time()
        _mcp_write_status()
        if _req.get("shutdown"):
            _MCP_STATE["stop"] = True
            break

_MCP_STATE["state"] = "stopped"
_mcp_write_status()
