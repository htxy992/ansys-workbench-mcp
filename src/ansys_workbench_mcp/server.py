"""MCP server exposing Ansys Workbench / Mechanical / Fluent / MAPDL as tools."""

import argparse
import atexit
import functools
import inspect
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Annotated, Any, Optional

from pydantic import Field

try:  # mcp >= 2
    from mcp.server.mcpserver import Image
    from mcp.server.mcpserver import MCPServer as _ServerClass
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _ServerClass
    from mcp.server.fastmcp import Image
    from mcp.server.fastmcp.exceptions import ToolError

from . import __version__, guides
from .apdl import run_apdl
from .config import settings
from .install import find_installations, pick_installation
from .session import Job, JobManager, SessionManager

log = logging.getLogger("ansys_workbench_mcp")

INSTRUCTIONS = """\
Drives Ansys Workbench 2026 R1 (incl. Ansys Student) on this PC: projects, analysis systems, geometry import,
Engineering Data, Mechanical (mesh, loads, supports, results, solve), parameters & design points, Fluent TUI,
MAPDL batch. Any tool auto-starts Workbench (takes ~1 min the first time).
- Long operations (start, mesh, solve, design-point updates) may return {"status":"running","job_id":...}:
  call job_wait(job_id) until the result arrives. Never start the same operation twice.
- Mechanical objects are addressed by tree id, unique name, or keywords like "mesh", "analysis:0",
  "solution:1", "analysis_settings". Geometry locations use named selections or criteria
  (see ansys_get_guide("locations")).
- Quantities are strings with units: "10 [mm]", "1000 [N]", "2 [MPa]".
- Ansys Student limits: 128k nodes/elements (structural/thermal), 1M cells (fluids); check mesh counts.
- For anything not covered, use wb_run_script (Workbench journal) or mech_run_script (Mechanical API);
  read ansys_get_guide("workbench_api"/"mechanical_api") first. Start with ansys_get_guide("workflow").
"""

mcp = _ServerClass("ansys-workbench", instructions=INSTRUCTIONS)
jobs = JobManager()
manager = SessionManager(settings)

_TOOL_KW = {"structured_output": False} if "structured_output" in inspect.signature(mcp.tool).parameters else {}


def _to_content(result: Any) -> Any:
    """One JSON text block per call (bare lists would otherwise be split into many blocks)."""
    if isinstance(result, str):
        return result
    if isinstance(result, list) and any(isinstance(x, Image) for x in result):
        return result
    return json.dumps(result, indent=1, ensure_ascii=False, default=str)


def tool():
    """Register a tool; any exception becomes a ToolError so its text (incl. Ansys tracebacks)
    reaches the model instead of a generic 'Error executing tool'."""

    def deco(fn):
        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def wrapper(*a, **kw):
                try:
                    return _to_content(await fn(*a, **kw))
                except ToolError:
                    raise
                except Exception as e:
                    raise ToolError("%s: %s" % (type(e).__name__, e)) from e
        else:
            @functools.wraps(fn)
            def wrapper(*a, **kw):
                try:
                    return _to_content(fn(*a, **kw))
                except ToolError:
                    raise
                except Exception as e:
                    raise ToolError("%s: %s" % (type(e).__name__, e)) from e
        return mcp.tool(**_TOOL_KW)(wrapper)

    return deco


Location = Annotated[
    Any,
    Field(description='Named selection name, list of geometry ids, or criteria dict e.g. '
                      '{"faces": {"axis": "x", "at": "min"}}. See ansys_get_guide("locations").'),
]
SystemName = Annotated[
    Optional[str],
    Field(description='Workbench system internal name ("SYS", "SYS 1") or display name. '
                      'May be omitted when the project has one system.'),
]
WaitSeconds = Annotated[
    Optional[float],
    Field(description="Seconds to wait before returning a job id instead of the result "
                      "(default ~45 s, the MCP client timeout limit)."),
]


def _pending(job: Job) -> dict:
    d = {"status": "running", **job.summary(),
         "next_step": "Still running inside Ansys. Call job_wait(job_id=%r) to get the result; "
                      "do not resubmit." % job.id}
    try:
        st = manager.status()
        if st.get("busy_with"):
            d["workbench_busy_with"] = st["busy_with"]
            d["workbench_busy_for_s"] = st.get("busy_for_s")
    except Exception:
        pass
    ahead = [j.label for j in jobs.pending(job.queue) if j.created < job.created]
    if ahead:
        d["queued_behind"] = ahead
    return d


async def _resolve(job: Job, wait_seconds: Optional[float]) -> Any:
    wait = settings.max_wait if wait_seconds is None else float(wait_seconds)
    if not await jobs.wait(job, wait):
        return _pending(job)
    return job.future.result()  # re-raises the job's exception -> MCP error result


async def _wb(label: str, code: str, args: Optional[dict] = None, wait_seconds: Optional[float] = None) -> Any:
    job = jobs.submit(label, lambda: manager.run_wb(code, args, label))
    return await _resolve(job, wait_seconds)


async def _mech(label: str, code: str, args: Optional[dict] = None, system: Optional[str] = None,
                component: str = "Model", wait_seconds: Optional[float] = None) -> Any:
    job = jobs.submit(label, lambda: manager.run_mech(code, args, system, component, label))
    return await _resolve(job, wait_seconds)


def _call(fn_name: str, **kwargs) -> tuple[str, dict]:
    """Code that calls one helper with keyword args taken from _mcp_args."""
    return "_mcp_result = %s(**_mcp_args)" % fn_name, kwargs


def _abspath(p: Optional[str]) -> Optional[str]:
    if p is None:
        return None
    return str(Path(os.path.expandvars(os.path.expanduser(p))).resolve())


def _export_path(name: str, suffix: str) -> str:
    settings.ensure_dirs()
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in (name or "export"))[:60]
    return str(settings.exports_dir / ("%s_%s%s" % (safe, time.strftime("%Y%m%d-%H%M%S"), suffix)))


@tool()
def ansys_find_installations() -> dict:
    """List Ansys installations found on this PC (commercial and Student), which one will be used,
    and the active MCP settings. Use this first if Workbench fails to start."""
    installs = [i.to_dict() for i in find_installations()]
    try:
        chosen = pick_installation(settings.version or None).to_dict()
        err = None
    except Exception as e:
        chosen, err = None, str(e)
    return {
        "installations": installs,
        "selected": chosen,
        "error": err,
        "settings": {k: str(v) for k, v in vars(settings).items()},
        "server_version": __version__,
        "python": sys.version,
    }


@tool()
def ansys_get_guide(
    topic: Annotated[str, Field(description="workflow | locations | mechanical_api | workbench_api | "
                                            "student | fluent | spaceclaim")] = "workflow",
) -> str:
    """Cheat sheets: recommended tool sequences, location syntax, and Workbench/Mechanical scripting APIs
    (read before writing wb_run_script / mech_run_script code)."""
    if topic not in guides.GUIDES:
        return "Unknown topic. Available: " + ", ".join(guides.topics())
    return guides.GUIDES[topic].strip()


@tool()
async def wb_start_session(
    backend: Annotated[str, Field(description='"bridge" (default; journal-based, works with Ansys Student) '
                                              'or "pyworkbench" (PyAnsys gRPC, needs ansys-workbench-core)')] = "bridge",
    version: Annotated[Optional[str], Field(description='Ansys release, e.g. "261" for 2026 R1')] = None,
    show_gui: Annotated[bool, Field(description="Show the Workbench window (it stays usable while idle)")] = False,
    attach_existing: Annotated[bool, Field(description="Re-use a bridge still running from an earlier "
                                                       "server run")] = True,
    wait_seconds: WaitSeconds = None,
) -> Any:
    """Start (or re-attach to) the Workbench session. Optional: every other tool auto-starts one with defaults.
    Workbench takes 30-120 s to start; if it is not ready in time a job_id is returned."""
    job = jobs.submit("start Workbench", lambda: manager.start(backend, version, show_gui, attach_existing))
    return await _resolve(job, wait_seconds)


@tool()
def wb_session_status() -> dict:
    """Is Workbench running, what is it busy with, and which jobs are queued."""
    st = manager.status()
    st["jobs"] = [j.summary() for j in list(jobs.jobs.values())[-15:]]
    return st


@tool()
async def wb_stop_session(
    save: Annotated[bool, Field(description="Save the project first (only if it already has a file path)")] = True,
    force: Annotated[bool, Field(description="Kill Workbench immediately, even mid-solve (unsaved work is lost)")] = False,
    wait_seconds: WaitSeconds = None,
) -> Any:
    """Close Workbench. In GUI mode the window stays open for you to continue by hand; in batch mode it exits."""
    queue = "aux" if force else "wb"
    job = jobs.submit("stop Workbench", lambda: manager.stop(save=save, force=force), queue=queue)
    return await _resolve(job, wait_seconds)


@tool()
async def job_wait(job_id: str, wait_seconds: WaitSeconds = None) -> Any:
    """Wait for a job returned by a long-running tool and return its result (or its error).
    Returns the running status again if it is still not finished; just call job_wait again."""
    return await _resolve(jobs.get(job_id), wait_seconds)


@tool()
def job_list() -> list:
    """Recent jobs with their state (queued/running/done/failed)."""
    return [j.summary() for j in jobs.jobs.values()]


@tool()
async def wb_new_project() -> Any:
    """Start a new, empty Workbench project (discards the unsaved current one)."""
    return await _wb("new project", *_call("mcp_new_project"))


@tool()
async def wb_open_project(
    path: Annotated[str, Field(description="Path to a .wbpj project or .wbpz archive")],
    extract_to: Annotated[Optional[str], Field(description="For .wbpz: where to put the extracted .wbpj")] = None,
    wait_seconds: WaitSeconds = None,
) -> Any:
    """Open an existing project (.wbpj) or restore an archive (.wbpz). Returns systems and parameters."""
    return await _wb("open project", *_call("mcp_open_project", path=_abspath(path),
                                            extract_to=_abspath(extract_to)), wait_seconds=wait_seconds)


@tool()
async def wb_save_project(
    path: Annotated[Optional[str], Field(description="Target .wbpj path; omit to save in place")] = None,
    wait_seconds: WaitSeconds = None,
) -> Any:
    """Save the project (Save As when path is given)."""
    return await _wb("save project", *_call("mcp_save_project", path=_abspath(path)), wait_seconds=wait_seconds)


@tool()
async def wb_archive_project(path: str, include_results: bool = True, wait_seconds: WaitSeconds = None) -> Any:
    """Archive the saved project to a single .wbpz file (good for sharing or backups)."""
    return await _wb("archive project", *_call("mcp_archive_project", path=_abspath(path),
                                               include_results=include_results), wait_seconds=wait_seconds)


@tool()
async def wb_project_summary(include_parameters: bool = True) -> Any:
    """Project file, systems with their cells and states (up to date / needs update...), parameters, messages."""
    return await _wb("project summary", *_call("mcp_project_info", include_parameters=include_parameters,
                                               include_messages=True))


@tool()
async def wb_get_messages(limit: int = 30) -> Any:
    """Workbench project messages (warnings/errors from updates)."""
    return await _wb("messages", *_call("mcp_messages", limit=limit))


_DEFAULT_SOLVER = {
    "static structural": "ANSYS", "modal": "ANSYS", "transient structural": "ANSYS", "harmonic response": "ANSYS",
    "eigenvalue buckling": "ANSYS", "random vibration": "ANSYS", "response spectrum": "ANSYS",
    "steady-state thermal": "ANSYS", "transient thermal": "ANSYS", "fluid flow": "FLUENT",
}


@tool()
async def wb_create_system(
    template: Annotated[str, Field(description='Toolbox name: "Static Structural", "Modal", "Steady-State Thermal", '
                                               '"Transient Structural", "Harmonic Response", "Eigenvalue Buckling", '
                                               '"Transient Thermal", "Fluid Flow" (solver FLUENT/CFX), "Geometry", '
                                               '"Mesh", "EngData", ...')],
    solver: Annotated[Optional[str], Field(description='"ANSYS", "FLUENT", "CFX"... (auto for common templates)')] = None,
    name: Annotated[Optional[str], Field(description="Display name for the new system")] = None,
    share_from: Annotated[Optional[str], Field(description="Existing system to share cells with (e.g. modal on the "
                                                           "same geometry/model)")] = None,
    share_components: Annotated[Optional[list[str]], Field(description='Cells to share, default ["Engineering Data", '
                                                                       '"Geometry", "Model"]')] = None,
) -> Any:
    """Add an analysis or component system to the project schematic. Returns its internal name (e.g. "SYS 1")."""
    if solver is None:
        solver = _DEFAULT_SOLVER.get(template.strip().lower())
    return await _wb("create system", *_call("mcp_create_system", template=template, solver=solver,
                                             display_name=name, share_from=share_from,
                                             share_components=share_components))


@tool()
async def wb_delete_system(system: str) -> Any:
    """Delete a system from the project."""
    return await _wb("delete system", *_call("mcp_delete_system", name=system))


@tool()
async def wb_update(
    system: SystemName = None,
    component: Annotated[Optional[str], Field(description='Cell to update: "Geometry", "Model", "Setup", '
                                                          '"Solution", "Results"... (omit = whole system)')] = None,
    refresh_only: bool = False,
    wait_seconds: WaitSeconds = None,
) -> Any:
    """Update (or just refresh) the whole project, one system or one cell. Updating a Solution cell solves it."""
    if system is None and component is not None:
        system = ""
    return await _wb("update", *_call("mcp_update", system=system, component=component,
                                      refresh_only=refresh_only), wait_seconds=wait_seconds)


@tool()
async def wb_import_geometry(
    path: Annotated[str, Field(description="CAD file: .step/.stp, .iges/.igs, .x_t/.x_b, .sat, .scdoc, .dsco, "
                                           ".agdb, .stl, native CAD...")],
    system: SystemName = None,
    geometry_properties: Annotated[Optional[dict], Field(description="Geometry cell properties to set before import, "
                                                                     'e.g. {"GeometryImportAnalysisType": '
                                                                     '"AnalysisType_2D"}')] = None,
    wait_seconds: WaitSeconds = None,
) -> Any:
    """Attach a CAD file to a system's Geometry cell and refresh the model. Published CAD parameters
    (DS_ prefix) show up in the returned parameter list."""
    return await _wb("import geometry", *_call("mcp_import_geometry", system=system, path=_abspath(path),
                                               properties=geometry_properties), wait_seconds=wait_seconds)


@tool()
async def wb_geometry_properties(system: SystemName = None, set_properties: Optional[dict] = None) -> Any:
    """Read (and optionally set) the Geometry cell's import properties (analysis type, parameter key, ...)."""
    if set_properties:
        return await _wb("geometry properties", *_call("mcp_set_geometry_properties", system=system,
                                                       properties=set_properties))
    return await _wb("geometry properties", *_call("mcp_geometry_properties", system=system))


@tool()
async def geom_run_script(
    script: Annotated[str, Field(description="SpaceClaim/Discovery Python script, or DesignModeler JScript")],
    system: SystemName = None,
    editor: Annotated[str, Field(description='"spaceclaim" | "discovery" | "designmodeler"')] = "spaceclaim",
    close_editor: bool = True,
    wait_seconds: WaitSeconds = None,
) -> Any:
    """Create/modify geometry by running a script in the system's geometry editor (see
    ansys_get_guide("spaceclaim")). Best-effort: recording a script in the editor gives the most reliable code."""
    def fn():
        ext = ".js" if editor.lower() in ("designmodeler", "dm") else ".py"
        p = manager.temp_path("geom", ext)
        Path(p).write_text(script, encoding="utf-8")
        code, args = _call("mcp_geometry_script", system=system, script_path=p, editor=editor,
                           close_editor=close_editor)
        return manager.run_wb(code, args, "geometry script")
    return await _resolve(jobs.submit("geometry script", fn), wait_seconds)


@tool()
async def wb_list_materials(system: SystemName = None) -> Any:
    """Materials currently in the system's Engineering Data."""
    return await _wb("list materials", *_call("mcp_list_materials", system=system))


@tool()
async def wb_add_library_material(
    name: Annotated[str, Field(description='e.g. "Aluminum Alloy", "Copper Alloy", "Stainless Steel", '
                                           '"Titanium Alloy", "Gray Cast Iron", "Polyethylene", "Concrete"')],
    system: SystemName = None,
    library: Annotated[str, Field(description="Engineering Data library file")] = "General_Materials.xml",
) -> Any:
    """Copy a material from an Engineering Data library into the system (then assign it with mech_assign_material)."""
    return await _wb("add material", *_call("mcp_import_material", system=system, name=name, source=library))


_MAT_SHORTCUTS = {
    "density": ("Density", None, None, "Density"),
    "youngs_modulus": ("Elasticity", "Isotropic", None, "Young's Modulus"),
    "poissons_ratio": ("Elasticity", "Isotropic", None, "Poisson's Ratio"),
    "thermal_conductivity": ("Isotropic Thermal Conductivity", None, None, "Thermal Conductivity"),
    "specific_heat": ("Specific Heat", None, "Constant Pressure", "Specific Heat"),
    "thermal_expansion": ("Coefficient of Thermal Expansion", "Isotropic", "Secant",
                          "Coefficient of Thermal Expansion"),
    "tensile_yield_strength": ("Tensile Yield Strength", None, None, "Tensile Yield Strength"),
    "compressive_yield_strength": ("Compressive Yield Strength", None, None, "Compressive Yield Strength"),
    "tensile_ultimate_strength": ("Tensile Ultimate Strength", None, None, "Tensile Ultimate Strength"),
}


@tool()
async def wb_create_material(
    name: str,
    system: SystemName = None,
    youngs_modulus: Annotated[Optional[str], Field(description='e.g. "200 [GPa]"')] = None,
    poissons_ratio: Optional[float] = None,
    density: Annotated[Optional[str], Field(description='e.g. "7850 [kg m^-3]"')] = None,
    thermal_conductivity: Annotated[Optional[str], Field(description='e.g. "60.5 [W m^-1 C^-1]"')] = None,
    specific_heat: Annotated[Optional[str], Field(description='e.g. "434 [J kg^-1 C^-1]"')] = None,
    thermal_expansion: Annotated[Optional[str], Field(description='e.g. "1.2e-5 [C^-1]"')] = None,
    tensile_yield_strength: Optional[str] = None,
    compressive_yield_strength: Optional[str] = None,
    tensile_ultimate_strength: Optional[str] = None,
    extra_properties: Annotated[Optional[list[dict]], Field(
        description='Advanced: [{"name": "Bilinear Isotropic Hardening", "behavior": ..., "definition": ..., '
                    '"values": {"Yield Strength": "250 [MPa]", "Tangent Modulus": "1450 [MPa]"}}]')] = None,
) -> Any:
    """Create (or extend) a custom material in Engineering Data. Give values with units."""
    given = {"density": density, "youngs_modulus": youngs_modulus, "poissons_ratio": poissons_ratio,
             "thermal_conductivity": thermal_conductivity, "specific_heat": specific_heat,
             "thermal_expansion": thermal_expansion, "tensile_yield_strength": tensile_yield_strength,
             "compressive_yield_strength": compressive_yield_strength,
             "tensile_ultimate_strength": tensile_ultimate_strength}
    props: dict = {}
    for key, val in given.items():
        if val is None:
            continue
        pname, behavior, definition, var = _MAT_SHORTCUTS[key]
        spec = props.setdefault(pname, {"name": pname, "behavior": behavior, "definition": definition, "values": {}})
        spec["values"][var] = str(val)
    plist = list(props.values()) + list(extra_properties or [])
    if not plist:
        raise ValueError("give at least one property")
    return await _wb("create material", *_call("mcp_create_material", system=system, name=name, properties=plist))


@tool()
async def wb_list_parameters() -> Any:
    """All Workbench parameters (P1, P2...) with usage (Input/Output), expression and current value."""
    return await _wb("list parameters", "_mcp_result = mcp_list_parameters()")


@tool()
async def wb_list_design_points() -> Any:
    """The design point table: every design point with all parameter values and up-to-date state."""
    return await _wb("list design points", "_mcp_result = mcp_list_design_points()")


@tool()
async def wb_set_parameters(
    values: Annotated[dict, Field(description='{"P1": "12 [mm]", "P2": "500"} (name or display text)')],
    design_point: Annotated[str, Field(description='Design point name; "0" is the current one')] = "0",
) -> Any:
    """Set input parameter expressions (does not update; call wb_update or wb_update_design_points)."""
    return await _wb("set parameters", *_call("mcp_set_parameters", values=values, design_point=design_point))


@tool()
async def wb_create_design_points(
    rows: Annotated[list[dict], Field(description='[{"P1": "10 [mm]"}, {"P1": "12 [mm]", "P2": "5"}]')],
    retained: bool = False,
) -> Any:
    """Add design points (one per row of input values)."""
    return await _wb("create design points", *_call("mcp_create_design_points", rows=rows, retained=retained))


@tool()
async def wb_update_design_points(
    design_points: Annotated[Optional[list[str]], Field(description='Names like ["1", "2"]; omit for all')] = None,
    error_behavior: Annotated[Optional[str], Field(description='Optional Workbench ErrorBehavior value, '
                                                               'e.g. "SkipDesignPoint"')] = None,
    wait_seconds: WaitSeconds = None,
) -> Any:
    """Solve design points and return the full table with outputs. Usually long: expect a job_id."""
    return await _wb("update design points", *_call("mcp_update_design_points", names=design_points,
                                                    error_behavior=error_behavior), wait_seconds=wait_seconds)


@tool()
async def wb_delete_design_points(design_points: list[str]) -> Any:
    """Delete design points by name (the current one, "0", cannot be deleted)."""
    return await _wb("delete design points", *_call("mcp_delete_design_points", names=design_points))


@tool()
async def wb_export_design_points(path: Optional[str] = None) -> Any:
    """Export the design point table to CSV (default: the exports folder)."""
    return await _wb("export design points", *_call("mcp_export_design_points",
                                                    path=_abspath(path) or _export_path("design_points", ".csv")))


@tool()
async def wb_run_parameter_study(
    rows: Annotated[list[dict], Field(description='Input combinations, e.g. [{"P1": "10 [mm]"}, {"P1": "15 [mm]"}]')],
    keep_design_points: bool = True,
    error_behavior: Optional[str] = None,
    wait_seconds: WaitSeconds = None,
) -> Any:
    """One-shot study: create a design point per row, solve them all, return inputs+outputs per row.
    Usually long: expect a job_id and poll job_wait."""
    return await _wb("parameter study", *_call("mcp_parameter_study", rows=rows,
                                               keep_design_points=keep_design_points,
                                               error_behavior=error_behavior), wait_seconds=wait_seconds)


@tool()
async def wb_run_script(
    code: Annotated[str, Field(description="Workbench journal code (IronPython 2.7). Assign _mcp_result to return "
                                           "data; inputs are in _mcp_args; helpers mcp_* are available.")],
    args: Optional[dict] = None,
    wait_seconds: WaitSeconds = None,
) -> Any:
    """Run arbitrary Workbench journal code in the live session (escape hatch for anything not covered)."""
    return await _wb("workbench script", code, args or {}, wait_seconds=wait_seconds)


@tool()
async def mech_run_script(
    code: Annotated[str, Field(description="Mechanical scripting code (ExtAPI, Model, DataModel, Quantity...). "
                                           "Assign _mcp_result to return data; inputs in _mcp_args; m_* helpers.")],
    args: Optional[dict] = None,
    system: SystemName = None,
    component: Annotated[str, Field(description='"Model" (Mechanical) or "Mesh" (Meshing app in fluid systems)')] = "Model",
    wait_seconds: WaitSeconds = None,
) -> Any:
    """Run arbitrary Mechanical API code in a system's Mechanical (escape hatch). Opens Mechanical if needed."""
    return await _mech("mechanical script", code, args or {}, system, component, wait_seconds)


@tool()
async def mech_open_editor(
    system: SystemName = None,
    show_gui: Annotated[bool, Field(description="True = open the Mechanical window so you can watch")] = True,
    component: str = "Model",
    wait_seconds: WaitSeconds = None,
) -> Any:
    """Open Mechanical for a system (interactive window or batch). Needed for image export in some setups."""
    return await _wb("open Mechanical", *_call("mcp_mech_edit", system=system, component=component,
                                               interactive=show_gui), wait_seconds=wait_seconds)


@tool()
async def mech_close_editor(system: SystemName = None, component: str = "Model") -> Any:
    """Close Mechanical for a system (changes stay in the project; save the project to persist them)."""
    return await _wb("close Mechanical", *_call("mcp_mech_exit", system=system, component=component))


@tool()
async def mech_overview(system: SystemName = None, component: str = "Model", wait_seconds: WaitSeconds = None) -> Any:
    """Analyses (with their index), bodies with materials, named selections, available materials, mesh size,
    unit system and recent Mechanical messages."""
    return await _mech("Mechanical overview", "_mcp_result = m_overview(); _mcp_result['messages'] = m_messages(10)",
                       {}, system, component, wait_seconds)


@tool()
async def mech_get_tree(
    system: SystemName = None,
    root: Annotated[Optional[Any], Field(description='Object id/name/keyword to start from (default: Model)')] = None,
    max_depth: int = 6,
    component: str = "Model",
) -> Any:
    """The Mechanical outline tree with object ids, names, categories and states."""
    return await _mech("Mechanical tree",
                       "_mcp_result = m_tree(m_obj(_mcp_args['root']) if _mcp_args.get('root') is not None "
                       "else None, int(_mcp_args['max_depth']))",
                       {"root": root, "max_depth": max_depth}, system, component)


@tool()
async def mech_get_object(
    object: Annotated[Any, Field(description='Tree id, unique name, or keyword ("mesh", "analysis_settings:0", '
                                             '"solution", ...)')],
    system: SystemName = None,
    component: str = "Model",
) -> Any:
    """All readable properties of one Mechanical object plus its Add*/action methods (discover property names)."""
    return await _mech("Mechanical object", "_mcp_result = m_object_props(m_obj(_mcp_args['ref']))",
                       {"ref": object}, system, component)


@tool()
async def mech_set_properties(
    object: Annotated[Any, Field(description='Tree id, unique name or keyword, e.g. "analysis_settings:0"')],
    properties: Annotated[dict, Field(description='{"NumberOfSteps": 2, "LargeDeflection": true, '
                                                  '"ElementSize": "3 [mm]", "Suppressed": true, '
                                                  '"YComponent": "-500 [N]", "Location": "top"}. '
                                                  'snake_case keys are converted to PascalCase; enum values '
                                                  'are given by name.')],
    system: SystemName = None,
    component: str = "Model",
) -> Any:
    """Set any properties on any Mechanical object (analysis settings, loads, mesh controls, results...)."""
    return await _mech("set properties",
                       "_o = m_obj(_mcp_args['ref']); _e = m_set_props(_o, _mcp_args['props'])\n"
                       "_mcp_result = m_info(_o); _mcp_result['property_errors'] = _e",
                       {"ref": object, "props": properties}, system, component)


@tool()
async def mech_get_geometry(
    system: SystemName = None,
    include_faces: bool = True,
    include_edges: bool = False,
    max_entities: int = 400,
    component: str = "Model",
    wait_seconds: WaitSeconds = None,
) -> Any:
    """Bodies (name, material, volume, mass, mesh counts), faces/edges with ids, areas, centroids and surface
    types, bounding box and named selections. Use it to choose locations for loads and supports."""
    return await _mech("Mechanical geometry", *_call("m_geometry", include_faces=include_faces,
                                                     include_edges=include_edges, max_entities=max_entities),
                       system=system, component=component, wait_seconds=wait_seconds)


@tool()
async def mech_create_named_selection(name: str, location: Location, system: SystemName = None,
                                      component: str = "Model") -> Any:
    """Create a named selection from ids or geometric criteria (reusable by name in all other tools)."""
    return await _mech("named selection", *_call("m_create_named_selection", name=name, location=location),
                       system=system, component=component)


@tool()
async def mech_assign_material(
    material: str,
    bodies: Annotated[Optional[Any], Field(description='"all" (default), body name, or list of names/ids')] = None,
    system: SystemName = None,
) -> Any:
    """Assign an Engineering Data material to bodies."""
    return await _mech("assign material", *_call("m_assign_material", material=material, bodies=bodies),
                       system=system)


@tool()
async def mech_mesh(
    system: SystemName = None,
    element_size: Annotated[Optional[str], Field(description='Global element size, e.g. "5 [mm]"')] = None,
    element_order: Annotated[Optional[str], Field(description='"Linear" | "Quadratic" | "ProgramControlled"')] = None,
    sizings: Annotated[Optional[list[dict]], Field(description='Local sizings: [{"location": "hole", '
                                                               '"ElementSize": "1 [mm]"}]')] = None,
    methods: Annotated[Optional[list[dict]], Field(description='Mesh methods: [{"location": {"all_bodies": true}, '
                                                               '"Method": "HexDominant"}]')] = None,
    properties: Annotated[Optional[dict], Field(description="Other Mesh properties, e.g. "
                                                            '{"Resolution": 4}')] = None,
    generate: bool = True,
    clear_existing_controls: bool = False,
    component: Annotated[str, Field(description='"Model" or "Mesh" (fluid systems)')] = "Model",
    wait_seconds: WaitSeconds = None,
) -> Any:
    """Set mesh controls and generate the mesh. Returns node/element counts and an Ansys Student limit warning."""
    return await _mech("mesh", *_call("m_mesh", element_size=element_size, element_order=element_order,
                                      props=properties, sizings=sizings, methods=methods, generate=generate,
                                      clear_existing_controls=clear_existing_controls),
                       system=system, component=component, wait_seconds=wait_seconds)


@tool()
async def mech_add_load(
    kind: Annotated[str, Field(description="fixed_support, displacement, force, pressure, moment, remote_force, "
                                           "frictionless_support, cylindrical_support, compression_only_support, "
                                           "elastic_support, earth_gravity, acceleration, rotational_velocity, "
                                           "bearing_load, bolt_pretension, temperature, convection, radiation, "
                                           "heat_flow, heat_flux, internal_heat_generation, perfectly_insulated, "
                                           "or any Mechanical Add* method name")],
    location: Optional[Location] = None,
    values: Annotated[Optional[dict], Field(description='{"magnitude": "2 [MPa]"} | {"y": "-1000 [N]"} '
                                                        '(x/y/z -> components) | {"FilmCoefficient": '
                                                        '"20 [W m^-2 C^-1]", "AmbientTemperature": "22 [C]"}. '
                                                        'Tabular: {"magnitude": {"values": ["0 [N]", "10 [N]"], '
                                                        '"times": ["0 [s]", "1 [s]"]}}')] = None,
    analysis: Annotated[Any, Field(description="Analysis index in Mechanical (0 = first) or its name")] = 0,
    name: Optional[str] = None,
    system: SystemName = None,
) -> Any:
    """Add a load, support or thermal boundary condition to an analysis."""
    return await _mech("add load", *_call("m_add_load", kind=kind, location=location, props=values,
                                          analysis=analysis, name=name), system=system)


@tool()
async def mech_add_result(
    kind: Annotated[str, Field(description="total_deformation, directional_deformation, equivalent_stress, "
                                           "maximum_principal_stress, normal_stress, shear_stress, "
                                           "equivalent_elastic_strain, temperature, total_heat_flux, "
                                           "force_reaction, moment_reaction, deformation_probe, stress_tool "
                                           "(safety factor), user_defined, or an Add* method name")],
    location: Optional[Location] = None,
    properties: Annotated[Optional[dict], Field(description='e.g. {"NormalOrientation": "YAxis"} or {"Mode": 2} '
                                                            'or {"Expression": "UY"}')] = None,
    analysis: Any = 0,
    name: Optional[str] = None,
    boundary_condition: Annotated[Optional[Any], Field(description="For reactions: the support/load object "
                                                                   "(id or name)")] = None,
    system: SystemName = None,
) -> Any:
    """Add a result object to an analysis' Solution (evaluated after solving)."""
    return await _mech("add result", *_call("m_add_result", kind=kind, location=location, props=properties,
                                            analysis=analysis, name=name, boundary_condition=boundary_condition),
                       system=system)


@tool()
async def mech_add_object(
    parent: Annotated[Any, Field(description='Object to add to: "model", "mesh", "connections", "analysis:0", '
                                             '"solution", "coordinate_systems", "named_selections", an id/name')],
    method: Annotated[str, Field(description='Mechanical API Add method, e.g. "AddContactRegion", '
                                             '"AddCoordinateSystem", "AddRemotePoint", "AddMeshRefinement", '
                                             '"AddInflation", "AddCommandSnippet"')],
    location: Optional[Location] = None,
    properties: Optional[dict] = None,
    name: Optional[str] = None,
    system: SystemName = None,
    component: str = "Model",
) -> Any:
    """Generic: call any Add* method on any Mechanical object, then set its location and properties."""
    return await _mech("add object", *_call("m_add", parent=parent, method=method, location=location,
                                            props=properties, name=name), system=system, component=component)


@tool()
async def mech_delete_object(object: Any, system: SystemName = None, component: str = "Model") -> Any:
    """Delete a Mechanical tree object (load, result, mesh control, named selection...)."""
    return await _mech("delete object", *_call("m_delete", ref=object), system=system, component=component)


@tool()
async def mech_solve(
    analysis: Annotated[Any, Field(description="Analysis index (0 = first) or name")] = 0,
    system: SystemName = None,
    wait_seconds: WaitSeconds = None,
) -> Any:
    """Solve an analysis in Mechanical. Returns status, mesh size (with Student-limit check), messages and the
    tail of the solver output. Usually long: expect a job_id and poll job_wait."""
    return await _mech("solve", *_call("m_solve", analysis=analysis), system=system, wait_seconds=wait_seconds)


@tool()
async def mech_get_results(analysis: Any = 0, system: SystemName = None, evaluate: bool = True,
                           wait_seconds: WaitSeconds = None) -> Any:
    """Min/max/average of every result object (plus reactions and modal frequencies / time steps)."""
    return await _mech("results", *_call("m_results", analysis=analysis, evaluate=evaluate), system=system,
                       wait_seconds=wait_seconds)


@tool()
async def mech_export_result_image(
    object: Annotated[Optional[Any], Field(description="Result/object to show (id or name); omit = current view")] = None,
    system: SystemName = None,
    view: Annotated[str, Field(description="iso | front | back | top | bottom | left | right")] = "iso",
    width: int = 1280,
    height: int = 800,
    path: Optional[str] = None,
    wait_seconds: WaitSeconds = None,
) -> Any:
    """Render a result contour (or the model) to PNG and return the image. If it fails in batch mode, call
    mech_open_editor(show_gui=True) first."""
    out = _abspath(path) or _export_path("image_%s" % (object if object is not None else "view"), ".png")

    def fn():
        code, args = _call("m_export_image", ref=object, path=out, width=width, height=height, view=view)
        return manager.run_mech(code, args, system, "Model", "export image")

    res = await _resolve(jobs.submit("export image", fn), wait_seconds)
    if isinstance(res, dict) and res.get("status") == "running":
        return res
    if not Path(out).is_file():
        raise RuntimeError("Mechanical reported success but no image was written: %s" % json.dumps(res))
    return [json.dumps({"saved_to": out, "object": res.get("object") if isinstance(res, dict) else None}),
            Image(path=out)]


@tool()
async def mech_export_result_data(
    object: Annotated[Any, Field(description="Result object id or name")],
    system: SystemName = None,
    path: Optional[str] = None,
    preview_lines: int = 30,
) -> Any:
    """Export a result's node/element values to a text file and return a preview."""
    out = _abspath(path) or _export_path("result_%s" % object, ".txt")
    res = await _mech("export result data", *_call("m_export_text", ref=object, path=out), system=system)
    if isinstance(res, dict) and res.get("status") != "running" and Path(out).is_file():
        lines = Path(out).read_text(encoding="utf-8", errors="replace").splitlines()
        res["line_count"] = len(lines)
        res["preview"] = "\n".join(lines[:preview_lines])
    return res


@tool()
async def mech_create_parameter(
    object: Annotated[Any, Field(description="Load/result/control id or name")],
    property: Annotated[str, Field(description='Property to expose, e.g. "Magnitude", "Maximum", "ElementSize"')],
    system: SystemName = None,
) -> Any:
    """Promote a Mechanical property to a Workbench parameter (input for loads/sizes, output for results).
    Returns the updated Workbench parameter list."""
    def fn():
        code, args = _call("m_create_parameter", ref=object, prop=property)
        r = manager.run_mech(code, args, system, "Model", "create parameter")
        params = manager.run_wb("_mcp_result = mcp_list_parameters()", {}, "list parameters")
        return {"mechanical": r, "parameters": params}
    return await _resolve(jobs.submit("create parameter", fn), None)


@tool()
async def mech_add_apdl_commands(
    commands: Annotated[str, Field(description="APDL command snippet text")],
    parent: Annotated[Any, Field(description='"analysis:0" (solver input) or "solution:0" (post-processing), '
                                             'or a body name/id')] = "analysis",
    name: Optional[str] = None,
    system: SystemName = None,
) -> Any:
    """Insert an APDL Commands object into the Mechanical tree."""
    return await _mech("APDL snippet", *_call("m_add_apdl", parent=parent, text=commands, name=name), system=system)


@tool()
async def mech_set_unit_system(
    unit_system: Annotated[str, Field(description="StandardNMM (mm,kg,N,s,mV,mA) | StandardMKS (m,kg,N,s) | "
                                                  "StandardCGS | StandardBIN | StandardBFT | StandardUMKS | "
                                                  "StandardNMMton | StandardNMMdat")] = "StandardNMM",
    system: SystemName = None,
) -> Any:
    """Change Mechanical's active display unit system (affects reported result units)."""
    return await _mech("unit system", *_call("m_set_unit_system", name=unit_system), system=system)


@tool()
async def fluent_send_commands(
    commands: Annotated[list[str], Field(description='Fluent TUI commands, e.g. ["/solve/initialize/'
                                                     'hyb-initialization", "/solve/iterate 100"]')],
    system: SystemName = None,
    component: Annotated[str, Field(description='"Setup" or "Solution"')] = "Setup",
    launcher: Annotated[Optional[dict], Field(description='Fluent launch options, e.g. {"Precision": "Double", '
                                                          '"RunParallel": true, "NumberOfProcessors": 4}')] = None,
    capture_output: Annotated[bool, Field(description="Return the Fluent console output of these commands (read from the transcript " 
                                                      "Workbench keeps in <project>_files/dp0/<system>/Fluent/<component>.trn).")] = True,
    wait_seconds: WaitSeconds = None,
) -> Any:
    """Send TUI commands to Fluent inside a Workbench Fluent system. Waits until the Fluent editor is ready.
    Returns the sent commands and (capture_output=True) the console output Fluent printed for them."""
    def fn():
        tp = manager.temp_path("fluent_transcript", ".trn") if capture_output else None
        code, args = _call("mcp_fluent_commands", system=system, commands=commands, component=component,
                           transcript_path=tp, launcher=launcher)
        return manager.run_wb(code, args, "fluent commands")
    return await _resolve(jobs.submit("fluent commands", fn), wait_seconds)


@tool()
async def apdl_run_batch(
    input_text: Annotated[Optional[str], Field(description="Complete APDL input deck")] = None,
    input_file: Annotated[Optional[str], Field(description="Or: path to an existing .dat/.inp/.mac file")] = None,
    jobname: str = "file",
    nproc: int = 2,
    extra_args: Annotated[Optional[list[str]], Field(description="Extra MAPDL command-line options")] = None,
    timeout_s: float = 3600,
    wait_seconds: WaitSeconds = None,
) -> Any:
    """Run a standalone Mechanical APDL input deck in batch mode (independent of Workbench). Returns errors,
    warnings count, output tail and the working folder."""
    job = jobs.submit("MAPDL batch", lambda: run_apdl(settings, input_text, _abspath(input_file), None, jobname,
                                                      nproc, extra_args, timeout_s), queue="aux")
    return await _resolve(job, wait_seconds)


@mcp.resource("ansys://guide/{topic}")
def guide_resource(topic: str) -> str:
    """Cheat sheets (workflow, locations, mechanical_api, workbench_api, student, fluent, spaceclaim)."""
    return guides.GUIDES.get(topic, "Unknown topic. Available: " + ", ".join(guides.topics()))


def _on_exit() -> None:
    mode = settings.on_exit
    b = manager.backend
    if b is None or mode == "keep":
        return
    try:
        if getattr(b, "name", "") == "bridge" and b.session_dir is not None:
            from .backends.bridge import _write_json_atomic
            code = ("_mcp_result = None\n"
                    "if _mcp_args.get('save') and mcp_project_file():\n"
                    "    Save(Overwrite=True)\n")
            (b.session_dir / "shutdown_requested").write_text(str(time.time()), encoding="utf-8")
            _write_json_atomic(b.req_dir / "999999_shutdown.json",
                               {"id": "999999_shutdown", "code": code, "args": {"save": mode == "save_close"},
                                "label": "shutdown", "shutdown": True})
        else:
            b.stop(save=(mode == "save_close"))
    except Exception as e:  # pragma: no cover
        log.warning("shutdown failed: %s", e)


def main(argv: Optional[list] = None) -> None:
    parser = argparse.ArgumentParser(prog="ansys-workbench-mcp", description=__doc__)
    parser.add_argument("--check", action="store_true", help="print detected Ansys installations and exit")
    parser.add_argument("--version", action="version", version=__version__)
    opts = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(levelname)s %(message)s")
    if opts.check:
        print(ansys_find_installations())
        return
    settings.ensure_dirs()
    atexit.register(_on_exit)
    mcp.run()


if __name__ == "__main__":
    main()
