# -*- coding: utf-8 -*-
import sys
import os
import time
import json
import codecs
import traceback

try:
    from StringIO import StringIO as _McpStringIO
except ImportError:
    from io import StringIO as _McpStringIO

try:
    _MCP_STR_TYPES = (basestring,)  # noqa: F821  (IronPython 2.7)
except NameError:
    _MCP_STR_TYPES = (str,)
try:
    _MCP_INT_TYPES = (int, long)  # noqa: F821
except NameError:
    _MCP_INT_TYPES = (int,)

_MCP_NET_FLOAT = ("System.Double", "System.Single", "System.Decimal")
_MCP_NET_INT = ("System.Int16", "System.Int32", "System.Int64", "System.UInt16", "System.UInt32", "System.UInt64", "System.Byte")


def mcp_to_jsonable(obj, _depth=0):
    """Convert (possibly .NET) objects into JSON-serialisable Python data."""
    if obj is None:
        return obj
    if isinstance(obj, bool):
        # .NET Boolean would serialize as True/False
        return True if obj else False
    if isinstance(obj, _MCP_INT_TYPES) or isinstance(obj, float):
        return obj
    if isinstance(obj, _MCP_STR_TYPES):
        return obj
    if _depth > 30:
        return str(obj)
    if isinstance(obj, dict):
        out = {}
        for k in obj:
            out[str(k)] = mcp_to_jsonable(obj[k], _depth + 1)
        return out
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [mcp_to_jsonable(v, _depth + 1) for v in obj]
    try:
        tn = obj.GetType().FullName
    except Exception:
        tn = None
    if tn is not None:
        try:
            if tn in _MCP_NET_FLOAT:
                return float(obj)
            if tn in _MCP_NET_INT:
                return int(obj)
            if tn == "System.Boolean":
                return bool(obj)
            if tn == "System.String":
                return str(obj)
            if tn.startswith("System.Collections") or tn.endswith("[]"):
                return [mcp_to_jsonable(v, _depth + 1) for v in obj]
        except Exception:
            pass
    try:
        return str(obj)
    except Exception:
        return repr(obj)


def mcp_write_json(path, obj):
    """Atomically write JSON (write temp file, then rename)."""
    tmp = path + ".tmp"
    try:
        text = json.dumps(mcp_to_jsonable(obj), ensure_ascii=False)
    except Exception:
        text = json.dumps(str(obj), ensure_ascii=False)
    f = codecs.open(tmp, "w", "utf-8")
    try:
        f.write(text)
    finally:
        f.close()
    for _i in range(50):
        try:
            mcp_remove(path)
            os.rename(tmp, path)
            return
        except Exception:
            time.sleep(0.1)
    raise IOError("could not write " + path)


def mcp_exists(path):
    """File/dir existence. Uses .NET System.IO inside Workbench (reliable under IronPython)."""
    if not path:
        return False
    try:
        import System.IO
        return bool(System.IO.File.Exists(path) or System.IO.Directory.Exists(path))
    except Exception:
        return os.path.exists(path)


def mcp_makedirs(path):
    if path and not mcp_exists(path):
        try:
            os.makedirs(path)
        except Exception:
            if not mcp_exists(path):
                raise


def mcp_remove(path):
    try:
        os.remove(path)
        return True
    except Exception:
        return False


def mcp_read_json(path):
    f = codecs.open(path, "r", "utf-8")
    try:
        return json.loads(f.read())
    finally:
        f.close()


def mcp_read_text(path, tail_lines=None):
    if not mcp_exists(path):
        return None
    f = codecs.open(path, "r", "utf-8", "replace")
    try:
        text = f.read()
    finally:
        f.close()
    if tail_lines:
        lines = text.splitlines()
        text = "\n".join(lines[-int(tail_lines):])
    return text


def mcp_execute_request(code, args, req_id):
    """Run one request. NOTE: no nested functions here (Python 2 exec rule)."""
    g = globals()
    g["_mcp_args"] = args or {}
    g["_mcp_result"] = None
    buf = _McpStringIO()
    old_out = sys.stdout
    old_err = sys.stderr
    t0 = time.time()
    resp = {"ok": True, "id": req_id}
    try:
        sys.stdout = buf
        sys.stderr = buf
        try:
            src = code.replace("\r\n", "\n")
            exec(compile(src, "<mcp:" + str(req_id) + ">", "exec"), g)
            resp["result"] = mcp_to_jsonable(g.get("_mcp_result"))
        except SystemExit:
            resp["result"] = mcp_to_jsonable(g.get("_mcp_result"))
        except Exception as e:
            resp["ok"] = False
            resp["error"] = "%s: %s" % (type(e).__name__, e)
            resp["traceback"] = traceback.format_exc()
    finally:
        sys.stdout = old_out
        sys.stderr = old_err
    out = buf.getvalue()
    if len(out) > 20000:
        out = "...(truncated)...\n" + out[-20000:]
    resp["stdout"] = out
    resp["elapsed_s"] = round(time.time() - t0, 3)
    return resp
