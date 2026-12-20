"""End-to-end test against a fake Workbench/Mechanical process."""

import json
import os
import stat
import sys
import tempfile
from pathlib import Path

import anyio
import pytest

HERE = Path(__file__).parent
FAKE = HERE / "fake_ansys"

_TMP = Path(tempfile.mkdtemp(prefix="ansys_mcp_test_"))
_ROOT = _TMP / "ANSYS Student" / "v261"
_BIN = _ROOT / "Framework" / "bin" / "Linux64"
_BIN.mkdir(parents=True)
# FAKE_WB_INTERPRETER lets the fake Workbench run under IronPython 2.7, e.g.
#   FAKE_WB_INTERPRETER="mono /opt/ipy/net45/ipy.exe" IRONPYTHONPATH=/opt/ipy/Lib pytest
_INTERP = os.environ.get("FAKE_WB_INTERPRETER") or '"%s"' % sys.executable
(_BIN / "runwb2").write_text('#!/bin/sh\nexec %s "%s" "$@"\n' % (_INTERP, FAKE / "fake_runwb2.py"))
(_ROOT / "ansys" / "bin").mkdir(parents=True)
(_ROOT / "ansys" / "bin" / "ansys261").write_text('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable,
                                                                                       FAKE / "fake_mapdl.py"))
for p in (_BIN / "runwb2", _ROOT / "ansys" / "bin" / "ansys261"):
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
os.environ["ANSYS_MCP_ANSYS_ROOT"] = str(_ROOT)
os.environ["ANSYS_MCP_WORKDIR"] = str(_TMP / "work")
os.environ["ANSYS_MCP_STARTUP_TIMEOUT"] = "60"
os.environ["ANSYS_MCP_MAX_WAIT"] = "30"

from mcp import Client  # noqa: E402

from ansys_workbench_mcp import server  # noqa: E402

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _is_error(res):
    return bool(getattr(res, "is_error", None) or getattr(res, "isError", None))


def _text(res):
    return "\n".join(getattr(c, "text", "") for c in res.content if getattr(c, "type", "") == "text")


async def call(client, name, args=None, expect_error=False):
    res = await client.call_tool(name, args or {})
    if expect_error:
        assert _is_error(res), "expected an error from %s, got %s" % (name, _text(res)[:500])
        return _text(res)
    assert not _is_error(res), "%s failed:\n%s" % (name, _text(res))
    txt = _text(res)
    try:
        return json.loads(txt)
    except json.JSONDecodeError:
        return txt


async def test_full_workflow():
    async with Client(server.mcp) as c:
        tools = await c.list_tools()
        names = {t.name for t in tools.tools}
        assert {"wb_start_session", "mech_solve", "wb_run_parameter_study", "apdl_run_batch"} <= names
        print("tool count:", len(names))

        inst = await call(c, "ansys_find_installations")
        assert inst["selected"]["version"] == "261" and inst["selected"]["is_student"]

        guide = await call(c, "ansys_get_guide", {"topic": "locations"})
        assert "named selection" in guide

        st = await call(c, "wb_start_session")
        assert st["alive"] and st["backend"] == "bridge", st

        await call(c, "wb_new_project")
        sys_info = await call(c, "wb_create_system", {"template": "Static Structural", "name": "Beam"})
        assert sys_info["name"] == "SYS"
        bad = await call(c, "wb_create_system", {"template": "No Such Template"}, expect_error=True)
        assert "Template" in bad and "traceback" in bad

        step = _TMP / "beam.step"
        step.write_text("ISO-10303-21;")
        geo = await call(c, "wb_import_geometry", {"path": str(step)})
        assert any(p["name"] == "P1" for p in geo["parameters"])

        await call(c, "wb_add_library_material", {"name": "Aluminum Alloy"})
        mat = await call(c, "wb_create_material", {"name": "MySteel", "youngs_modulus": "210 [GPa]",
                                                   "poissons_ratio": 0.29, "density": "7800 [kg m^-3]"})
        assert not mat["errors"] and len(mat["set"]) == 3, mat
        await call(c, "wb_create_material", {"name": "Steel-Ünïcode", "density": "7850 [kg m^-3]"})
        mats = await call(c, "wb_list_materials")
        assert "MySteel" in mats["materials"] and "Steel-Ünïcode" in mats["materials"]
        uni = await call(c, "mech_run_script", {"code": "_mcp_result = _mcp_args['s'] + u'/\\u4e2d'",
                                                "args": {"s": "ü"}})
        assert uni == "ü/中"

        g = await call(c, "mech_get_geometry")
        assert g["bodies"][0]["name"] == "Solid" and len(g["bodies"][0]["faces"]) == 6
        assert g["bounding_box"]["size"][0] == pytest.approx(0.1)

        ns = await call(c, "mech_create_named_selection",
                        {"name": "fixed", "location": {"faces": {"axis": "x", "at": "min"}}})
        assert ns["ids"] == [2]
        ns2 = await call(c, "mech_create_named_selection",
                         {"name": "tip", "location": {"faces": {"axis": "x", "at": "max"}}})
        assert ns2["ids"] == [3]
        big = await call(c, "mech_create_named_selection",
                         {"name": "big", "location": {"faces": {"largest": 2}}})
        assert sorted(big["ids"]) == [6, 7]

        await call(c, "mech_assign_material", {"material": "aluminum alloy"})
        err = await call(c, "mech_assign_material", {"material": "Unobtainium"}, expect_error=True)
        assert "Available" in err

        mesh = await call(c, "mech_mesh", {"element_size": "2 [mm]", "element_order": "Linear",
                                           "sizings": [{"location": "tip", "ElementSize": "1 [mm]"}]})
        assert mesh["nodes"] == 50000 and "student_limit_warning" not in mesh, mesh
        assert not mesh.get("property_errors"), mesh
        fine = await call(c, "mech_mesh", {"element_size": "0.5 [mm]"})
        assert "student_limit_warning" in fine
        await call(c, "mech_mesh", {"element_size": "2 [mm]"})

        fs = await call(c, "mech_add_load", {"kind": "fixed_support", "location": "fixed"})
        f = await call(c, "mech_add_load", {"kind": "force", "location": "tip", "values": {"y": "-1000 [N]"}})
        assert not f.get("property_errors"), f
        forced = await call(c, "mech_get_object", {"object": f["id"]})
        assert forced["properties"]["DefineBy"] == "Components"
        assert forced["properties"]["YComponent"]["field_values"] == ["-1000 [N]"]
        p = await call(c, "mech_add_load", {"kind": "pressure", "location": {"faces": {"axis": "z", "at": "max"}},
                                            "values": {"magnitude": {"values": ["0 [MPa]", "1 [MPa]"],
                                                                     "times": ["0 [s]", "1 [s]"]}}})
        assert not p.get("property_errors"), p
        bad_load = await call(c, "mech_add_load", {"kind": "force", "location": "tip", "values": {"Nope": 1}})
        assert bad_load["property_errors"]

        await call(c, "mech_add_result", {"kind": "total_deformation"})
        await call(c, "mech_add_result", {"kind": "equivalent_stress", "name": "VM"})
        dd = await call(c, "mech_add_result", {"kind": "directional_deformation",
                                               "properties": {"NormalOrientation": "YAxis"}})
        assert not dd.get("property_errors"), dd
        rf = await call(c, "mech_add_result", {"kind": "force_reaction", "boundary_condition": fs["id"]})
        assert not rf.get("property_errors"), rf

        await call(c, "mech_set_properties", {"object": "analysis_settings",
                                              "properties": {"number_of_steps": 2, "large_deflection": True}})
        aset = await call(c, "mech_get_object", {"object": "analysis_settings:0"})
        assert aset["properties"]["NumberOfSteps"] == 2 and aset["properties"]["LargeDeflection"] is True

        sol = await call(c, "mech_solve")
        assert sol["solution_status"] == "Done"
        assert "NORMAL COMPLETION" in sol["solver_output"]["solve.out"]
        res = await call(c, "mech_get_results")
        vm = [r for r in res["results"] if r["name"] == "VM"][0]
        assert vm["values"]["Maximum"]["value"] == 1.25 and vm["values"]["Maximum"]["unit"] == "MPa"
        assert res["time_or_frequency_steps"] == [1.0]

        img = await c.call_tool("mech_export_result_image", {"object": "VM"})
        assert not _is_error(img), _text(img)
        assert any(getattr(x, "type", "") == "image" for x in img.content)

        data = await call(c, "mech_export_result_data", {"object": "VM", "preview_lines": 5})
        assert data["line_count"] == 51 and data["preview"].startswith("Node Number")

        tree = await call(c, "mech_get_tree", {"max_depth": 3})
        assert tree["name"] == "Model"
        ov = await call(c, "mech_overview")
        assert ov["bodies"][0]["material"] == "Aluminum Alloy"

        par = await call(c, "mech_create_parameter", {"object": "VM", "property": "Maximum"})
        assert any(x["usage"] == "Output" for x in par["parameters"])
        await call(c, "mech_add_apdl_commands", {"commands": "/com, hello", "name": "my cmds"})
        await call(c, "mech_set_unit_system", {"unit_system": "StandardNMM"})

        mres = await call(c, "mech_run_script", {"code": "print('hi from mech')\n"
                                                         "_mcp_result = {'n': len(m_bodies()), 'x': _mcp_args['x']}",
                                                 "args": {"x": 42}})
        assert mres["n"] == 1 and mres["x"] == 42 and "hi from mech" in mres["_stdout"]
        merr = await call(c, "mech_run_script", {"code": "raise ValueError('boom')"}, expect_error=True)
        assert "Mechanical error" in merr and "boom" in merr

        study = await call(c, "wb_run_parameter_study",
                           {"rows": [{"P1": "100 [mm]"}, {"P1": "120 [mm]"}]})
        assert len(study["results"]) == 2
        assert study["results"][1]["values"]["P2"] == "0.12 [mm]"
        dps = await call(c, "wb_list_design_points")
        assert len(dps["design_points"]) == 3
        csv = await call(c, "wb_export_design_points")
        assert "P1" in csv["preview"]
        await call(c, "wb_delete_design_points", {"design_points": ["1"]})
        await call(c, "wb_set_parameters", {"values": {"DS_length": "90 [mm]"}})

        # long call -> job id -> job_wait
        pending = await call(c, "wb_run_script", {"code": "import time\ntime.sleep(1.5)\n_mcp_result = 'slow'",
                                                  "wait_seconds": 0})
        assert pending["status"] == "running"
        done = await call(c, "job_wait", {"job_id": pending["job_id"], "wait_seconds": 30})
        assert done == "slow"

        wres = await call(c, "wb_run_script", {"code": "_mcp_result = [s.Name for s in GetAllSystems()]"})
        assert wres == ["SYS"]

        modal = await call(c, "wb_create_system", {"template": "Modal", "share_from": "SYS"})
        assert modal["name"] == "SYS 1"
        summ = await call(c, "wb_project_summary")
        assert len(summ["systems"]) == 2 and summ["systems"][0]["components"][0]["state"]

        fl = await call(c, "wb_create_system", {"template": "Fluid Flow"})
        fres = await call(c, "fluent_send_commands", {"system": fl["name"], "commands": ["/solve/iterate 10"]})
        assert "/solve/iterate 10" in fres["transcript"]

        await call(c, "geom_run_script", {"system": "SYS", "script": "ClearAll()"})

        proj = _TMP / "proj" / "beam.wbpj"
        saved = await call(c, "wb_save_project", {"path": str(proj)})
        assert saved["project_file"] == str(proj) and proj.exists()
        arch = await call(c, "wb_archive_project", {"path": str(_TMP / "proj" / "beam.wbpz")})
        assert arch["exists"]

        apdl = await call(c, "apdl_run_batch", {"input_text": "/prep7\nbogus\nfinish\n"})
        assert apdl["errors"] and apdl["warning_count"] == 1

        status = await call(c, "wb_session_status")
        assert status["running"]
        stop = await call(c, "wb_stop_session")
        assert stop["stopped"]
        assert not server.manager.status()["running"]


async def test_attach_to_running_bridge():
    async with Client(server.mcp) as c:
        st = await call(c, "wb_start_session", {"attach_existing": False})
        assert st["alive"]
        first_dir = st["session_dir"]
        # Simulate an MCP server restart: forget the backend, then start again -> re-attach.
        server.manager.backend = None
        st2 = await call(c, "wb_start_session")
        assert st2["session_dir"] == first_dir and st2["attached_to_existing"], st2
        r = await call(c, "wb_run_script", {"code": "_mcp_result = 1 + 1"})
        assert r == 2
        await call(c, "wb_stop_session", {"force": True})
        await anyio.sleep(0.5)
