"""Locate Ansys installations (commercial and Student) on Windows and Linux."""

from __future__ import annotations

import os
import platform
import re
from dataclasses import asdict, dataclass
from pathlib import Path

IS_WINDOWS = platform.system() == "Windows"


@dataclass
class AnsysInstall:
    version: str  # "261"
    root: str  # ...\ANSYS Inc\ANSYS Student\v261
    is_student: bool
    runwb2: str | None
    mapdl: str | None
    fluent: str | None
    mechanical: str | None
    source: str  # how it was found

    @property
    def release_name(self) -> str:
        v = self.version
        if len(v) == 3 and v.isdigit():
            return "20%s R%s" % (v[:2], v[2])
        return v

    def to_dict(self) -> dict:
        d = asdict(self)
        d["release_name"] = self.release_name
        return d


def _first_existing(*candidates: Path) -> str | None:
    for c in candidates:
        if c.is_file():
            return str(c)
    return None


def _describe(root: Path, version: str, source: str) -> AnsysInstall:
    if IS_WINDOWS:
        runwb2 = _first_existing(
            root / "Framework" / "bin" / "Win64" / "RunWB2.exe",
            root / "Framework" / "bin" / "Win64" / "runwb2.exe",
        )
        mapdl = _first_existing(
            root / "ansys" / "bin" / "winx64" / ("ANSYS%s.exe" % version),
            root / "ansys" / "bin" / "winx64" / "MAPDL.exe",
        )
        fluent = _first_existing(root / "fluent" / "ntbin" / "win64" / "fluent.exe")
        mechanical = _first_existing(root / "aisol" / "bin" / "winx64" / "AnsysWBU.exe")
    else:
        runwb2 = _first_existing(root / "Framework" / "bin" / "Linux64" / "runwb2", root / "Framework" / "bin" / "Linux64" / "RunWB2")
        mapdl = _first_existing(root / "ansys" / "bin" / ("ansys%s" % version), root / "ansys" / "bin" / "mapdl")
        fluent = _first_existing(root / "fluent" / "bin" / "fluent")
        mechanical = _first_existing(root / "aisol" / ".workbench")
    is_student = "student" in str(root).lower()
    return AnsysInstall(version, str(root), is_student, runwb2, mapdl, fluent, mechanical, source)


def find_installations() -> list[AnsysInstall]:
    """Return all Ansys installs found, newest first."""
    found: dict[str, AnsysInstall] = {}

    def add(root: Path, version: str, source: str) -> None:
        try:
            root = root.resolve()
        except OSError:
            pass
        if not root.is_dir():
            return
        key = str(root).lower()
        if key not in found:
            found[key] = _describe(root, version, source)

    explicit_root = os.environ.get("ANSYS_MCP_ANSYS_ROOT")
    if explicit_root:
        m = re.search(r"v(\d{3})", explicit_root, re.I)
        add(Path(explicit_root), m.group(1) if m else "", "ANSYS_MCP_ANSYS_ROOT")

    for name, value in os.environ.items():
        m = re.fullmatch(r"AWP_ROOT(\d{3})", name.upper())
        if m and value:
            add(Path(value), m.group(1), name)

    bases: list[Path] = []
    if IS_WINDOWS:
        for pf in {os.environ.get("ProgramFiles", r"C:\Program Files"), r"C:\Program Files"}:
            for vendor in ("ANSYS Inc", "Ansys Inc", "ANSYS Inc\\ANSYS Student", "Ansys Inc\\ANSYS Student", "Synopsys\\Ansys Inc"):
                bases.append(Path(pf) / vendor)
    else:
        bases += [Path("/usr/ansys_inc"), Path("/ansys_inc"), Path("/opt/ansys_inc"), Path.home() / "ansys_inc"]
    for base in bases:
        if not base.is_dir():
            continue
        try:
            children = list(base.iterdir())
        except OSError:
            continue
        for child in children:
            m = re.fullmatch(r"v(\d{3})", child.name, re.I)
            if m and child.is_dir():
                add(child, m.group(1), "folder scan")

    installs = list(found.values())
    installs.sort(key=lambda i: (i.version, not i.is_student), reverse=True)
    return installs


def pick_installation(version: str | None = None) -> AnsysInstall:
    """Choose the install to use. Raises a helpful error if nothing usable is found."""
    override = os.environ.get("ANSYS_MCP_RUNWB2")
    installs = find_installations()
    if override:
        m = re.search(r"v(\d{3})", override, re.I)
        ver = m.group(1) if m else (version or "")
        root = Path(override).parents[3] if len(Path(override).parents) > 3 else Path(override).parent
        base = _describe(root, ver, "ANSYS_MCP_RUNWB2")
        base.runwb2 = override
        return base
    usable = [i for i in installs if i.runwb2]
    if version:
        usable = [i for i in usable if i.version == version]
    if not usable:
        seen = ", ".join("%s (%s)" % (i.root, i.version) for i in installs) or "none"
        raise RuntimeError(
            "No Ansys Workbench installation found%s. Installs seen: %s. "
            "Set ANSYS_MCP_RUNWB2 to the full path of RunWB2.exe "
            r"(e.g. C:\Program Files\ANSYS Inc\ANSYS Student\v261\Framework\bin\Win64\RunWB2.exe) "
            "or AWP_ROOT261 to the version folder." % ((" for version " + version) if version else "", seen)
        )
    return usable[0]
