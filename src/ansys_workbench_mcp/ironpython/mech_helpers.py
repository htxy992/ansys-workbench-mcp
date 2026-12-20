# -*- coding: utf-8 -*-
import re

try:
    import System
    from System.Collections.Generic import List as _MList
except Exception:  # not inside .NET (unit tests)
    System = None
    _MList = None

M_NODE_LIMIT = 128000


def _m_safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def m_model():
    try:
        return Model
    except NameError:
        return ExtAPI.DataModel.Project.Model


def m_dm():
    try:
        return DataModel
    except NameError:
        return ExtAPI.DataModel


def m_analyses():
    return list(m_model().Analyses)


def m_analysis(ref=0):
    an = m_analyses()
    if not an:
        raise Exception("This Mechanical model has no analyses")
    if ref is None:
        ref = 0
    if isinstance(ref, _M_STR) and not ref.strip().isdigit():
        low = ref.strip().lower()
        for a in an:
            if str(a.Name).lower() == low:
                return a
        raise Exception("No analysis named '%s'. Analyses: %s" % (ref, ", ".join([str(a.Name) for a in an])))
    i = int(ref)
    if i < 0 or i >= len(an):
        raise Exception("Analysis index %d out of range (0..%d)" % (i, len(an) - 1))
    return an[i]


def _m_named_selections():
    ns = _m_safe(lambda: m_model().NamedSelections, None)
    if ns is None:
        return []
    return list(ns.Children)


def m_find_named_selection(name):
    low = str(name).strip().lower()
    for ns in _m_named_selections():
        if str(ns.Name).lower() == low:
            return ns
    return None


_M_KEYWORDS = {
    "model": lambda i: m_model(),
    "geometry": lambda i: m_model().Geometry,
    "mesh": lambda i: m_model().Mesh,
    "connections": lambda i: m_model().Connections,
    "named_selections": lambda i: m_model().NamedSelections,
    "coordinate_systems": lambda i: m_model().CoordinateSystems,
    "materials": lambda i: m_model().Materials,
    "analysis": lambda i: m_analysis(i),
    "analysis_settings": lambda i: m_analysis(i).AnalysisSettings,
    "solution": lambda i: m_analysis(i).Solution,
    "solution_information": lambda i: m_analysis(i).Solution.SolutionInformation,
}


def m_obj(ref):
    """Resolve an object reference: tree ObjectId (int), keyword ("mesh", "analysis:1",
    "solution", ...), {"id": n} / {"name": s} / {"object": ...}, or a unique object name."""
    if ref is None:
        raise Exception("object reference is empty")
    if isinstance(ref, bool):
        raise Exception("invalid object reference: %r" % ref)
    if isinstance(ref, dict):
        if "object" in ref:
            return m_obj(ref["object"])
        if "id" in ref:
            return m_obj(int(ref["id"]))
        if "name" in ref:
            return m_obj(str(ref["name"]))
        raise Exception("object reference dict needs 'id' or 'name'")
    if isinstance(ref, _M_INT):
        o = m_dm().GetObjectById(int(ref))
        if o is None:
            raise Exception("No Mechanical object with id %s" % ref)
        return o
    if not isinstance(ref, _M_STR):
        return ref  # already an object
    s = ref.strip()
    if s.isdigit():
        return m_obj(int(s))
    key = s.lower()
    idx = 0
    if ":" in key:
        key, _, tail = key.partition(":")
        idx = tail.strip() or 0
    if key in _M_KEYWORDS:
        o = _M_KEYWORDS[key](idx)
        if o is None:
            raise Exception("'%s' does not exist in this model yet" % s)
        return o
    objs = list(m_dm().GetObjectsByName(s) or [])
    if len(objs) == 1:
        return objs[0]
    if len(objs) > 1:
        raise Exception("Name '%s' is ambiguous; use one of the ids: %s" % (s, ", ".join([str(o.ObjectId) for o in objs])))
    raise Exception("No Mechanical object named '%s' (use mech_get_tree to see names and ids)" % s)


def m_info(obj):
    d = {
        "id": _m_safe(lambda: obj.ObjectId),
        "name": m_to_jsonable(_m_safe(lambda: obj.Name)),
        "category": m_to_jsonable(_m_safe(lambda: obj.DataModelObjectCategory)),
    }
    st = _m_safe(lambda: obj.ObjectState)
    if st is not None:
        d["state"] = str(st)
    if _m_safe(lambda: obj.Suppressed, False):
        d["suppressed"] = True
    return d


def m_tree(root=None, max_depth=6, _depth=0):
    root = m_model() if root is None else root
    d = m_info(root)
    if _depth < max_depth:
        kids = _m_safe(lambda: list(root.Children), []) or []
        if kids:
            d["children"] = [m_tree(k, max_depth, _depth + 1) for k in kids]
    return d


_M_PROP_SKIP = ("Children", "Parent", "Properties", "VisibleProperties", "InternalObject", "Comments", "Figures",
                "Images", "PropertyNames", "GraphicsView")


def _m_short(v):
    if v is None or isinstance(v, bool) or isinstance(v, _M_INT) or isinstance(v, float):
        return v
    if isinstance(v, _M_STR):
        return v if len(v) < 300 else v[:300] + "..."
    if m_is_quantity(v):
        return str(v)
    oid = _m_safe(lambda: v.ObjectId, None)
    if oid is not None:
        return {"id": oid, "name": str(_m_safe(lambda: v.Name, ""))}
    if _m_safe(lambda: v.GetType().IsEnum, False):
        return str(v)
    ids = _m_safe(lambda: list(v.Ids), None)
    if ids is not None:
        return {"selection_ids": ids[:200], "count": len(ids)}
    if _m_safe(lambda: v.Output, None) is not None:
        vals = _m_safe(lambda: [str(x) for x in v.Output.DiscreteValues], None)
        return {"field_values": vals}
    s = str(v)
    return s if len(s) < 300 else s[:300] + "..."


def m_object_props(obj, limit=250):
    props = {}
    methods = []
    for n in dir(obj):
        if not n[:1].isupper() or n in _M_PROP_SKIP:
            continue
        try:
            v = getattr(obj, n)
        except Exception:
            continue
        if callable(v) and not m_is_quantity(v):
            if n.startswith("Add") or n in ("Solve", "GenerateMesh", "Delete", "Duplicate", "CreateParameter",
                                            "EvaluateAllResults", "ExportToTextFile", "Activate"):
                methods.append(n)
            continue
        if len(props) < limit:
            props[n] = _m_short(v)
    out = m_info(obj)
    out["properties"] = props
    out["methods"] = sorted(methods)
    return out


def m_bodies(include_suppressed=False):
    geo = m_model().Geometry
    bodies = list(geo.GetChildren(DataModelObjectCategory.Body, True))
    if not include_suppressed:
        bodies = [b for b in bodies if not _m_safe(lambda: b.Suppressed, False)]
    return bodies


def m_find_bodies(spec):
    """spec: "all", a name, an id, or a list of names / tree ids / geo ids."""
    bodies = m_bodies(True)
    if spec is None or spec == "all" or spec is True:
        return [b for b in bodies if not _m_safe(lambda: b.Suppressed, False)]
    if not isinstance(spec, (list, tuple)):
        spec = [spec]
    out = []
    for item in spec:
        hit = None
        for b in bodies:
            gid = _m_safe(lambda: b.GetGeoBody().Id)
            if isinstance(item, _M_INT) and not isinstance(item, bool):
                if b.ObjectId == item or gid == item:
                    hit = b
            elif str(b.Name).lower() == str(item).lower():
                hit = b
            if hit is not None:
                break
        if hit is None:
            raise Exception("No body '%s'. Bodies: %s" % (item, ", ".join([str(b.Name) for b in bodies])))
        out.append(hit)
    return out


def _m_xyz(e, kind):
    if kind == "vertices":
        return [float(e.X), float(e.Y), float(e.Z)]
    c = _m_safe(lambda: list(e.Centroid), None)
    if c:
        return [float(x) for x in c]
    return None


def _m_entities(kind, body_spec=None):
    """Yield (entity, body) for kind in faces|edges|vertices|bodies."""
    out = []
    for b in m_find_bodies(body_spec if body_spec is not None else "all"):
        gb = b.GetGeoBody()
        if kind == "bodies":
            out.append((gb, b))
        elif kind == "faces":
            out += [(f, b) for f in gb.Faces]
        elif kind == "edges":
            out += [(e, b) for e in gb.Edges]
        elif kind == "vertices":
            out += [(v, b) for v in gb.Vertices]
    return out


def m_bbox(body_spec=None):
    xs = []
    for v, b in _m_entities("vertices", body_spec):
        xs.append(_m_xyz(v, "vertices"))
    if not xs:
        return None
    lo = [min([p[i] for p in xs]) for i in range(3)]
    hi = [max([p[i] for p in xs]) for i in range(3)]
    return {"min": lo, "max": hi, "size": [hi[i] - lo[i] for i in range(3)]}


_M_AXES = {"x": 0, "y": 1, "z": 2}


def _m_size(e, kind):
    if kind == "faces":
        return _m_safe(lambda: float(e.Area), 0.0)
    if kind == "edges":
        return _m_safe(lambda: float(e.Length), 0.0)
    if kind == "bodies":
        return _m_safe(lambda: float(e.Volume), 0.0)
    return 0.0


def m_query(kind, crit):
    """Pick geometry entity ids by simple geometric criteria (see ansys_get_guide('locations'))."""
    if kind not in ("faces", "edges", "vertices", "bodies"):
        raise Exception("entity kind must be faces, edges, vertices or bodies")
    crit = crit or {}
    cands = _m_entities(kind, crit.get("body"))
    if "ids" in crit:
        wanted = set([int(i) for i in crit["ids"]])
        cands = [c for c in cands if c[0].Id in wanted]
    st = crit.get("surface_type") or crit.get("type")
    if st:
        st = str(st).lower()
        attr = "SurfaceType" if kind == "faces" else "CurveType"
        cands = [c for c in cands if st in str(_m_safe(lambda: getattr(c[0], attr), "")).lower()]
    for key, cmp_ in (("min_size", 1), ("max_size", -1), ("min_area", 1), ("max_area", -1),
                      ("min_length", 1), ("max_length", -1)):
        if key in crit:
            lim = float(crit[key])
            if cmp_ > 0:
                cands = [c for c in cands if _m_size(c[0], kind) >= lim]
            else:
                cands = [c for c in cands if _m_size(c[0], kind) <= lim]
    pts = [(c, _m_xyz(c[0], kind)) for c in cands]
    pts = [p for p in pts if p[1] is not None]
    bb = m_bbox(crit.get("body"))
    diag = 1.0
    if bb:
        diag = max((sum([s * s for s in bb["size"]])) ** 0.5, 1e-12)
    tol = float(crit.get("tol", 1e-4 * diag))
    if "axis" in crit:
        ax = _M_AXES[str(crit["axis"]).lower()]
        at = str(crit.get("at", "value")).lower()
        if pts:
            if at == "min":
                ref = min([p[1][ax] for p in pts])
            elif at == "max":
                ref = max([p[1][ax] for p in pts])
            else:
                ref = float(crit["value"])
            pts = [p for p in pts if abs(p[1][ax] - ref) <= tol]
    if "near" in crit:
        target = [float(x) for x in crit["near"]]
        pts.sort(key=lambda p: sum([(p[1][i] - target[i]) ** 2 for i in range(3)]))
        pts = pts[:int(crit.get("count", 1))]
    for key, rev in (("largest", True), ("smallest", False)):
        if key in crit:
            pts.sort(key=lambda p: _m_size(p[0][0], kind), reverse=rev)
            pts = pts[:int(crit[key])]
    ids = [p[0][0].Id for p in pts]
    if not ids:
        raise Exception("No %s matched %s" % (kind, json.dumps(crit, ensure_ascii=False)))
    return ids


def m_selection_from_ids(ids):
    sel = ExtAPI.SelectionManager.CreateSelectionInfo(SelectionTypeEnum.GeometryEntities)
    ids = [int(i) for i in ids]
    if _MList is not None:
        sel.Ids = _MList[int](ids)
    else:
        sel.Ids = ids
    return sel


_M_SELECTION_KEYS = ("named_selection", "ids", "faces", "edges", "vertices", "bodies", "all_bodies")


def m_is_selection_spec(v):
    return isinstance(v, dict) and any([k in v for k in _M_SELECTION_KEYS])


def m_selection(spec):
    """Turn a location spec into something assignable to .Location (NamedSelection or SelectionInfo)."""
    if spec is None:
        raise Exception("location is empty")
    if isinstance(spec, _M_STR):
        ns = m_find_named_selection(spec)
        if ns is None:
            raise Exception("No named selection '%s'. Named selections: %s" % (
                spec, ", ".join([str(n.Name) for n in _m_named_selections()]) or "none"))
        return ns
    if isinstance(spec, _M_INT) and not isinstance(spec, bool):
        return m_selection_from_ids([spec])
    if isinstance(spec, (list, tuple)):
        return m_selection_from_ids(spec)
    if not isinstance(spec, dict):
        return spec
    if "object" in spec:
        return m_obj(spec["object"])
    if "named_selection" in spec:
        return m_selection(str(spec["named_selection"]))
    ids = []
    if "ids" in spec:
        ids += [int(i) for i in spec["ids"]]
    if spec.get("all_bodies"):
        ids += [b.GetGeoBody().Id for b in m_find_bodies("all")]
    if "bodies" in spec:
        bs = spec["bodies"]
        if isinstance(bs, dict):
            ids += m_query("bodies", bs)
        else:
            ids += [b.GetGeoBody().Id for b in m_find_bodies(bs)]
    for kind in ("faces", "edges", "vertices"):
        if kind in spec:
            ids += m_query(kind, spec[kind])
    if not ids:
        raise Exception("location spec selected nothing: %s" % json.dumps(spec, ensure_ascii=False))
    return m_selection_from_ids(ids)


def m_location_ids(loc):
    return _m_safe(lambda: [int(i) for i in loc.Ids], None) or _m_safe(lambda: [int(i) for i in loc.Location.Ids], None)


def m_geometry(include_faces=True, include_edges=False, max_entities=400):
    bodies = []
    count = 0
    for b in m_bodies(True):
        gb = _m_safe(lambda: b.GetGeoBody())
        d = {
            "tree_id": b.ObjectId,
            "name": str(b.Name),
            "geo_id": _m_safe(lambda: gb.Id),
            "material": m_to_jsonable(_m_safe(lambda: b.Material)),
            "suppressed": bool(_m_safe(lambda: b.Suppressed, False)),
            "volume": m_to_jsonable(_m_safe(lambda: b.Volume)),
            "mass": m_to_jsonable(_m_safe(lambda: b.Mass)),
            "nodes": _m_safe(lambda: int(b.Nodes)),
            "elements": _m_safe(lambda: int(b.Elements)),
            "face_count": _m_safe(lambda: len(list(gb.Faces))),
            "edge_count": _m_safe(lambda: len(list(gb.Edges))),
        }
        if include_faces and gb is not None:
            faces = []
            for f in gb.Faces:
                if count >= max_entities:
                    d["faces_truncated"] = True
                    break
                faces.append({
                    "id": f.Id,
                    "area": _m_safe(lambda: float(f.Area)),
                    "centroid": _m_safe(lambda: [round(float(x), 9) for x in f.Centroid]),
                    "type": str(_m_safe(lambda: f.SurfaceType, "")).replace("GeoSurface", ""),
                })
                count += 1
            d["faces"] = faces
        if include_edges and gb is not None:
            edges = []
            for e in gb.Edges:
                if count >= max_entities:
                    d["edges_truncated"] = True
                    break
                edges.append({
                    "id": e.Id,
                    "length": _m_safe(lambda: float(e.Length)),
                    "centroid": _m_safe(lambda: [round(float(x), 9) for x in e.Centroid]),
                    "type": str(_m_safe(lambda: e.CurveType, "")).replace("GeoCurve", ""),
                })
                count += 1
            d["edges"] = edges
        bodies.append(d)
    nss = []
    for ns in _m_named_selections():
        nss.append({"id": ns.ObjectId, "name": str(ns.Name), "ids": (m_location_ids(ns) or [])[:100]})
    return {
        "bodies": bodies,
        "bounding_box": _m_safe(lambda: m_bbox()),
        "named_selections": nss,
        "length_unit_note": "Face areas/centroids/bounding box are raw geometry (GeoData) values; "
                            "their length unit is the CAD/geometry unit (often metres).",
        "active_unit_system": m_to_jsonable(_m_safe(lambda: ExtAPI.Application.ActiveUnitSystem)),
    }


def m_create_named_selection(name, location):
    sel = m_selection(location)
    ns = m_model().AddNamedSelection()
    ns.Name = name
    ns.Location = sel
    out = m_info(ns)
    out["ids"] = m_location_ids(ns)
    return out


_M_ALIASES = {
    "x": "XComponent", "y": "YComponent", "z": "ZComponent",
    "location": "Location", "name": "Name", "suppressed": "Suppressed",
    "magnitude": "Magnitude", "define_by": "DefineBy",
}
_M_LOCATION_PROPS = ("Location", "SourceLocation", "TargetLocation", "ReferenceLocation", "MobileLocation",
                     "Geometry", "ContactLocation", "TargetGeometry", "SourceGeometry")
_M_FIRST_PROPS = ("Location", "SourceLocation", "TargetLocation", "DefineBy", "LocationMethod", "Method",
                  "ScopingMethod", "NormalOrientation", "CoordinateSystem")


def m_prop_name(key):
    if key in _M_ALIASES:
        return _M_ALIASES[key]
    if "_" in key or key[:1].islower():
        return "".join([p[:1].upper() + p[1:] for p in key.split("_") if p])
    return key


def m_is_field(v):
    out = _m_safe(lambda: v.Output, None)
    return out is not None and _m_safe(lambda: out.DiscreteValues, None) is not None


_M_NUM_UNIT = re.compile(r"^\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(.*?)\s*$")


def m_q(value, default_unit=None):
    """Make a Quantity from "10 [mm]", "10 mm", 10 (with default_unit) or pass a Quantity through."""
    if m_is_quantity(value):
        return value
    if isinstance(value, dict) and "value" in value:
        return m_q(value["value"], value.get("unit") or default_unit)
    if isinstance(value, bool):
        return value
    if isinstance(value, _M_INT) or isinstance(value, float):
        if default_unit is not None:
            return Quantity("%r [%s]" % (float(value), default_unit))
        return Quantity("%r" % float(value))
    s = str(value).strip()
    if "[" in s:
        return Quantity(s)
    m = _M_NUM_UNIT.match(s)
    if m:
        unit = m.group(2) or default_unit
        if unit:
            return Quantity("%s [%s]" % (m.group(1), unit))
        return Quantity(m.group(1))
    raise Exception("cannot read a quantity from %r (use e.g. '10 [mm]')" % (value,))


def _m_unit_of(q):
    return _m_safe(lambda: str(q.Unit), None) if m_is_quantity(q) else None


def m_set_field(field, value):
    """Constant, list or {"values": [...], "times": [...]} for loads defined by a Field."""
    cur_unit = _m_safe(lambda: _m_unit_of(list(field.Output.DiscreteValues)[0]), None)
    times = None
    if isinstance(value, dict) and "values" in value:
        values = value["values"]
        times = value.get("times")
    elif isinstance(value, (list, tuple)):
        values = list(value)
    else:
        values = [value]
    if times:
        field.Inputs[0].DiscreteValues = [m_q(t, "s") for t in times]
    field.Output.DiscreteValues = [m_q(v, cur_unit) for v in values]


def _m_enum(cur, value):
    t = _m_safe(lambda: cur.GetType(), None)
    if t is None or not _m_safe(lambda: t.IsEnum, False):
        return None
    name = str(value).split(".")[-1].strip()
    if System is not None:
        try:
            return System.Enum.Parse(t, name, True)
        except Exception:
            pass
    try:
        return getattr(type(cur), name)
    except AttributeError:
        valid = _m_safe(lambda: [str(n) for n in System.Enum.GetNames(t)], None)
        raise Exception("'%s' is not a valid value%s" % (name, (" (valid: %s)" % ", ".join(valid)) if valid else ""))


def m_set_prop(obj, key, value):
    pname = m_prop_name(key)
    if isinstance(value, dict) and "object" in value and len(value) == 1:
        setattr(obj, pname, m_obj(value["object"]))
        return
    if pname in _M_LOCATION_PROPS or m_is_selection_spec(value):
        setattr(obj, pname, m_selection(value))
        return
    try:
        cur = getattr(obj, pname)
    except Exception:
        raise Exception("'%s' has no property '%s' (see mech_get_object for valid names)" % (
            _m_safe(lambda: obj.Name, "object"), pname))
    if m_is_field(cur):
        m_set_field(cur, value)
        return
    if m_is_quantity(cur) and not m_is_quantity(value):
        setattr(obj, pname, m_q(value, _m_unit_of(cur)))
        return
    if isinstance(value, _M_STR) and cur is not None:
        ev = _m_enum(cur, value)
        if ev is not None:
            setattr(obj, pname, ev)
            return
    if isinstance(value, _M_STR) and cur is None and _M_NUM_UNIT.match(value) and "[" in value:
        setattr(obj, pname, m_q(value))
        return
    setattr(obj, pname, value)


def m_set_props(obj, props):
    """Set many properties; Location/DefineBy first. Returns a list of error strings."""
    if not props:
        return []
    keys = list(props.keys())
    names = [m_prop_name(k) for k in keys]
    keys.sort(key=lambda k: 0 if m_prop_name(k) in _M_FIRST_PROPS else 1)
    errors = []
    if (("XComponent" in names or "YComponent" in names or "ZComponent" in names)
            and "DefineBy" not in names and _m_safe(lambda: obj.DefineBy, None) is not None):
        try:
            m_set_prop(obj, "DefineBy", "Components")
        except Exception as e:
            errors.append("DefineBy=Components: %s" % e)
    for k in keys:
        try:
            m_set_prop(obj, k, props[k])
        except Exception as e:
            errors.append("%s: %s" % (m_prop_name(k), e))
    return errors


def m_add(parent, method, location=None, props=None, name=None):
    p = m_obj(parent)
    if not method.startswith("Add"):
        method = "Add" + method
    fn = getattr(p, method, None)
    if fn is None:
        adds = [n for n in dir(p) if n.startswith("Add")]
        raise Exception("'%s' has no method %s. Available: %s" % (_m_safe(lambda: p.Name, parent), method, ", ".join(adds)))
    obj = fn()
    errors = []
    if location is not None:
        try:
            m_set_prop(obj, "Location", location)
        except Exception as e:
            errors.append("Location: %s" % e)
    errors += m_set_props(obj, props or {})
    if name:
        try:
            obj.Name = name
        except Exception as e:
            errors.append("Name: %s" % e)
    out = m_info(obj)
    if errors:
        out["property_errors"] = errors
    return out


def m_delete(ref):
    o = m_obj(ref)
    info = m_info(o)
    o.Delete()
    return {"deleted": info}


_M_LOADS = {
    "fixed_support": "AddFixedSupport", "displacement": "AddDisplacement", "force": "AddForce",
    "pressure": "AddPressure", "moment": "AddMoment", "remote_force": "AddRemoteForce",
    "remote_displacement": "AddRemoteDisplacement", "frictionless_support": "AddFrictionlessSupport",
    "cylindrical_support": "AddCylindricalSupport", "compression_only_support": "AddCompressionOnlySupport",
    "elastic_support": "AddElasticSupport", "simply_supported": "AddSimplySupported",
    "fixed_rotation": "AddFixedRotation", "earth_gravity": "AddEarthGravity",
    "standard_earth_gravity": "AddEarthGravity", "acceleration": "AddAcceleration",
    "rotational_velocity": "AddRotationalVelocity", "bearing_load": "AddBearingLoad",
    "bolt_pretension": "AddBoltPretension", "line_pressure": "AddLinePressure",
    "hydrostatic_pressure": "AddHydrostaticPressure", "thermal_condition": "AddThermalCondition",
    "temperature": "AddTemperature", "convection": "AddConvection", "radiation": "AddRadiation",
    "heat_flow": "AddHeatFlow", "heat_flux": "AddHeatFlux",
    "internal_heat_generation": "AddInternalHeatGeneration", "perfectly_insulated": "AddPerfectlyInsulated",
    "nodal_force": "AddNodalForce", "joint_load": "AddJointLoad",
}

_M_RESULTS = {
    "total_deformation": "AddTotalDeformation", "directional_deformation": "AddDirectionalDeformation",
    "equivalent_stress": "AddEquivalentStress", "von_mises": "AddEquivalentStress",
    "maximum_principal_stress": "AddMaximumPrincipalStress", "minimum_principal_stress": "AddMinimumPrincipalStress",
    "middle_principal_stress": "AddMiddlePrincipalStress", "normal_stress": "AddNormalStress",
    "shear_stress": "AddShearStress", "intensity_stress": "AddStressIntensity",
    "equivalent_elastic_strain": "AddEquivalentElasticStrain", "equivalent_plastic_strain": "AddEquivalentPlasticStrain",
    "normal_elastic_strain": "AddNormalElasticStrain", "maximum_principal_elastic_strain": "AddMaximumPrincipalElasticStrain",
    "strain_energy": "AddStrainEnergy", "temperature": "AddTemperature", "total_heat_flux": "AddTotalHeatFlux",
    "directional_heat_flux": "AddDirectionalHeatFlux", "force_reaction": "AddForceReaction",
    "moment_reaction": "AddMomentReaction", "deformation_probe": "AddDeformationProbe",
    "stress_probe": "AddStressProbe", "stress_tool": "AddStressTool", "safety_factor": "AddStressTool",
    "fatigue_tool": "AddFatigueTool", "user_defined": "AddUserDefinedResult",
    "contact_tool": "AddContactTool", "velocity": "AddTotalVelocity", "acceleration": "AddTotalAcceleration",
}


def _m_kind_to_method(kind, table):
    k = str(kind).strip()
    if k.startswith("Add"):
        return k
    low = k.lower().replace(" ", "_").replace("-", "_")
    if low in table:
        return table[low]
    return "Add" + "".join([p[:1].upper() + p[1:] for p in low.split("_") if p])


def m_add_load(kind, location=None, props=None, analysis=0, name=None):
    method = _m_kind_to_method(kind, _M_LOADS)
    return m_add(m_analysis(analysis), method, location, props, name)


def m_add_result(kind, location=None, props=None, analysis=0, name=None, boundary_condition=None):
    method = _m_kind_to_method(kind, _M_RESULTS)
    props = dict(props or {})
    if boundary_condition is not None:
        props.setdefault("LocationMethod", "BoundaryCondition")
        props["BoundaryConditionSelection"] = {"object": boundary_condition}
    return m_add(m_analysis(analysis).Solution, method, location, props, name)


def m_material_names():
    mats = _m_safe(lambda: list(m_model().Materials.Children), []) or []
    return [str(m.Name) for m in mats]


def m_assign_material(material, bodies=None):
    names = m_material_names()
    if names and material not in names:
        low = [n.lower() for n in names]
        if material.lower() in low:
            material = names[low.index(material.lower())]
        else:
            raise Exception("Material '%s' is not in Engineering Data. Available: %s. Add it first with "
                            "wb_add_library_material or wb_create_material." % (material, ", ".join(names)))
    done = []
    for b in m_find_bodies(bodies if bodies is not None else "all"):
        b.Material = material
        done.append(str(b.Name))
    return {"material": material, "bodies": done}


def m_mesh_stats():
    mesh = m_model().Mesh
    n = _m_safe(lambda: int(mesh.Nodes), None)
    e = _m_safe(lambda: int(mesh.Elements), None)
    out = {"nodes": n, "elements": e, "state": str(_m_safe(lambda: mesh.ObjectState, ""))}
    lim = int(M_NODE_LIMIT or 0)
    if lim and ((n or 0) > lim or (e or 0) > lim):
        out["student_limit_warning"] = ("Mesh has %s nodes / %s elements; Ansys Student structural/thermal solves "
                                        "are limited to %d nodes/elements. Coarsen the mesh (bigger element_size, "
                                        "linear elements) before solving." % (n, e, lim))
    return out


def m_mesh(element_size=None, element_order=None, props=None, sizings=None, methods=None, generate=True,
           clear_existing_controls=False):
    mesh = m_model().Mesh
    errors = []
    if clear_existing_controls:
        for c in list(mesh.Children):
            _m_safe(lambda: c.Delete())
    if element_size is not None:
        try:
            m_set_prop(mesh, "ElementSize", element_size)
        except Exception as e:
            errors.append("ElementSize: %s" % e)
    if element_order is not None:
        try:
            m_set_prop(mesh, "ElementOrder", element_order)
        except Exception as e:
            errors.append("ElementOrder: %s" % e)
    errors += m_set_props(mesh, props or {})
    created = []
    for s in sizings or []:
        s = dict(s)
        loc = s.pop("location", None)
        r = m_add(mesh, "AddSizing", loc, s)
        created.append(r)
    for mth in methods or []:
        mth = dict(mth)
        loc = mth.pop("location", None)
        r = m_add(mesh, "AddAutomaticMethod", loc, mth)
        created.append(r)
    t0 = time.time()
    if generate:
        mesh.GenerateMesh()
    out = m_mesh_stats()
    out["controls_created"] = created
    out["elapsed_s"] = round(time.time() - t0, 2)
    if errors:
        out["property_errors"] = errors
    return out


def m_messages(limit=20):
    msgs = _m_safe(lambda: list(ExtAPI.Application.Messages), []) or []
    out = []
    for m in msgs[-int(limit):]:
        out.append({"severity": str(_m_safe(lambda: m.Severity, "")),
                    "text": str(_m_safe(lambda: m.DisplayString, m))})
    return out


def _m_tail(path, n=60):
    if not path or not m_exists(path):
        return None
    f = codecs.open(path, "r", "utf-8", "replace")
    try:
        lines = f.read().splitlines()
    finally:
        f.close()
    return "\n".join(lines[-n:])


def m_solver_output(analysis=0, lines=60):
    a = m_analysis(analysis)
    wd = _m_safe(lambda: str(a.WorkingDir), None)
    out = {"working_dir": wd}
    if wd:
        for fname in ("solve.out", "file.err"):
            t = _m_tail(os.path.join(wd, fname), lines)
            if t:
                out[fname] = t
    return out


def m_solve(analysis=0, lines=60):
    a = m_analysis(analysis)
    pre = m_mesh_stats()
    t0 = time.time()
    err = None
    try:
        a.Solution.Solve(True)
    except Exception as e:
        err = "%s: %s" % (type(e).__name__, e)
    out = {
        "analysis": m_info(a),
        "solution_status": str(_m_safe(lambda: a.Solution.Status, "")),
        "solution_state": str(_m_safe(lambda: a.Solution.ObjectState, "")),
        "elapsed_s": round(time.time() - t0, 2),
        "mesh": pre,
        "messages": m_messages(15),
        "solver_output": m_solver_output(analysis, lines),
    }
    if err:
        out["error"] = err
    return out


_M_RESULT_ATTRS = ("Minimum", "Maximum", "Average", "Total", "XAxis", "YAxis", "ZAxis", "ReportedFrequency",
                   "MinimumOccursOn", "MaximumOccursOn", "Mode", "SetNumber", "DisplayTime")


def _m_result_info(obj):
    d = m_info(obj)
    vals = {}
    for a in _M_RESULT_ATTRS:
        v = _m_safe(lambda: getattr(obj, a), None)
        if v is not None and not callable(v):
            vals[a] = m_q2d(v)
    if vals:
        d["values"] = vals
    return d


def _m_walk(obj):
    out = []
    for c in _m_safe(lambda: list(obj.Children), []) or []:
        out.append(c)
        out += _m_walk(c)
    return out


def m_results(analysis=0, evaluate=True):
    a = m_analysis(analysis)
    sol = a.Solution
    if evaluate:
        _m_safe(lambda: sol.EvaluateAllResults())
    res = []
    for o in _m_walk(sol):
        cat = str(_m_safe(lambda: o.DataModelObjectCategory, ""))
        if "SolutionInformation" in cat:
            continue
        info = _m_result_info(o)
        if "values" in info or "Result" in cat or "Probe" in cat:
            res.append(info)
    out = {"analysis": m_info(a), "analysis_type": str(_m_safe(lambda: a.AnalysisType, "")),
           "solution_status": str(_m_safe(lambda: sol.Status, "")), "results": res}
    freqs = None
    try:
        reader = a.GetResultsData()
        try:
            freqs = [float(x) for x in reader.ListTimeFreq]
        finally:
            _m_safe(lambda: reader.Dispose())
    except Exception:
        freqs = None
    if freqs:
        out["time_or_frequency_steps"] = freqs
    return out


def m_export_text(ref, path):
    o = m_obj(ref)
    o.ExportToTextFile(path)
    return {"object": m_info(o), "path": path, "exists": m_exists(path)}


def m_export_image(ref, path, width=1280, height=800, view="iso", fit=True):
    o = m_obj(ref) if ref is not None else None
    if o is not None:
        _m_safe(lambda: o.Activate())
    view_map = {"iso": "Iso", "front": "Front", "back": "Back", "top": "Top", "bottom": "Bottom",
                "left": "Left", "right": "Right"}
    if view:
        vt = view_map.get(str(view).lower(), str(view))
        _m_safe(lambda: Graphics.Camera.SetSpecificViewOrientation(getattr(ViewOrientationType, vt)))
    if fit:
        _m_safe(lambda: Graphics.Camera.SetFit())
    settings = Ansys.Mechanical.Graphics.GraphicsImageExportSettings()
    _m_safe(lambda: setattr(settings, "Resolution", GraphicsResolutionType.EnhancedResolution))
    _m_safe(lambda: setattr(settings, "Background", GraphicsBackgroundType.White))
    _m_safe(lambda: setattr(settings, "Width", int(width)))
    _m_safe(lambda: setattr(settings, "Height", int(height)))
    _m_safe(lambda: setattr(settings, "CurrentGraphicsDisplay", False))
    Graphics.ExportImage(path, GraphicsImageExportFormat.PNG, settings)
    return {"object": m_info(o) if o is not None else None, "path": path, "exists": m_exists(path)}


def m_create_parameter(ref, prop):
    o = m_obj(ref)
    pname = m_prop_name(prop)
    p = o.CreateParameter(pname)
    return {"object": m_info(o), "property": pname, "parameter": m_to_jsonable(_m_safe(lambda: p.ID, None) or
                                                                                 _m_safe(lambda: p.Name, None))}


def m_add_apdl(parent="analysis", text="", name=None):
    p = m_obj(parent)
    cs = p.AddCommandSnippet()
    cs.Input = text
    if name:
        cs.Name = name
    return m_info(cs)


def m_set_unit_system(name):
    us = getattr(MechanicalUnitSystem, name)
    ExtAPI.Application.ActiveUnitSystem = us
    return {"active_unit_system": str(ExtAPI.Application.ActiveUnitSystem)}


def m_overview():
    out = {
        "analyses": [dict(m_info(a), analysis_type=str(_m_safe(lambda: a.AnalysisType, "")),
                          index=i) for i, a in enumerate(m_analyses())],
        "bodies": [{"id": b.ObjectId, "name": str(b.Name), "material": m_to_jsonable(_m_safe(lambda: b.Material))}
                   for b in m_bodies(True)],
        "named_selections": [{"id": n.ObjectId, "name": str(n.Name)} for n in _m_named_selections()],
        "materials": m_material_names(),
        "mesh": m_mesh_stats(),
        "active_unit_system": m_to_jsonable(_m_safe(lambda: ExtAPI.Application.ActiveUnitSystem)),
    }
    return out
