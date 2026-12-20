"""Minimal stand-ins for the Workbench journal and Mechanical APIs (tests only)."""

import itertools
import os
import re

def _write(path, mode, text):
    f = open(path, mode)
    try:
        f.write(text)
    finally:
        f.close()


def _read(path):
    f = open(path)
    try:
        return f.read()
    finally:
        f.close()


class FakeMsg(object):
    def __init__(self, summary, severity="Info"):
        self.Summary = summary
        self.Severity = severity
        self.Details = ""


class FakeState(object):
    def __init__(self, state):
        self.State = state
        self.Message = None


class FakeComponent(object):
    def __init__(self, system, name):
        self.system = system
        self.Name = name
        self.DisplayText = name
        self.state = "Unfulfilled" if name in ("Geometry", "Model", "Setup", "Solution", "Results", "Mesh") else "UpToDate"

    def Update(self, AllDependencies=False):
        self.state = "UpToDate"

    def Refresh(self):
        pass


class FakeGeometryProps(object):
    def __init__(self):
        self.GeometryImportAnalysisType = "AnalysisType_3D"
        self.ParameterKey = "DS"


class FakeContainer(object):
    def __init__(self, system, name):
        self.system = system
        self.name = name
        self.file = None
        self.materials = ["Structural Steel"]
        self.props = FakeGeometryProps()
        self.sent = []
        self.mech_ns = None

    # Geometry
    def SetFile(self, FilePath):
        self.file = FilePath
        self.system.project.add_parameter("P1", "DS_length", "Input", "100 [mm]")
        self.system.comp("Geometry").state = "UpToDate"
        for n in ("Model", "Mesh"):
            if self.system.has(n):
                self.system.comp(n).state = "RefreshRequired"

    def GetGeometryProperties(self):
        return self.props

    def RunScript(self, ScriptFile, **kw):
        self.sent.append(_read(ScriptFile))

    # Engineering data
    def ImportMaterial(self, Name, Source):
        if Name not in self.materials:
            self.materials.append(Name)
        return FakeMaterial(Name)

    def CreateMaterial(self, Name):
        if Name not in self.materials:
            self.materials.append(Name)
        return FakeMaterial(Name)

    def GetMaterial(self, Name):
        return FakeMaterial(Name) if Name in self.materials else None

    def GetMaterials(self):
        return [FakeMaterial(n) for n in self.materials]

    # Editors
    def Edit(self, Interactive=True, **kw):
        pass

    def Exit(self):
        pass

    def GetFluentLauncherSettings(self):
        return FakeLauncher()

    def SendCommand(self, Command, Language=None):
        if Language == "Python":
            if self.mech_ns is None:
                self.mech_ns = make_mechanical_namespace(self.system)
            exec(compile(Command, "<fake-mechanical>", "exec"), self.mech_ns)
        else:
            self.sent.append(Command)
            m = re.match(r'/file/start-transcript "(.*)"', Command)
            if m:
                self.transcript = m.group(1)
                _write(self.transcript, "w", "Fluent transcript\n")
            elif getattr(self, "transcript", None) and not Command.startswith("/file/stop"):
                _write(self.transcript, "a", "> %s\nok\n" % Command)


class FakeLauncher(object):
    def SetEntityProperties(self, Properties):
        self.props = Properties


class FakeMaterial(object):
    def __init__(self, name):
        self.Name = name
        self.DisplayName = name

    def CreateProperty(self, Name, **kw):
        return FakeMatProp(Name)

    def GetProperty(self, Name):
        return None


class FakeMatProp(object):
    def __init__(self, name):
        self.name = name

    def SetData(self, Variables, Values, **kw):
        assert isinstance(Values[0][0], str)


TEMPLATE_COMPONENTS = {
    "Static Structural": ["Engineering Data", "Geometry", "Model", "Setup", "Solution", "Results"],
    "Modal": ["Engineering Data", "Geometry", "Model", "Setup", "Solution", "Results"],
    "Steady-State Thermal": ["Engineering Data", "Geometry", "Model", "Setup", "Solution", "Results"],
    "Fluid Flow": ["Geometry", "Mesh", "Setup", "Solution", "Results"],
}


class FakeSystem(object):
    def __init__(self, project, name, display, comps):
        self.project = project
        self.Name = name
        self.DisplayText = display
        self.Type = display
        self._comps = dict((c, FakeComponent(self, c)) for c in comps)
        self._containers = dict((c, FakeContainer(self, c)) for c in comps)

    @property
    def Components(self):
        return list(self._comps.values())

    def has(self, n):
        return n in self._comps

    def comp(self, n):
        return self._comps[n]

    def GetComponent(self, Name):
        if Name not in self._comps:
            raise Exception("no component " + Name)
        return self._comps[Name]

    def GetContainer(self, ComponentName):
        if ComponentName not in self._containers:
            raise Exception("no container " + ComponentName)
        return self._containers[ComponentName]

    def Delete(self):
        self.project.systems.remove(self)

    def Update(self, AllDependencies=False):
        for c in self._comps.values():
            c.state = "UpToDate"


class FakeTemplate(object):
    def __init__(self, project, name, solver):
        if name not in TEMPLATE_COMPONENTS:
            raise Exception("Template '%s' not found" % name)
        self.project = project
        self.name = name

    def CreateSystem(self, ComponentsToShare=None, Position=None, RelativeTo=None):
        n = len(self.project.systems)
        name = "SYS" if n == 0 else "SYS %d" % n
        s = FakeSystem(self.project, name, self.name, TEMPLATE_COMPONENTS[self.name])
        if ComponentsToShare:
            for c in ComponentsToShare:
                s._containers[c.Name] = c.system._containers[c.Name]
        self.project.systems.append(s)
        return s


class FakeParameter(object):
    def __init__(self, name, display, usage, expr):
        self.Name = name
        self.DisplayText = display
        self.Usage = usage
        self.Expression = expr
        self.Description = ""

    @property
    def Value(self):
        return self.Expression


class FakeDesignPoint(object):
    def __init__(self, project, name):
        self.project = project
        self.Name = name
        self.DisplayText = "DP " + name
        self.Retained = False
        self.Exported = False
        self.IsUpToDate = False
        self.Note = ""
        self.values = {}

    def SetParameterExpression(self, Parameter, Expression):
        self.values[Parameter.Name] = Expression
        self.IsUpToDate = False

    def GetParameterValue(self, Parameter):
        if Parameter.Name in self.values:
            return self.values[Parameter.Name]
        return Parameter.Expression

    def Delete(self):
        if self.Name == "0":
            raise Exception("cannot delete the current design point")
        self.project.dps.remove(self)


def _num(expr):
    m = re.match(r"\s*([-+0-9.eE]+)", str(expr))
    return float(m.group(1)) if m else 0.0


class FakeParameters(object):
    def __init__(self, project):
        self.project = project

    def GetAllParameters(self):
        return list(self.project.params)

    def GetParameter(self, Name):
        for p in self.project.params:
            if p.Name == Name:
                return p
        return None

    def GetAllDesignPoints(self):
        return list(self.project.dps)

    def GetDesignPoint(self, Name):
        for d in self.project.dps:
            if d.Name == Name:
                return d
        return None

    def CreateDesignPoint(self, Retained=False, Exported=False):
        dp = FakeDesignPoint(self.project, str(next(self.project.dp_counter)))
        dp.Retained = Retained
        self.project.dps.append(dp)
        return dp

    def ExportAllDesignPointsData(self, FilePath):
        with open(FilePath, "w") as f:
            names = [p.Name for p in self.project.params]
            f.write("Name," + ",".join(names) + "\n")
            for d in self.project.dps:
                f.write(d.Name + "," + ",".join(str(d.GetParameterValue(p)) for p in self.project.params) + "\n")


class FakeProject(object):
    def __init__(self):
        self.reset()

    def reset(self):
        self.systems = []
        self.file = ""
        self.params = []
        self.dps = []
        self.dp_counter = itertools.count(1)
        self.dps.append(FakeDesignPoint(self, "0"))
        self.messages = [FakeMsg("Project reset")]

    def add_parameter(self, name, display, usage, expr):
        if not any(p.Name == name for p in self.params):
            self.params.append(FakeParameter(name, display, usage, expr))
        return name

    def next_param_name(self):
        return "P%d" % (len(self.params) + 1)


def make_workbench_namespace():
    project = FakeProject()
    params = FakeParameters(project)

    def GetAllSystems():
        return list(project.systems)

    def GetSystem(Name):
        for s in project.systems:
            if s.Name == Name:
                return s
        raise Exception("no system " + Name)

    def GetTemplate(TemplateName, Solver=None):
        return FakeTemplate(project, TemplateName, Solver)

    def Reset():
        project.reset()

    def Open(FilePath):
        project.reset()
        project.file = FilePath

    def Save(FilePath=None, Overwrite=False):
        if FilePath:
            project.file = FilePath
        if not project.file:
            raise Exception("no path")
        _write(project.file, "w", "fake project")

    def Archive(FilePath, **kw):
        _write(FilePath, "w", "fake archive")

    def Unarchive(ArchivePath, ProjectPath, Overwrite=False):
        project.reset()
        project.file = ProjectPath

    def Update():
        for s in project.systems:
            s.Update()

    def Refresh():
        pass

    def UpdateAllDesignPoints(DesignPoints=None, ErrorBehavior=None):
        for dp in DesignPoints or project.dps:
            for p in project.params:
                if p.Usage == "Output":
                    dp.values[p.Name] = "%g [mm]" % (_num(dp.GetParameterValue(project.params[0])) * 0.001)
            dp.IsUpToDate = True

    def Set(**kw):
        return kw

    return {
        "__name__": "__main__",
        "_fake_project": project,
        "Parameters": params,
        "GetAllSystems": GetAllSystems,
        "GetSystem": GetSystem,
        "GetTemplate": GetTemplate,
        "Reset": Reset,
        "Open": Open,
        "Save": Save,
        "Archive": Archive,
        "Unarchive": Unarchive,
        "Update": Update,
        "Refresh": Refresh,
        "UpdateAllDesignPoints": UpdateAllDesignPoints,
        "GetProjectFile": lambda: project.file,
        "GetProjectDirectory": lambda: os.path.dirname(project.file) if project.file else "",
        "GetUserFilesDirectory": lambda: "",
        "GetMessages": lambda: list(project.messages),
        "GetComponentState": lambda c: FakeState(c.state),
        "Set": Set,
    }


_ids = itertools.count(1)


class FakeEnum(object):
    def __init__(self, name):
        self.name = name

    def GetType(self):
        return _EnumType()

    def __str__(self):
        return self.name

    def __eq__(self, other):
        return isinstance(other, FakeEnum) and other.name == self.name

    def __hash__(self):
        return hash(self.name)


class _EnumType(object):
    IsEnum = True


def make_enum(clsname, members):
    cls = type(clsname, (FakeEnum,), {})
    for m in members:
        setattr(cls, m, cls(m))
    return cls


LoadDefineBy = make_enum("LoadDefineBy", ["Vector", "Components"])
ElementOrder = make_enum("ElementOrder", ["ProgramControlled", "Linear", "Quadratic"])
MethodType = make_enum("MethodType", ["Automatic", "HexDominant", "Sweep", "MultiZone", "AllTriAllTet"])
NormalOrientationType = make_enum("NormalOrientationType", ["XAxis", "YAxis", "ZAxis"])
LocationDefinitionMethod = make_enum("LocationDefinitionMethod", ["GeometrySelection", "BoundaryCondition"])
MechanicalUnitSystem = make_enum("MechanicalUnitSystem", ["StandardMKS", "StandardNMM", "StandardCGS"])
ViewOrientationType = make_enum("ViewOrientationType", ["Iso", "Front", "Top"])
GraphicsImageExportFormat = make_enum("GraphicsImageExportFormat", ["PNG"])
GraphicsResolutionType = make_enum("GraphicsResolutionType", ["EnhancedResolution"])
GraphicsBackgroundType = make_enum("GraphicsBackgroundType", ["White"])
SelectionTypeEnum = make_enum("SelectionTypeEnum", ["GeometryEntities"])


class DataModelObjectCategory(object):
    Body = "Body"


class Quantity(object):
    def __init__(self, text, unit=None):
        if unit is not None:
            self.Value, self.Unit = float(text), unit
            return
        m = re.match(r"^\s*([-+0-9.eE]+)\s*(?:\[(.*)\])?\s*$", str(text))
        if not m:
            raise ValueError("bad quantity %r" % (text,))
        self.Value = float(m.group(1))
        self.Unit = (m.group(2) or "").strip()

    def __str__(self):
        return "%g [%s]" % (self.Value, self.Unit) if self.Unit else "%g" % self.Value


class FakeIO(object):
    def __init__(self, values):
        self.DiscreteValues = values


class FakeField(object):
    def __init__(self, unit, value=0.0):
        self.Output = FakeIO([Quantity(value, unit)])
        self.Inputs = [FakeIO([Quantity(0, "s")])]


class Registry(object):
    def __init__(self):
        self.objs = {}

    def add(self, o):
        self.objs[o.ObjectId] = o
        return o

    def GetObjectById(self, i):
        return self.objs.get(i)

    def GetObjectsByName(self, n):
        return [o for o in self.objs.values() if o.Name == n]


class TreeObj(object):
    def __init__(self, reg, name, category, parent=None, **props):
        self.ObjectId = next(_ids)
        self.Name = name
        self.DataModelObjectCategory = category
        self.ObjectState = "FullyDefined"
        self.Suppressed = False
        self.Children = []
        self.Parent = parent
        self._reg = reg
        for k, v in props.items():
            setattr(self, k, v)
        reg.add(self)
        if parent is not None:
            parent.Children.append(self)

    def Delete(self):
        self.Parent.Children.remove(self)
        del self._reg.objs[self.ObjectId]

    def Activate(self):
        pass

    def CreateParameter(self, prop):
        getattr(self, prop)
        proj = self._reg.project
        usage = "Output" if prop in ("Maximum", "Minimum") else "Input"
        name = proj.add_parameter(proj.next_param_name(), "%s %s" % (self.Name, prop), usage, str(getattr(self, prop)))
        return type("P", (), {"Name": name})()


LOAD_DEFAULTS = {
    "FixedSupport": {},
    "Force": {"DefineBy": LoadDefineBy.Vector, "Magnitude": ("N",), "XComponent": ("N",), "YComponent": ("N",),
              "ZComponent": ("N",)},
    "Pressure": {"Magnitude": ("MPa",)},
    "Displacement": {"XComponent": ("mm",), "YComponent": ("mm",), "ZComponent": ("mm",)},
    "Temperature": {"Magnitude": ("C",)},
    "Convection": {"FilmCoefficient": ("W m^-2 C^-1",), "AmbientTemperature": ("C",)},
    "CommandSnippet": {"Input": ""},
}
RESULT_DEFAULTS = {
    "TotalDeformation": "mm", "EquivalentStress": "MPa", "DirectionalDeformation": "mm", "ForceReaction": "N",
}


class Adder(TreeObj):
    def __getattr__(self, name):
        if not name.startswith("Add"):
            raise AttributeError(name)
        kind = name[3:]

        def add():
            props = {"Location": None}
            for k, v in LOAD_DEFAULTS.get(kind, {}).items():
                props[k] = FakeField(v[0]) if isinstance(v, tuple) else v
            if kind in RESULT_DEFAULTS or self.DataModelObjectCategory == "Solution":
                props.update({"Minimum": None, "Maximum": None, "unit": RESULT_DEFAULTS.get(kind, "")})
                if kind == "DirectionalDeformation":
                    props["NormalOrientation"] = NormalOrientationType.XAxis
                if kind == "ForceReaction":
                    props["LocationMethod"] = LocationDefinitionMethod.GeometrySelection
                    props["BoundaryConditionSelection"] = None
                o = ResultObj(self._reg, kind, kind, self, **props)
            elif kind == "Sizing":
                o = Adder(self._reg, "Sizing", "Sizing", self, Location=None, ElementSize=Quantity(0, "mm"))
            elif kind == "AutomaticMethod":
                o = Adder(self._reg, "Method", "AutomaticMethod", self, Location=None, Method=MethodType.Automatic)
            else:
                o = Adder(self._reg, kind, kind, self, **props)
            return o
        return add


class ResultObj(TreeObj):
    def ExportToTextFile(self, path):
        with open(path, "w") as f:
            f.write("Node Number\tValue\n")
            for i in range(1, 51):
                f.write("%d\t%g\n" % (i, i * 0.01))


class GeoFace(object):
    def __init__(self, i, area, centroid, st="GeoSurfacePlane"):
        self.Id, self.Area, self.Centroid, self.SurfaceType = i, area, centroid, st


class GeoVertex(object):
    def __init__(self, i, x, y, z):
        self.Id, self.X, self.Y, self.Z = i, x, y, z


class GeoBody(object):
    def __init__(self):
        L, W, H = 0.1, 0.02, 0.01
        self.Id = 1
        self.Faces = [
            GeoFace(2, W * H, [0, W / 2, H / 2]), GeoFace(3, W * H, [L, W / 2, H / 2]),
            GeoFace(4, L * H, [L / 2, 0, H / 2]), GeoFace(5, L * H, [L / 2, W, H / 2]),
            GeoFace(6, L * W, [L / 2, W / 2, 0]), GeoFace(7, L * W, [L / 2, W / 2, H]),
        ]
        self.Vertices = [GeoVertex(10 + i, x, y, z) for i, (x, y, z) in enumerate(
            [(a, b, c) for a in (0, L) for b in (0, W) for c in (0, H)])]
        self.Edges = []


class Selection(object):
    def __init__(self, t):
        self.Ids = []


class FakeMesh(Adder):
    def GenerateMesh(self):
        size = self.ElementSize.Value or 10.0
        self.Nodes = int(100000 / size)
        self.Elements = int(self.Nodes / 4)


class FakeSolution(Adder):
    def Solve(self, wait=True):
        self.Status = "Done"
        self.ObjectState = "Solved"
        for c in self.Children:
            if isinstance(c, ResultObj):
                c.Minimum = Quantity(0.0, c.unit)
                c.Maximum = Quantity(1.25, c.unit)
        _write(os.path.join(self.Parent.WorkingDir, "solve.out"), "w", "*** NORMAL COMPLETION ***\n")

    def EvaluateAllResults(self):
        pass


class FakeReader(object):
    ListTimeFreq = [1.0]

    def Dispose(self):
        pass


class FakeAnalysis(Adder):
    def GetResultsData(self):
        return FakeReader()


class FakeBody(TreeObj):
    def GetGeoBody(self):
        return self._geo


class FakeGeometry(TreeObj):
    def GetChildren(self, cat, recursive):
        return [c for c in self.Children if c.DataModelObjectCategory == "Body"]


class FakeModel(Adder):
    def AddNamedSelection(self):
        if self.NamedSelections is None:
            self.NamedSelections = TreeObj(self._reg, "Named Selections", "NamedSelections", self)
        return TreeObj(self._reg, "Selection", "NamedSelection", self.NamedSelections, Location=None)


def make_mechanical_namespace(system):
    import tempfile

    reg = Registry()
    reg.project = system.project
    model = FakeModel(reg, "Model", "Model", None, NamedSelections=None)
    geo = FakeGeometry(reg, "Geometry", "Geometry", model)
    part = TreeObj(reg, "Part", "Part", geo)
    body = FakeBody(reg, "Solid", "Body", geo, Material="Structural Steel", Volume=Quantity(2e-5, "m^3"),
                    Mass=Quantity(0.157, "kg"), Nodes=0, Elements=0)
    body._geo = GeoBody()
    del part
    mats = TreeObj(reg, "Materials", "Materials", model)
    ed = system.GetContainer("Engineering Data")
    for n in ed.materials:
        TreeObj(reg, n, "Material", mats)
    model.Geometry, model.Materials = geo, mats
    model.Mesh = FakeMesh(reg, "Mesh", "Mesh", model, ElementSize=Quantity(0, "mm"),
                          ElementOrder=ElementOrder.ProgramControlled, Nodes=0, Elements=0)
    model.Connections = Adder(reg, "Connections", "Connections", model)
    model.CoordinateSystems = Adder(reg, "Coordinate Systems", "CoordinateSystems", model)
    an = FakeAnalysis(reg, system.DisplayText, "Analysis", model, AnalysisType="Static",
                      WorkingDir=tempfile.mkdtemp())
    an.AnalysisSettings = Adder(reg, "Analysis Settings", "AnalysisSettings", an, NumberOfSteps=1,
                                LargeDeflection=False)
    an.Solution = FakeSolution(reg, "Solution", "Solution", an, Status="SolveRequired")
    an.Solution.SolutionInformation = TreeObj(reg, "Solution Information", "SolutionInformation", an.Solution)
    model.Analyses = [an]

    class App(object):
        Messages = []
        ActiveUnitSystem = MechanicalUnitSystem.StandardMKS

    class SelMgr(object):
        @staticmethod
        def CreateSelectionInfo(t):
            return Selection(t)

    class ExtAPI(object):
        Application = App
        SelectionManager = SelMgr
        DataModel = reg

    class Camera(object):
        @staticmethod
        def SetSpecificViewOrientation(v):
            pass

        @staticmethod
        def SetFit():
            pass

    class Graphics(object):
        pass

    Graphics.Camera = Camera

    def export_image(path, fmt, settings):
        with open(path, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)

    Graphics.ExportImage = staticmethod(export_image)

    class _Settings(object):
        pass

    class Ansys(object):
        class Mechanical(object):
            class Graphics(object):
                GraphicsImageExportSettings = _Settings

    ns = {"__name__": "__main__"}
    ns.update(dict(
        ExtAPI=ExtAPI, Model=model, DataModel=reg, Quantity=Quantity, Graphics=Graphics, Ansys=Ansys,
        DataModelObjectCategory=DataModelObjectCategory, SelectionTypeEnum=SelectionTypeEnum,
        LoadDefineBy=LoadDefineBy, ElementOrder=ElementOrder, MethodType=MethodType,
        NormalOrientationType=NormalOrientationType, LocationDefinitionMethod=LocationDefinitionMethod,
        MechanicalUnitSystem=MechanicalUnitSystem, ViewOrientationType=ViewOrientationType,
        GraphicsImageExportFormat=GraphicsImageExportFormat, GraphicsResolutionType=GraphicsResolutionType,
        GraphicsBackgroundType=GraphicsBackgroundType,
    ))
    return ns
