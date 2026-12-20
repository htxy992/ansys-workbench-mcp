"""Run a Mechanical APDL input deck in batch mode (no Workbench involved)."""

from __future__ import annotations

import re
import subprocess
import time
import uuid
from pathlib import Path

from .config import Settings
from .install import IS_WINDOWS, pick_installation


def run_apdl(settings: Settings, input_text: str | None = None, input_file: str | None = None,
             workdir: str | None = None, jobname: str = "file", nproc: int = 2, extra_args: list[str] | None = None,
             timeout: float = 3600.0, version: str | None = None) -> dict:
    install = pick_installation(version or settings.version or None)
    if not install.mapdl:
        raise RuntimeError("Mechanical APDL executable not found under %s" % install.root)
    settings.ensure_dirs()
    wd = Path(workdir) if workdir else settings.workdir / "apdl" / ("%s-%s" % (time.strftime("%Y%m%d-%H%M%S"),
                                                                                uuid.uuid4().hex[:6]))
    wd.mkdir(parents=True, exist_ok=True)
    if input_text is not None:
        inp = wd / "input.dat"
        inp.write_text(input_text, encoding="utf-8")
    elif input_file:
        inp = Path(input_file)
        if not inp.is_file():
            raise FileNotFoundError(input_file)
    else:
        raise ValueError("give input_text or input_file")
    out = wd / (jobname + ".out")
    cmd = [install.mapdl, "-b", "-i", str(inp), "-o", str(out), "-j", jobname, "-dir", str(wd), "-np", str(int(nproc))]
    cmd += list(extra_args or [])
    flags = 0x08000000 if IS_WINDOWS else 0  # CREATE_NO_WINDOW
    t0 = time.time()
    proc = subprocess.run(cmd, cwd=str(wd), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=timeout, creationflags=flags)
    text = out.read_text(encoding="utf-8", errors="replace") if out.exists() else ""
    errors = re.findall(r"\*\*\* ERROR \*\*\*.*?(?:\n\s*\n|\Z)", text, flags=re.S)[:10]
    warnings_n = len(re.findall(r"\*\*\* WARNING \*\*\*", text))
    files = sorted(p.name for p in wd.iterdir())
    return {
        "command": cmd,
        "returncode": proc.returncode,
        "elapsed_s": round(time.time() - t0, 1),
        "workdir": str(wd),
        "output_file": str(out),
        "files": files[:100],
        "errors": [e.strip()[:800] for e in errors],
        "warning_count": warnings_n,
        "output_tail": "\n".join(text.splitlines()[-80:]),
        "stderr_tail": (proc.stderr or "")[-2000:],
    }
