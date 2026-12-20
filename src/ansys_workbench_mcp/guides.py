"""Cheat sheets served by the ansys_get_guide tool (and as MCP resources)."""

GUIDES: dict[str, str] = {}

GUIDES["workflow"] = r"""
# Typical workflows with this MCP server

## Static structural (one part, fixed at one end, loaded at the other)
1. wb_start_session                       (optional; any tool auto-starts Workbench)
2. wb_new_project
3. wb_create_system template="Static Structural"
4. wb_import_geometry system="SYS" path="C:/models/bracket.step"
5. wb_add_library_material name="Aluminum Alloy"      (Structural Steel is already there)
6. mech_get_geometry                      -> body names, face ids, areas, centroids, bbox
7. mech_assign_material material="Aluminum Alloy"
8. mech_create_named_selection name="fixed" location={"faces": {"axis": "x", "at": "min"}}
   mech_create_named_selection name="load"  location={"faces": {"axis": "x", "at": "max"}}
9. mech_mesh element_size="5 [mm]"        -> check nodes < 128k (Student limit)
10. mech_add_load kind="fixed_support" location="fixed"
    mech_add_load kind="force" location="load" values={"y": "-1000 [N]"}
11. mech_add_result kind="total_deformation";  mech_add_result kind="equivalent_stress"
12. mech_solve                            (long -> may return job_id; poll job_wait)
13. mech_get_results;  mech_export_result_image object="Equivalent Stress"
14. wb_save_project path="C:/work/bracket.wbpj"

## Modal on the same model
wb_create_system template="Modal" share_from="SYS"   (shares Engineering Data, Geometry, Model)
then loads/supports in the new analysis: mech_add_load ... analysis=1 (index in Mechanical)
mech_set_properties object="analysis_settings:1" properties={"MaximumModesToFind": 6}
mech_solve analysis=1;  mech_get_results analysis=1  -> time_or_frequency_steps = natural frequencies

## Steady-state thermal
template="Steady-State Thermal"; loads: temperature, convection (FilmCoefficient, AmbientTemperature),
heat_flux, heat_flow, internal_heat_generation; results: temperature, total_heat_flux.

## Parameter study / design of experiments
1. Promote inputs/outputs to Workbench parameters:
   - CAD parameters: in SpaceClaim/Discovery/DesignModeler name them with the "DS_" prefix
     (default key) before import -> they appear automatically as P1, P2, ...
   - Mechanical properties: mech_create_parameter object=<load or result> property="Magnitude"/"Maximum"
2. wb_list_parameters -> names P1..Pn, usage Input/Output
3. wb_run_parameter_study rows=[{"P1": "10 [mm]"}, {"P1": "12 [mm]"}, ...]   (long; job_wait)
   or wb_create_design_points + wb_update_design_points + wb_export_design_points
4. Optimisation loop: the assistant can read outputs and choose the next rows itself.

## Fluent (Fluid Flow (Fluent) system)
template="Fluid Flow" (Workbench 2026 R1: no solver argument needed); geometry import as usual; mesh via Meshing app:
mech_mesh(system=..., component="Mesh", ...) and mech_create_named_selection(component="Mesh")
to name inlet/outlet/wall; then fluent_send_commands with TUI commands. Student limit: 1M cells.

## When a high-level tool is not enough
- wb_run_script   : any Workbench journal code (IronPython). Set _mcp_result to return data.
- mech_run_script : any Mechanical scripting code (ExtAPI/Model/DataModel). Set _mcp_result.
Read ansys_get_guide("workbench_api") / ("mechanical_api") first.
"""

GUIDES["locations"] = r"""
# Location specs (used by every `location` argument and by Location-type properties)

"fixed"                                   -> named selection called "fixed"
{"named_selection": "fixed"}              -> same
[12, 15]  or {"ids": [12, 15]}            -> geometry entity ids (from mech_get_geometry)
{"bodies": ["Solid"]} / {"all_bodies": true}
{"faces": {...criteria}}  {"edges": {...}}  {"vertices": {...}}  {"bodies": {...criteria}}
{"object": "Remote Point"}                -> a tree object (e.g. coordinate system, remote point)

Criteria (combine freely; applied in this order):
  "body": "Solid" | ["A","B"]       restrict to these bodies
  "ids": [..]                       restrict to these ids
  "surface_type": "plane"|"cylinder"|"cone"|"sphere"|"torus"|"spline"   (faces; edges use curve type)
  "min_area"/"max_area" (faces), "min_length"/"max_length" (edges), "min_size"/"max_size"
  "axis": "x"|"y"|"z" with "at": "min"|"max"    -> entities whose centroid is extreme along axis
  "axis": "z", "value": 0.05, "tol": 1e-6        -> centroid coordinate == value (geometry units)
  "near": [x, y, z], "count": 1                  -> closest centroid(s) to a point
  "largest": n / "smallest": n                   -> by area / length / volume
Coordinates are raw geometry values (often metres). Check mech_get_geometry's bounding_box first.
Tip: create named selections once (mech_create_named_selection) and refer to them by name.
"""

GUIDES["mechanical_api"] = r"""
# Mechanical scripting cheat sheet (for mech_run_script; runs inside Mechanical)
Globals: ExtAPI, Model, DataModel, Tree, Graphics, Quantity, enums (LoadDefineBy, ...).
Helpers from this server are also available: m_obj(ref), m_selection(spec), m_set_props(obj, dict),
m_analysis(i), m_bodies(), m_query(kind, crit), m_q("10 [mm]"), m_info(obj), m_tree(), m_results(i).
Return data by assigning _mcp_result = {...}. Arguments arrive in _mcp_args.

analysis = Model.Analyses[0]; solution = analysis.Solution; settings = analysis.AnalysisSettings
mesh = Model.Mesh; mesh.ElementSize = Quantity("5 [mm]"); mesh.GenerateMesh(); mesh.Nodes; mesh.Elements
sz = mesh.AddSizing(); sz.Location = m_selection("hole"); sz.ElementSize = Quantity("1 [mm]")
bodies = Model.Geometry.GetChildren(DataModelObjectCategory.Body, True); bodies[0].Material = "Structural Steel"
sel = ExtAPI.SelectionManager.CreateSelectionInfo(SelectionTypeEnum.GeometryEntities); sel.Ids = [face_id]
ns = Model.AddNamedSelection(); ns.Name = "fixed"; ns.Location = sel
fs = analysis.AddFixedSupport(); fs.Location = ns
f = analysis.AddForce(); f.Location = sel; f.DefineBy = LoadDefineBy.Components
f.YComponent.Output.DiscreteValues = [Quantity("-1000 [N]")]
p = analysis.AddPressure(); p.Location = sel; p.Magnitude.Output.DiscreteValues = [Quantity("1 [MPa]")]
g = analysis.AddEarthGravity()
settings.NumberOfSteps = 2; settings.SetStepEndTime(2, Quantity("2 [s]")); settings.LargeDeflection = True
settings.MaximumModesToFind = 6   (modal)
td = solution.AddTotalDeformation(); eqv = solution.AddEquivalentStress()
dd = solution.AddDirectionalDeformation(); dd.NormalOrientation = NormalOrientationType.YAxis
r = solution.AddForceReaction(); r.LocationMethod = LocationDefinitionMethod.BoundaryCondition; r.BoundaryConditionSelection = fs
solution.Solve(True); solution.Status; td.Maximum; eqv.Maximum; r.Total
reader = analysis.GetResultsData(); reader.ListTimeFreq; reader.Dispose()
cmd = analysis.AddCommandSnippet(); cmd.Input = "/prep7 ..."   (APDL)
obj.CreateParameter("Magnitude")   -> exposes a property as a Workbench parameter
ExtAPI.Application.ActiveUnitSystem = MechanicalUnitSystem.StandardNMM
contacts: Model.Connections (auto-generated); conn = Model.Connections.AddConnectionGroup()
Tabular load: f.YComponent.Inputs[0].DiscreteValues = [Quantity("0 [s]"), Quantity("1 [s]")]
              f.YComponent.Output.DiscreteValues = [Quantity("0 [N]"), Quantity("-1000 [N]")]
Explore unknown objects: mech_get_object (lists properties and Add* methods).
"""

GUIDES["workbench_api"] = r"""
# Workbench journal cheat sheet (for wb_run_script; IronPython 2.7 inside Workbench)
Return data with _mcp_result = ...; inputs in _mcp_args. Helpers: mcp_get_system(name),
mcp_list_systems(), mcp_project_info(), mcp_list_parameters(), mcp_list_design_points(), mcp_messages().

Reset()                                   # new project
Open(FilePath="C:/w/p.wbpj"); Save(FilePath="C:/w/p.wbpj", Overwrite=True); Save(Overwrite=True)
Archive(FilePath="C:/w/p.wbpz"); Unarchive(ArchivePath=..., ProjectPath=..., Overwrite=True)
GetAllSystems(); s = GetSystem(Name="SYS"); s.DisplayText = "Bracket"; s.Delete()
t = GetTemplate(TemplateName="Static Structural", Solver="ANSYS"); s = t.CreateSystem()
s2 = GetTemplate(TemplateName="Modal", Solver="ANSYS").CreateSystem(
        ComponentsToShare=[s.GetComponent(Name="Engineering Data"), s.GetComponent(Name="Geometry"),
                           s.GetComponent(Name="Model")], Position="Right", RelativeTo=s)
geo = s.GetContainer(ComponentName="Geometry"); geo.SetFile(FilePath="C:/m/part.step")
ed = s.GetContainer(ComponentName="Engineering Data"); ed.ImportMaterial(Name="Aluminum Alloy", Source="General_Materials.xml")
m = ed.CreateMaterial(Name="MySteel"); p = m.CreateProperty(Name="Density"); p.SetData(Variables=["Density"], Values=[["7850 [kg m^-3]"]])
model = s.GetContainer(ComponentName="Model"); model.Edit(Interactive=False); model.SendCommand(Language="Python", Command="...")
s.GetComponent(Name="Solution").Update(AllDependencies=True); Update()   # whole project
GetComponentState(comp)
Parameters.GetAllParameters(); Parameters.GetParameter(Name="P1"); Parameters.GetAllDesignPoints()
dp = Parameters.GetDesignPoint(Name="0"); dp.SetParameterExpression(Parameter=p, Expression="12 [mm]")
dp.GetParameterValue(Parameter=p); new = Parameters.CreateDesignPoint(Retained=False)
UpdateAllDesignPoints(DesignPoints=[dp0, dp1]); Parameters.ExportAllDesignPointsData(FilePath="C:/w/dp.csv")
Parameters.CreateParameter(Entity=..., PropertyName=...)
GetMessages()  -> m.Summary
Templates: "Static Structural", "Modal", "Transient Structural", "Harmonic Response", "Eigenvalue Buckling",
"Random Vibration", "Response Spectrum", "Steady-State Thermal", "Transient Thermal" (Solver "ANSYS"),
"Fluid Flow" (Solver "FLUENT" or "CFX"), "Explicit Dynamics", component systems "Geometry", "Mesh", "EngData".
Exact names follow the Toolbox; record a journal in the GUI (File > Scripting > Record Journal) to confirm.
"""

GUIDES["student"] = r"""
# Ansys Student 2026 R1 notes
- Size limits: structural & thermal physics 128K nodes/elements; fluids 1M cells/nodes.
  Contacts add extra nodes. If a solve fails with a license/size message, coarsen the mesh:
  larger element_size, element_order="Linear", fewer local refinements, use symmetry.
- Everything here runs on your own PC. Workbench is started with RunWB2.exe from
  C:\Program Files\ANSYS Inc\ANSYS Student\v261\Framework\bin\Win64 (auto-detected).
- Start the Workbench GUI once by hand after installing (accept the license/agreement prompts).
- Only one Workbench session per MCP server; Student may also restrict parallel solver cores.
- The built-in Student license has an expiry date; reinstall the newest Student release when it expires.
"""

GUIDES["fluent"] = r"""
# Fluent via Workbench (fluent_send_commands)
Commands are Fluent TUI strings, sent to the Setup (or Solution) cell. Examples:
  /define/models/viscous/kw-sst yes
  /define/boundary-conditions/velocity-inlet inlet no no yes yes no 2 no 0 no 300 no no yes 5 10
  /solve/initialize/hyb-initialization
  /solve/iterate 200
  /report/surface-integrals/area-weighted-avg outlet () pressure no
Prompts differ between versions: open Fluent interactively once and type the command to see its prompts,
or use Scheme (ti-menu-load-string "..."). The tool waits until the Fluent editor is ready and returns the console output Fluent printed for the commands
(read from the transcript Workbench keeps in <project>_files/dp0/<system>/Fluent/<component>.trn).
For scripted sweeps use PyFluent on the .cas.h5 written with /file/write-case.
launcher={"Precision": "Double", "RunParallel": True, "NumberOfProcessors": 4} sets launch options.
Student: 1M cells.
"""

GUIDES["spaceclaim"] = r"""
# Geometry scripting (geom_run_script)
editor="spaceclaim" (default) runs a SpaceClaim Python script on the system's Geometry cell.
Best way to get correct code: in SpaceClaim use File > Scripting (Script Editor) "Record", do the
modelling by hand, then reuse the recorded script. Simple example (SpaceClaim API):
  ClearAll()
  BlockBody.Create(Point.Create(MM(0), MM(0), MM(0)), Point.Create(MM(100), MM(20), MM(10)), ExtrudeType.ForceIndependent)
Driving parameters: create a Group with a driving dimension named e.g. "DS_length"; Workbench then
publishes it as a parameter (P#) that design points can change.
editor="designmodeler" sends DesignModeler JScript instead. Most robust alternative: build the CAD in any
tool, export STEP/IGES/Parasolid and use wb_import_geometry.
"""


def topics() -> list[str]:
    return sorted(GUIDES)
