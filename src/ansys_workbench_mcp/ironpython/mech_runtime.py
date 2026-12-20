# -*- coding: utf-8 -*-
import sys
import os
import time
import json
import codecs
import traceback

try:
    from StringIO import StringIO as _MStringIO
except ImportError:
    from io import StringIO as _MStringIO

try:
    _M_STR = (basestring,)  # noqa: F821
except NameError:
    _M_STR = (str,)
try:
    _M_INT = (int, long)  # noqa: F821
except NameError:
    _M_INT = (int,)


def _m_type_names(obj):
    names = [type(obj).__name__]
    try:
        names.append(obj.GetType().Name)
    except Exception:
        pass
    return names


def m_is_quantity(obj):
    return obj is not None and not callable(obj) and "Quantity" in _m_type_names(obj)


def m_q2d(q):
    """Quantity -> {"value", "unit", "text"} (or plain value if not a Quantity)."""
    if q is None:
        return None
    if m_is_quantity(q):
        try:
            return {"value": float(q.Value), "unit": str(q.Unit), "text": str(q)}
        except Exception:
            return {"text": str(q)}
    return m_to_jsonable(q)


def m_to_jsonable(obj, _d=0):
    if obj is None or isinstance(obj, bool):
        return obj
    if isinstance(obj, _M_INT) or isinstance(obj, float):
        return obj
    if isinstance(obj, _M_STR):
        return obj
    if _d > 30:
        return str(obj)
    if isinstance(obj, dict):
        out = {}
        for k in obj:
            out[str(k)] = m_to_jsonable(obj[k], _d + 1)
        return out
    if isinstance(obj, (list, tuple, set)):
        return [m_to_jsonable(v, _d + 1) for v in obj]
    if m_is_quantity(obj):
        return str(obj)
    try:
        tn = obj.GetType().FullName
        if tn in ("System.Double", "System.Single", "System.Decimal"):
            return float(obj)
        if tn in ("System.Int16", "System.Int32", "System.Int64", "System.UInt32", "System.UInt64"):
            return int(obj)
        if tn == "System.Boolean":
            return bool(obj)
        if tn.startswith("System.Collections") or tn.endswith("[]"):
            return [m_to_jsonable(v, _d + 1) for v in obj]
    except Exception:
        pass
    try:
        return str(obj)
    except Exception:
        return repr(obj)


def m_write_json(path, obj):
    try:
        text = json.dumps(obj, ensure_ascii=False)
    except Exception:
        text = json.dumps(m_to_jsonable(obj), ensure_ascii=False)
    tmp = path + ".tmp"
    f = codecs.open(tmp, "w", "utf-8")
    try:
        f.write(text)
    finally:
        f.close()
    try:
        os.remove(path)
    except Exception:
        pass
    os.rename(tmp, path)


def m_exists(path):
    if not path:
        return False
    try:
        import System.IO
        return bool(System.IO.File.Exists(path) or System.IO.Directory.Exists(path))
    except Exception:
        return os.path.exists(path)


def m_run_and_write(code, args, out_path):
    """Execute code in this script's globals; write {"ok","result","stdout",...} to out_path.
    NOTE: no nested functions in here (Python 2 exec rule)."""
    g = globals()
    g["_mcp_args"] = args or {}
    g["_mcp_result"] = None
    buf = _MStringIO()
    old_out = sys.stdout
    old_err = sys.stderr
    t0 = time.time()
    resp = {"ok": True}
    try:
        sys.stdout = buf
        sys.stderr = buf
        try:
            exec(compile(code.replace("\r\n", "\n"), "<mcp-mechanical>", "exec"), g)
            resp["result"] = m_to_jsonable(g.get("_mcp_result"))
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
    try:
        m_write_json(out_path, resp)
    except Exception:
        m_write_json(out_path, {"ok": False, "error": "could not serialise result", "traceback": traceback.format_exc(),
                                "stdout": out})
