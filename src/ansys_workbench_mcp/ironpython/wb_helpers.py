# -*- coding: utf-8 -*-
import os
import json
import time


def mcp_safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def mcp_str(x):
    if x is None:
        return None
    try:
        return str(x)
    except Exception:
        return repr(x)


def mcp_call_variants(variants):
    """Try several call forms (a list of zero-arg callables); return the first success.
    Raises the first error if all fail."""
    first = None
    for v in variants:
        try:
            return v()
        except Exception as e:
            if first is None:
                first = e
    if first is not None:
        raise first
    return None


def mcp_all_systems():
    return list(GetAllSystems())


def mcp_system_names():
    out = []
    for s in mcp_all_systems():
        out.append("%s (%s)" % (s.Name, mcp_safe(lambda: s.DisplayText, "")))
    return out


def mcp_get_system(name=None):
    """Find a system by internal name ("SYS", "SYS 1") or by its display text ("Static Structural")."""
    systems = mcp_all_systems()
    if not systems:
        raise Exception("The project has no systems. Create one with wb_create_system first.")
    if name is None or str(name).strip() == "":
        if len(systems) == 1:
            return systems[0]
        raise Exception("Several systems exist, specify one of: " + ", ".join(mcp_system_names()))
    for s in systems:
        if s.Name == name:
            return s
    low = str(name).strip().lower()
    matches = [s for s in systems if (mcp_safe(lambda: s.DisplayText, "") or "").lower() == low]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise Exception("Display name '%s' is ambiguous, use the internal name: %s" % (name, ", ".join([m.Name for m in matches])))
    raise Exception("No system named '%s'. Existing systems: %s" % (name, ", ".join(mcp_system_names())))


def mcp_component_state(comp):
    st = None
    for fn in (lambda: GetComponentState(comp), lambda: GetComponentState(Component=comp)):
        try:
            st = fn()
            break
        except Exception:
            st = None
    if st is not None:
        state = mcp_safe(lambda: st.State, None)
        if state is None:
            state = st
        return {"state": mcp_str(state), "message": mcp_str(mcp_safe(lambda: st.Message, None))}
    for attr in ("State", "IsUpToDate"):
        v = mcp_safe(lambda: getattr(comp, attr), None)
        if v is not None:
            return {"state": mcp_str(v)}
    return {"state": "unknown"}


def mcp_system_info(s, with_state=True):
    comps = []
    for c in mcp_safe(lambda: list(s.Components), []) or []:
        info = {
            "name": mcp_str(mcp_safe(lambda: c.Name)),
            "display_text": mcp_str(mcp_safe(lambda: c.DisplayText)),
        }
        if with_state:
            info.update(mcp_component_state(c))
        comps.append(info)
    return {
        "name": mcp_str(s.Name),
        "display_text": mcp_str(mcp_safe(lambda: s.DisplayText)),
        "type": mcp_str(mcp_safe(lambda: s.Type)),
        "components": comps,
    }


def mcp_list_systems(with_state=True):
    return [mcp_system_info(s, with_state) for s in mcp_all_systems()]


def mcp_messages(limit=30):
    out = []
    msgs = mcp_safe(lambda: list(GetMessages()), []) or []
    for m in msgs[-int(limit):]:
        out.append({
            "summary": mcp_str(mcp_safe(lambda: m.Summary)),
            "severity": mcp_str(mcp_safe(lambda: m.Severity)),
            "details": mcp_str(mcp_safe(lambda: m.Details)),
        })
    return out


def mcp_project_file():
    return mcp_str(mcp_safe(lambda: GetProjectFile(), None))


def mcp_project_info(include_parameters=True, include_messages=True):
    info = {
        "project_file": mcp_project_file(),
        "project_directory": mcp_str(mcp_safe(lambda: GetProjectDirectory(), None)),
        "user_files_directory": mcp_str(mcp_safe(lambda: GetUserFilesDirectory(), None)),
        "systems": mcp_list_systems(True),
    }
    if include_parameters:
        info["parameters"] = mcp_safe(lambda: mcp_list_parameters(), [])
        info["design_point_count"] = mcp_safe(lambda: len(list(Parameters.GetAllDesignPoints())), None)
    if include_messages:
        info["messages"] = mcp_messages(15)
    return info


def mcp_new_project():
    Reset()
    return mcp_project_info(False, False)


def mcp_open_project(path, extract_to=None):
    path = os.path.abspath(path)
    if not mcp_exists(path):
        raise Exception("File not found: " + path)
    if path.lower().endswith(".wbpz"):
        if not extract_to:
            extract_to = os.path.splitext(path)[0] + ".wbpj"
        mcp_call_variants([
            lambda: Unarchive(ArchivePath=path, ProjectPath=extract_to, Overwrite=True),
            lambda: Unarchive(ArchivePath=path, ProjectPath=extract_to),
        ])
    else:
        Open(FilePath=path)
    return mcp_project_info(True, True)


def mcp_save_project(path=None, overwrite=True):
    if path:
        path = os.path.abspath(path)
        d = os.path.dirname(path)
        mcp_makedirs(d)
        Save(FilePath=path, Overwrite=bool(overwrite))
    else:
        if not mcp_project_file():
            raise Exception("Project has never been saved; give a path ending in .wbpj")
        mcp_call_variants([lambda: Save(Overwrite=True), lambda: Save()])
    return {"project_file": mcp_project_file()}


def mcp_archive_project(path, include_results=True, include_imported=True):
    path = os.path.abspath(path)
    mcp_call_variants([
        lambda: Archive(FilePath=path, ExcludeResults=(not include_results), IncludeExternalImportedFiles=include_imported),
        lambda: Archive(FilePath=path, IncludeExternalImportedFiles=include_imported),
        lambda: Archive(FilePath=path),
    ])
    return {"archive": path, "exists": mcp_exists(path)}


def mcp_get_template(template, solver=None):
    # 2026 R1: full Fluent system is "Fluid Flow" without Solver; "FLUENT" is only Setup/Solution
    cands = []
    if (template or "").strip().lower() in ("fluid flow", "fluid flow (fluent)") and (solver or "FLUENT").upper() == "FLUENT":
        cands = [("Fluid Flow", None)]
    cands.append((template, solver))
    last = None
    for t, sv in cands:
        try:
            if sv:
                return GetTemplate(TemplateName=t, Solver=sv)
            return GetTemplate(TemplateName=t)
        except Exception as e:
            last = e
    raise last


def mcp_create_system(template, solver=None, display_name=None, share_from=None,
                      share_components=None, position=None, relative_to=None):
    tpl = mcp_get_template(template, solver)
    kwargs = {}
    if share_from:
        src = mcp_get_system(share_from)
        names = share_components or ["Engineering Data", "Geometry", "Model"]
        comps = []
        for n in names:
            c = mcp_safe(lambda: src.GetComponent(Name=n), None)
            if c is not None:
                comps.append(c)
        if comps:
            kwargs["ComponentsToShare"] = comps
        kwargs["Position"] = position or "Right"
        kwargs["RelativeTo"] = src
    elif relative_to:
        kwargs["Position"] = position or "Below"
        kwargs["RelativeTo"] = mcp_get_system(relative_to)
    elif position:
        kwargs["Position"] = position
    s = tpl.CreateSystem(**kwargs)
    if display_name:
        mcp_safe(lambda: setattr(s, "DisplayText", display_name))
    return mcp_system_info(s)


def mcp_delete_system(name):
    s = mcp_get_system(name)
    n = s.Name
    s.Delete()
    return {"deleted": n}


def mcp_rename_system(name, display_name):
    s = mcp_get_system(name)
    s.DisplayText = display_name
    return mcp_system_info(s, False)


def mcp_update(system=None, component=None, refresh_only=False):
    t0 = time.time()
    if system is None and component is None:
        if refresh_only:
            Refresh()
        else:
            Update()
        target = "project"
    else:
        s = mcp_get_system(system)
        if component:
            c = s.GetComponent(Name=component)
            if refresh_only:
                c.Refresh()
            else:
                mcp_call_variants([lambda: c.Update(AllDependencies=True), lambda: c.Update()])
            target = "%s/%s" % (s.Name, component)
        else:
            if refresh_only:
                mcp_call_variants([lambda: s.Refresh(), lambda: Refresh()])
            else:
                mcp_call_variants([lambda: s.Update(AllDependencies=True), lambda: s.Update()])
            target = s.Name
    return {"target": target, "elapsed_s": round(time.time() - t0, 2), "systems": mcp_list_systems(True),
            "messages": mcp_messages(10)}


def mcp_refresh_model(s):
    """After upstream edits (geometry, materials) tell the Model cell to refresh."""
    for n in ("Model", "Mesh", "Setup"):
        c = mcp_safe(lambda: s.GetComponent(Name=n), None)
        if c is not None:
            mcp_safe(lambda: c.Refresh())
            return n
    return None


def mcp_import_geometry(system, path, properties=None, refresh=True):
    path = os.path.abspath(path)
    if not mcp_exists(path):
        raise Exception("Geometry file not found: " + path)
    s = mcp_get_system(system)
    geo = s.GetContainer(ComponentName="Geometry")
    if properties:
        mcp_set_geometry_properties(system, properties)
    geo.SetFile(FilePath=path)
    gc = mcp_safe(lambda: s.GetComponent(Name="Geometry"), None)
    errors = []
    if gc is not None and refresh:
        try:
            mcp_call_variants([lambda: gc.Update(AllDependencies=True), lambda: gc.Update()])
        except Exception as e:
            errors.append("geometry update: %s" % e)
    if refresh:
        mcp_refresh_model(s)
    return {"system": s.Name, "file": path, "errors": errors, "state": mcp_system_info(s),
            "parameters": mcp_safe(lambda: mcp_list_parameters(), [])}


def mcp_entity_props(entity, limit=120):
    out = {}
    for n in dir(entity):
        if not n[:1].isupper() or len(out) >= limit:
            continue
        try:
            v = getattr(entity, n)
        except Exception:
            continue
        if callable(v):
            continue
        out[n] = mcp_str(v)
    return out


def mcp_geometry_properties(system):
    s = mcp_get_system(system)
    geo = s.GetContainer(ComponentName="Geometry")
    gp = geo.GetGeometryProperties()
    return mcp_entity_props(gp)


def mcp_set_geometry_properties(system, properties):
    s = mcp_get_system(system)
    geo = s.GetContainer(ComponentName="Geometry")
    gp = geo.GetGeometryProperties()
    errors = {}
    for k in properties:
        try:
            setattr(gp, k, properties[k])
        except Exception as e:
            errors[k] = str(e)
    return {"errors": errors, "properties": mcp_entity_props(gp)}


def mcp_geometry_script(system, script_path, editor="spaceclaim", close_editor=True):
    """Run a SpaceClaim/Discovery Python script or a DesignModeler JScript on the Geometry cell."""
    s = mcp_get_system(system)
    geo = s.GetContainer(ComponentName="Geometry")
    editor = (editor or "spaceclaim").lower()
    if editor in ("spaceclaim", "sc"):
        mcp_call_variants([lambda: geo.Edit(IsSpaceClaimGeometry=True), lambda: geo.Edit()])
        mcp_call_variants([
            lambda: geo.RunScript(ScriptFile=script_path, GeometryContainer="Geometry", useAsMacro="false"),
            lambda: geo.RunScript(ScriptFile=script_path),
        ])
    elif editor == "discovery":
        mcp_call_variants([lambda: geo.Edit(IsDiscoveryGeometry=True), lambda: geo.Edit(IsSpaceClaimGeometry=True)])
        mcp_call_variants([
            lambda: geo.RunScript(ScriptFile=script_path, GeometryContainer="Geometry", useAsMacro="false"),
            lambda: geo.RunScript(ScriptFile=script_path),
        ])
    elif editor in ("designmodeler", "dm"):
        script = mcp_read_text(script_path)
        mcp_call_variants([lambda: geo.Edit(IsSpaceClaimGeometry=False), lambda: geo.Edit()])
        geo.SendCommand(Command=script)
    else:
        raise Exception("editor must be spaceclaim, discovery or designmodeler")
    if close_editor:
        mcp_safe(lambda: geo.Exit())
    gc = mcp_safe(lambda: s.GetComponent(Name="Geometry"), None)
    if gc is not None:
        mcp_safe(lambda: gc.Update(AllDependencies=True))
    mcp_refresh_model(s)
    return {"system": s.Name, "state": mcp_system_info(s), "parameters": mcp_safe(lambda: mcp_list_parameters(), [])}


def mcp_engdata(system):
    s = mcp_get_system(system)
    return s, s.GetContainer(ComponentName="Engineering Data")


def mcp_material_names(ed):
    names = []
    mats = mcp_safe(lambda: list(ed.GetMaterials()), None)
    if mats is None:
        return None
    for m in mats:
        n = mcp_safe(lambda: m.DisplayName, None) or mcp_safe(lambda: m.Name, None)
        names.append(mcp_str(n))
    return names


def mcp_list_materials(system=None):
    s, ed = mcp_engdata(system)
    return {"system": s.Name, "materials": mcp_material_names(ed)}


def mcp_import_material(system, name, source="General_Materials.xml"):
    s, ed = mcp_engdata(system)
    mcp_call_variants([
        lambda: ed.ImportMaterial(Name=name, Source=source),
        lambda: ed.ImportMaterial(Name=name, Source=source.replace(" ", "_") + ("" if source.endswith(".xml") else ".xml")),
    ])
    refreshed = mcp_refresh_model(s)
    return {"system": s.Name, "imported": name, "source": source, "materials": mcp_material_names(ed), "refreshed": refreshed}


def _mcp_create_property(mat, spec):
    pname = spec["name"]
    behavior = spec.get("behavior")
    definition = spec.get("definition")
    q = {"Definition": definition or "", "Behavior": behavior or ""}
    variants = []
    if behavior and definition:
        variants.append(lambda: mat.CreateProperty(Name=pname, Behavior=behavior, Definition=definition, Qualifiers=q))
    if definition:
        variants.append(lambda: mat.CreateProperty(Name=pname, Definition=definition, Qualifiers=q))
    if behavior:
        variants.append(lambda: mat.CreateProperty(Name=pname, Behavior=behavior, Qualifiers=q))
    variants.append(lambda: mat.CreateProperty(Name=pname, Qualifiers=q))
    variants.append(lambda: mat.CreateProperty(Name=pname))
    existing = mcp_safe(lambda: mat.GetProperty(Name=pname), None)
    if existing is not None:
        return existing
    return mcp_call_variants(variants)


def mcp_create_material(system, name, properties, overwrite=True):
    """properties: list of {"name": "Elasticity", "behavior": "Isotropic", "definition": "",
    "values": {"Young's Modulus": "2e11 [Pa]", "Poisson's Ratio": "0.3"}}"""
    s, ed = mcp_engdata(system)
    mat = mcp_safe(lambda: ed.GetMaterial(Name=name), None)
    if mat is None:
        mat = ed.CreateMaterial(Name=name)
    done = []
    errors = []
    for spec in properties:
        try:
            prop = _mcp_create_property(mat, spec)
        except Exception as e:
            errors.append("%s: %s" % (spec.get("name"), e))
            continue
        values = spec.get("values") or {}
        for var in values:
            val = mcp_str(values[var])
            try:
                mcp_call_variants([
                    lambda: prop.SetData(Variables=[var], Values=[[val]]),
                    lambda: prop.SetData(Index=-1, Variables=[var], Values=[[val]]),
                ])
                done.append("%s/%s = %s" % (spec["name"], var, val))
            except Exception as e:
                errors.append("%s/%s: %s" % (spec["name"], var, e))
    refreshed = mcp_refresh_model(s)
    return {"system": s.Name, "material": name, "set": done, "errors": errors, "refreshed": refreshed}


def mcp_param_info(p):
    return {
        "name": mcp_str(mcp_safe(lambda: p.Name)),
        "display_text": mcp_str(mcp_safe(lambda: p.DisplayText)),
        "usage": mcp_str(mcp_safe(lambda: p.Usage)),
        "expression": mcp_str(mcp_safe(lambda: p.Expression)),
        "value": mcp_str(mcp_safe(lambda: p.Value)),
        "description": mcp_str(mcp_safe(lambda: p.Description)),
    }


def mcp_list_parameters():
    return [mcp_param_info(p) for p in Parameters.GetAllParameters()]


def mcp_get_parameter(name):
    p = mcp_safe(lambda: Parameters.GetParameter(Name=name), None)
    if p is not None:
        return p
    low = str(name).lower()
    for q in Parameters.GetAllParameters():
        if (mcp_safe(lambda: q.DisplayText, "") or "").lower() == low:
            return q
    raise Exception("No parameter '%s'. Parameters: %s" % (
        name, ", ".join(["%s (%s)" % (q.Name, mcp_safe(lambda: q.DisplayText, "")) for q in Parameters.GetAllParameters()])))


def mcp_get_design_point(name):
    dp = mcp_safe(lambda: Parameters.GetDesignPoint(Name=str(name)), None)
    if dp is None:
        raise Exception("No design point '%s'" % name)
    return dp


def mcp_dp_info(dp, params):
    row = {
        "name": mcp_str(mcp_safe(lambda: dp.Name)),
        "display_text": mcp_str(mcp_safe(lambda: dp.DisplayText)),
        "retained": mcp_safe(lambda: bool(dp.Retained)),
        "exported": mcp_safe(lambda: bool(dp.Exported)),
        "is_up_to_date": mcp_safe(lambda: bool(dp.IsUpToDate)),
        "note": mcp_str(mcp_safe(lambda: dp.Note)),
    }
    vals = {}
    for p in params:
        vals[mcp_str(p.Name)] = mcp_str(mcp_safe(lambda: dp.GetParameterValue(Parameter=p), None))
    row["values"] = vals
    return row


def mcp_list_design_points():
    params = list(Parameters.GetAllParameters())
    return {
        "parameters": [mcp_param_info(p) for p in params],
        "design_points": [mcp_dp_info(dp, params) for dp in Parameters.GetAllDesignPoints()],
    }


def mcp_set_parameters(values, design_point="0"):
    dp = mcp_get_design_point(design_point)
    done = {}
    for name in values:
        p = mcp_get_parameter(name)
        expr = mcp_str(values[name])
        dp.SetParameterExpression(Parameter=p, Expression=expr)
        done[mcp_str(p.Name)] = expr
    return {"design_point": mcp_str(dp.Name), "set": done}


def mcp_create_design_points(rows, retained=False, exported=False):
    created = []
    for row in rows:
        dp = mcp_call_variants([
            lambda: Parameters.CreateDesignPoint(Retained=bool(retained), Exported=bool(exported)),
            lambda: Parameters.CreateDesignPoint(),
        ])
        for name in row:
            p = mcp_get_parameter(name)
            dp.SetParameterExpression(Parameter=p, Expression=mcp_str(row[name]))
        created.append(mcp_str(dp.Name))
    return {"created": created}


def mcp_delete_design_points(names):
    deleted = []
    errors = {}
    for n in names:
        try:
            mcp_get_design_point(n).Delete()
            deleted.append(n)
        except Exception as e:
            errors[n] = str(e)
    return {"deleted": deleted, "errors": errors}


def mcp_update_design_points(names=None, error_behavior=None):
    if names:
        dps = [mcp_get_design_point(n) for n in names]
    else:
        dps = list(Parameters.GetAllDesignPoints())
    t0 = time.time()
    variants = []
    if error_behavior:
        variants.append(lambda: UpdateAllDesignPoints(DesignPoints=dps, ErrorBehavior=error_behavior))
    variants.append(lambda: UpdateAllDesignPoints(DesignPoints=dps))
    variants.append(lambda: UpdateAllDesignPoints())
    mcp_call_variants(variants)
    res = mcp_list_design_points()
    res["elapsed_s"] = round(time.time() - t0, 2)
    res["messages"] = mcp_messages(10)
    return res


def mcp_export_design_points(path):
    path = os.path.abspath(path)
    mcp_call_variants([
        lambda: Parameters.ExportAllDesignPointsData(FilePath=path),
        lambda: Parameters.ExportAllDesignPointsData(FileName=path),
    ])
    return {"csv": path, "exists": mcp_exists(path), "preview": mcp_read_text(path, 40)}


def mcp_parameter_study(rows, keep_design_points=True, error_behavior=None):
    created = mcp_create_design_points(rows, retained=False)["created"]
    try:
        res = mcp_update_design_points(created, error_behavior)
    finally:
        if not keep_design_points:
            mcp_delete_design_points(created)
    rows_out = [dp for dp in res["design_points"] if dp["name"] in created]
    return {"created": created, "results": rows_out, "parameters": res["parameters"],
            "elapsed_s": res.get("elapsed_s"), "messages": res.get("messages")}


def mcp_container(system, component):
    s = mcp_get_system(system)
    return s, s.GetContainer(ComponentName=component)


def mcp_mech_send(system=None, component="Model", script="", out_path="", edit=None):
    """Send a Python script to Mechanical (or Meshing) and return the JSON it wrote to out_path."""
    s, c = mcp_container(system, component)
    if edit is not None:
        mcp_call_variants([lambda: c.Edit(Interactive=bool(edit)), lambda: c.Edit()])
    if out_path:
        mcp_remove(out_path)
    c.SendCommand(Language="Python", Command=script)
    if not out_path or not mcp_exists(out_path):
        raise Exception("Mechanical did not write a result file. The %s cell of %s may not be editable yet "
                        "(attach geometry first) or Mechanical failed to start. Messages: %s"
                        % (component, s.Name, json.dumps(mcp_messages(5), ensure_ascii=False)))
    res = mcp_read_json(out_path)
    mcp_remove(out_path)
    return res


def mcp_mech_edit(system=None, component="Model", interactive=True):
    s, c = mcp_container(system, component)
    mcp_call_variants([lambda: c.Edit(Interactive=bool(interactive)), lambda: c.Edit()])
    return {"system": s.Name, "component": component, "interactive": bool(interactive)}


def mcp_mech_exit(system=None, component="Model"):
    s, c = mcp_container(system, component)
    c.Exit()
    return {"system": s.Name, "component": component, "closed": True}


def mcp_file_size(path):
    import os
    try:
        return os.path.getsize(path) if path else 0
    except Exception:
        return 0


def mcp_fluent_trn_path(s, component):
    """Path of the console transcript Workbench keeps for the open Fluent editor of this cell."""
    import os
    ufd = mcp_safe(lambda: GetUserFilesDirectory(), None)
    cands = []
    if ufd:
        base = os.path.dirname(str(ufd).rstrip("\\/"))
        dp0 = os.path.join(base, "dp0")
        cands.append(os.path.join(dp0, s.Name, "Fluent", component + ".trn"))
        if os.path.isdir(dp0):
            for d in os.listdir(dp0):
                cands.append(os.path.join(dp0, d, "Fluent", component + ".trn"))
    for p in cands:
        if os.path.exists(p):
            return p
    return cands[0] if cands else None


def mcp_fluent_collect(path, pos0, tail_lines=300, min_wait=3.0, max_wait=25.0):
    """Wait until the transcript stops growing, return what Fluent printed since pos0."""
    import os
    if not path:
        return None
    t0 = time.time()
    last = -1
    stable = 0
    while time.time() - t0 < max_wait:
        time.sleep(1.0)
        sz = mcp_file_size(path)
        if sz == last and time.time() - t0 >= min_wait:
            stable += 1
        else:
            stable = 0
        last = sz
        if stable >= 2:
            break
    sz = mcp_file_size(path)
    if sz < pos0:
        pos0 = 0
    if not os.path.exists(path):
        return None
    f = open(path, "rb")
    try:
        f.seek(pos0)
        data = f.read()
    finally:
        f.close()
    text = data.decode("utf-8", "replace")
    lines = text.splitlines()
    if tail_lines and len(lines) > int(tail_lines):
        lines = lines[-int(tail_lines):]
    return "\n".join(lines)

def mcp_fluent_commands(system=None, commands=None, component="Setup", transcript_path=None,
                        launcher=None, open_editor=True):
    """Send Fluent TUI/Scheme commands to a Fluent cell. A transcript captures Fluent's console output."""
    s, c = mcp_container(system, component)
    if launcher:
        ls = c.GetFluentLauncherSettings()
        mcp_call_variants([lambda: ls.SetEntityProperties(Properties=Set(**launcher))])
    if open_editor:
        # update first, otherwise Edit does not start the editor
        mcp_safe(lambda: mcp_update(system=s.Name, component=component))
        mcp_call_variants([lambda: c.Edit(Interactive=False), lambda: c.Edit()])
        # editor starts async; poll until it answers
        _deadline = time.time() + 180
        _ready = False
        while time.time() < _deadline:
            try:
                c.SendCommand(Command="(cx-version)")
                _ready = True
                break
            except Exception as _e:
                if "not running" not in str(_e).lower():
                    _ready = True
                    break
                time.sleep(3)
        if not _ready:
            raise Exception("Fluent editor did not become ready within 180 s (Edit() was called)")
    sent = []
    trn = None
    pos0 = 0
    if transcript_path:
        # read Workbench's own .trn; /file/start-transcript breaks the editor session
        trn = mcp_fluent_trn_path(s, component)
        pos0 = mcp_file_size(trn)
    for cmd in commands or []:
        c.SendCommand(Command=cmd)
        sent.append(cmd)
    out = None
    if transcript_path:
        out = mcp_fluent_collect(trn, pos0, 300)
    return {"system": s.Name, "component": component, "sent": sent, "transcript": out, "transcript_file": trn}
