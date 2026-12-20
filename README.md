# ansys-workbench-mcp

MCP server for Ansys Workbench 2026 R1, Ansys Student included. Covers projects, geometry import, materials, Mechanical (mesh, loads, results, solve), parameters and design points, Fluent TUI and MAPDL batch.

The point is to make Ansys scripting easier and to run long automated studies that brute-force a design toward the best result: let it sweep parameters, solve, compare and repeat while you do something else.

No gRPC or PyAnsys needed. The server starts `RunWB2.exe` with a journal that picks up request files, so it runs on a Student license.

## Tools

| Area | Tools |
|---|---|
| Session | `ansys_find_installations`, `wb_start_session`, `wb_session_status`, `wb_stop_session`, `job_wait`, `job_list`, `ansys_get_guide` |
| Project | `wb_new_project`, `wb_open_project`, `wb_save_project`, `wb_archive_project`, `wb_project_summary`, `wb_get_messages` |
| Systems | `wb_create_system`, `wb_delete_system`, `wb_update` |
| Geometry | `wb_import_geometry`, `wb_geometry_properties`, `geom_run_script` |
| Materials | `wb_list_materials`, `wb_add_library_material`, `wb_create_material` |
| Parameters | `wb_list_parameters`, `wb_set_parameters`, `wb_list_design_points`, `wb_create_design_points`, `wb_update_design_points`, `wb_delete_design_points`, `wb_export_design_points`, `wb_run_parameter_study` |
| Mechanical | `mech_overview`, `mech_get_tree`, `mech_get_object`, `mech_set_properties`, `mech_get_geometry`, `mech_create_named_selection`, `mech_assign_material`, `mech_mesh`, `mech_add_load`, `mech_add_result`, `mech_add_object`, `mech_delete_object`, `mech_solve`, `mech_get_results`, `mech_export_result_image`, `mech_export_result_data`, `mech_create_parameter`, `mech_add_apdl_commands`, `mech_set_unit_system`, `mech_open_editor`, `mech_close_editor` |
| Scripting | `wb_run_script` (Workbench journal), `mech_run_script` (Mechanical API) |
| Fluent / MAPDL | `fluent_send_commands`, `apdl_run_batch` |

Geometry can be picked by named selection, ID or criteria like `{"faces": {"axis": "x", "at": "min"}}`. Quantities are strings with units (`"10 [mm]"`). Calls that take longer than ~45 s return a `job_id` for `job_wait`.

## Setup

Windows, Ansys 2026 R1 (Student or commercial 2024 R2+), Python 3.10+. Open the Workbench GUI once by hand to clear the first-run dialogs.

```powershell
git clone https://github.com/htxy992/ansys-workbench-mcp
cd ansys-workbench-mcp
uv venv
uv pip install -e .
.venv\Scripts\ansys-workbench-mcp.exe --check
```

Without uv: `py -m venv .venv` and `.venv\Scripts\pip install -e .`

`--check` should show your `v261` folder. If not, set `ANSYS_MCP_RUNWB2` to the full path of `RunWB2.exe`.

## Connect

Stdio server. Typical MCP client config:

```json
{
  "mcpServers": {
    "ansys-workbench": {
      "command": "C:\\path\\to\\ansys-workbench-mcp\\.venv\\Scripts\\ansys-workbench-mcp.exe",
      "env": { "ANSYS_MCP_VERSION": "261" }
    }
  }
}
```

## Configuration

All optional, set in the `env` block.

| Variable | Default | |
|---|---|---|
| `ANSYS_MCP_VERSION` | newest | Release, e.g. `261` |
| `ANSYS_MCP_RUNWB2` | auto | Path to `RunWB2.exe` |
| `ANSYS_MCP_ANSYS_ROOT` | auto | Path to a `v261` folder |
| `ANSYS_MCP_WORKDIR` | `%USERPROFILE%\AnsysMCP` | Sessions, logs, exports |
| `ANSYS_MCP_SHOW_GUI` | `0` | Show Workbench when auto-started |
| `ANSYS_MCP_BACKEND` | `bridge` | `bridge` or `pyworkbench` |
| `ANSYS_MCP_MAX_WAIT` | `45` | Seconds before a call returns a `job_id` |
| `ANSYS_MCP_STARTUP_TIMEOUT` | `900` | Seconds allowed for Workbench to start |
| `ANSYS_MCP_ON_EXIT` | `save_close` | `save_close`, `close` or `keep` |
| `ANSYS_MCP_ATTACH` | `1` | Re-attach to a running session |
| `ANSYS_MCP_GUI_PUMP` | `1` | Keep the GUI responsive while idle |
| `ANSYS_MCP_NODE_LIMIT` | `128000` | Student-limit warning threshold |

## Notes

- Student limits: 128k nodes/elements (structural), 1M cells (fluids). Mesh results warn when you're over.
- One Workbench session at a time.
- Start fails: check `%USERPROFILE%\AnsysMCP\sessions\<newest>\workbench_console.log`.
- Mechanical calls fail with "did not write a result file": import geometry first or `wb_update` the Geometry cell.
- Image export in batch mode needs `mech_open_editor(show_gui=true)` first.
- `wb_stop_session(force=true)` kills a hung Workbench.
- Code in `src/ansys_workbench_mcp/ironpython/` runs inside Ansys and must stay Python 2.7 compatible.

## Tests

```powershell
uv pip install -e ".[dev]"
pytest
```

Runs against a fake Workbench, no Ansys needed.

## License

MIT
