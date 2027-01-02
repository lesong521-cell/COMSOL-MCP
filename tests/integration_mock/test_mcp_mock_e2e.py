"""Offline end-to-end integration tests driving FastMCP with MockBackend."""

from __future__ import annotations

import asyncio
import json
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from comsol_mcp import __version__
from comsol_mcp.cli import main as cli_main
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.server import create_server


def _decode_tool_result(result: Any) -> dict[str, Any]:
    if isinstance(result, dict):
        return result
    if isinstance(result, tuple):
        if len(result) > 1 and isinstance(result[1], dict):
            return result[1]
        content = result[0]
    else:
        content = result
    text = getattr(content[0], "text", "")
    parsed: dict[str, Any] = json.loads(text)
    return parsed


def test_mcp_surface_registration() -> None:
    mcp = create_server(ComsolMcpConfig(backend="mock"))
    assert mcp._mcp_server.create_initialization_options().server_version == __version__
    cap_raw = list(asyncio.run(mcp.read_resource("comsol://api/capabilities")))[0].content
    assert json.loads(cap_raw)["server_version"] == __version__
    tools = asyncio.run(mcp.list_tools())
    tools_by_name = {t.name: t for t in tools}
    expected_tools = {
        "comsol_doctor",
        "model_create",
        "model_manage",
        "param_set",
        "geom_add_primitive",
        "geom_operation",
        "geom_build",
        "selection_create",
        "material_define",
        "physics_add",
        "boundary_inspect",
        "boundary_add",
        "multiphysics_add",
        "mesh_build",
        "model_preflight_check",
        "study_solve",
        "job_status",
        "field_evaluate",
        "field_integrate",
        "result_export",
        "electrolyzer_build",
        "electrolyzer_analyze",
        "air_cathode_build",
        "air_cathode_analyze",
        "pv_module_build",
        "pv_module_analyze",
        "electrostatic_force_build",
        "electrostatic_force_analyze",
        "electromagnetics_build",
        "electromagnetics_analyze",
        "lithium_plating_build",
        "lithium_plating_analyze",
        "ultrasonic_ndt_build",
        "ultrasonic_ndt_analyze",
    }
    assert tools_by_name.keys() == expected_tools

    status_hints = tools_by_name["job_status"].annotations
    assert status_hints is not None
    assert status_hints.readOnlyHint is True
    assert status_hints.destructiveHint is False
    assert status_hints.openWorldHint is False
    for name in ("study_solve", "model_manage", "result_export"):
        hints = tools_by_name[name].annotations
        assert hints is None or hints.readOnlyHint is not True

    resources = asyncio.run(mcp.list_resources())
    templates = asyncio.run(mcp.list_resource_templates())
    prompts = asyncio.run(mcp.list_prompts())
    assert {str(r.uri) for r in resources} == {
        "comsol://api/verified-tags/6.4",
        "comsol://api/capabilities",
        "comsol://guides/live-gui-session",
        "comsol://guides/remote-hpc-slurm",
        "comsol://knowledge/physics-guides",
        "comsol://knowledge/troubleshooting",
        "comsol://knowledge/best-practices",
    }
    assert {t.uriTemplate for t in templates} == {
        "comsol://model/{model_id}/tree",
        "comsol://model/{model_id}/script",
    }
    assert {p.name for p in prompts} == {
        "guided_simulation_workflow",
        "troubleshoot_comsol_issue",
        "electrolyzer_simulation_workflow",
        "air_cathode_simulation_workflow",
        "pv_module_load_workflow",
        "electrostatic_force_workflow",
        "electromagnetics_workflow",
        "lithium_plating_workflow",
        "ultrasonic_ndt_workflow",
    }


def test_mock_axisymmetric_and_native_png_rejection(tmp_path: Path) -> None:
    mcp = create_server(ComsolMcpConfig(backend="mock", workspace_dir=tmp_path))

    async def _run() -> None:
        created = _decode_tool_result(
            await mcp.call_tool(
                "model_create", {"name": "AxiTest", "dim": 2, "axisymmetric": True}
            )
        )
        assert created["ok"] is True
        assert created["data"]["axisymmetric"] is True
        mid = created["data"]["model_id"]
        await mcp.call_tool(
            "geom_add_primitive",
            {"model_id": mid, "shape": "Rectangle", "tag": "r1", "properties": {"size": [0.02, 0.05]}},
        )
        await mcp.call_tool("geom_build", {"model_id": mid})
        await mcp.call_tool(
            "material_define",
            {"model_id": mid, "tag": "mat1", "preset": "copper", "entity_dim": 2},
        )
        await mcp.call_tool("physics_add", {"model_id": mid, "tag": "ht", "interface": "HeatTransfer"})
        await mcp.call_tool("mesh_build", {"model_id": mid, "preset": "normal"})
        await mcp.call_tool("study_solve", {"model_id": mid, "study_type": "Stationary"})
        exp = _decode_tool_result(
            await mcp.call_tool(
                "result_export",
                {
                    "model_id": mid,
                    "expr": "T",
                    "output_path": str(tmp_path / "axi_native.png"),
                    "format": "native_png",
                },
            )
        )
        assert exp["ok"] is False
        assert "live COMSOL" in exp["errors"][0]

    asyncio.run(_run())
    mcp._comsol_job_manager.shutdown()  # type: ignore[attr-defined]
    mcp._comsol_backend.shutdown()  # type: ignore[attr-defined]


def test_mock_full_simulation_workflow_via_mcp(tmp_path: Path) -> None:
    mcp = create_server(ComsolMcpConfig(backend="mock"))

    async def _run() -> None:
        doc = _decode_tool_result(await mcp.call_tool("comsol_doctor", {"check_live": True}))
        assert doc["ok"] is True
        assert doc["data"]["backend"] == "mock"

        created = _decode_tool_result(
            await mcp.call_tool("model_create", {"name": "ThermalCube", "dim": 3})
        )
        assert created["ok"] is True
        model_id = created["data"]["model_id"]

        p_res = _decode_tool_result(
            await mcp.call_tool("param_set", {"model_id": model_id, "params": {"L": "0.1 [m]"}})
        )
        assert p_res["ok"] is True

        g_res = _decode_tool_result(
            await mcp.call_tool(
                "geom_add_primitive",
                {
                    "model_id": model_id,
                    "shape": "Block",
                    "tag": "blk1",
                    "properties": {"size": ["L", "L", "L"]},
                },
            )
        )
        assert g_res["ok"] is True

        built = _decode_tool_result(await mcp.call_tool("geom_build", {"model_id": model_id}))
        page = _decode_tool_result(await mcp.call_tool("boundary_inspect", {"model_id": model_id}))
        assert built["ok"] is True
        assert built["data"]["entities"]["boundaries"] == 6
        bnd_labels = {b["id"]: b["labels"] for b in built["data"]["boundaries"]}
        assert "x_min" in bnd_labels[1]
        assert "x_max" in bnd_labels[6]

        sel = _decode_tool_result(
            await mcp.call_tool(
                "selection_create",
                {
                    "model_id": model_id,
                    "tag": "sel_hot",
                    "kind": "BallSelection",
                    "entity_dim": 2,
                    "params": {"entitydim": 2, "radius": "10 [mm]", "posx": "0"},
                },
            )
        )
        assert sel["ok"] is True
        assert sel["data"]["selection"]["kind"] == "Ball"
        assert sel["data"]["selection"]["params"]["r"] == "10 [mm]"
        assert sel["data"]["selection"]["matched_entities"] == [1]
        assert len(sel["warnings"]) >= 2

        mat = _decode_tool_result(
            await mcp.call_tool(
                "material_define",
                {"model_id": model_id, "tag": "mat1", "label": "Aluminum", "preset": "aluminum"},
            )
        )
        assert mat["ok"] is True

        ht = _decode_tool_result(
            await mcp.call_tool(
                "physics_add",
                {"model_id": model_id, "tag": "ht", "interface": "HeatTransferInSolids"},
            )
        )
        assert ht["ok"] is True
        assert ht["data"]["physics"]["interface"] == "HeatTransfer"

        solid = _decode_tool_result(
            await mcp.call_tool(
                "physics_add",
                {"model_id": model_id, "tag": "solid", "interface": "SolidMechanics"},
            )
        )
        assert solid["ok"] is True

        args = {
            "model_id": model_id, "physics_tag": "ht", "feature_tag": "temp1",
            "feature_type": "TemperatureBoundary", "dim": 2,
        }
        for missing in ({}, {"selection": {}}):
            with pytest.raises(ToolError):
                await mcp.call_tool("boundary_add", {**args, **missing})
        args["selection"] = {"mode": "entities", "entities": [1]}
        for token in (None, "invented"):
            result = _decode_tool_result(
                await mcp.call_tool("boundary_add", {**args, "inspection_id": token})
            )
            assert not result["ok"] and "boundary_inspect" in result["errors"][0]

        explicit = {
            "model_id": model_id, "tag": "named_top", "kind": "Explicit",
            "entity_dim": 2, "params": {"entities": [1]},
        }
        failed = _decode_tool_result(await mcp.call_tool("selection_create", explicit))
        assert not failed["ok"] and "boundary_inspect" in failed["errors"][0]
        explicit["inspection_id"] = page["data"]["inspection_id"]
        assert _decode_tool_result(await mcp.call_tool("selection_create", explicit))["ok"]

        bc1 = _decode_tool_result(
            await mcp.call_tool(
                "boundary_add",
                {
                    "model_id": model_id,
                    "physics_tag": "ht",
                    "inspection_id": page["data"]["inspection_id"],
                    "feature_tag": "temp1",
                    "feature_type": "TemperatureBoundary",
                    "dim": 2,
                    "properties": {"T0": "300 [K]"},
                    "selection": {"mode": "entities", "entities": [1]},
                },
            )
        )
        assert bc1["ok"] is True

        mp = _decode_tool_result(
            await mcp.call_tool(
                "multiphysics_add",
                {
                    "model_id": model_id,
                    "tag": "tef1",
                    "coupling": "ThermalExpansion",
                    "options": {"solid_tag": "solid"},
                },
            )
        )
        assert mp["ok"] is True

        mesh = _decode_tool_result(
            await mcp.call_tool(
                "mesh_build", {"model_id": model_id, "preset": "normal", "hmax": "0.02 [m]"}
            )
        )
        assert mesh["ok"] is True

        pre = _decode_tool_result(
            await mcp.call_tool("model_preflight_check", {"model_id": model_id})
        )
        assert pre["ok"] is True
        assert pre["data"]["ready_to_solve"] is True
        assert len(pre["data"]["model_fingerprint"]) == 64

        submitted = _decode_tool_result(
            await mcp.call_tool("study_solve", {"model_id": model_id, "async_mode": True})
        )
        assert submitted["ok"] is True
        job_id = submitted["data"]["job_id"]

        final_job: dict[str, Any] = {}
        for _ in range(50):
            final_job = _decode_tool_result(await mcp.call_tool("job_status", {"job_id": job_id}))
            if final_job["data"]["status"] in {"succeeded", "failed"}:
                break
            time.sleep(0.02)
        assert final_job["data"]["status"] == "succeeded"
        # Reading a finished job does not consume its result.
        repeated = _decode_tool_result(await mcp.call_tool("job_status", {"job_id": job_id}))
        assert repeated == final_job

        inspected = _decode_tool_result(
            await mcp.call_tool("model_manage", {"action": "inspect", "model_id": model_id})
        )
        source = inspected["data"]["tree"]["solution_datasets"][0]
        assert source["dataset_tag"] == "dset1"
        ev = _decode_tool_result(
            await mcp.call_tool(
                "field_evaluate",
                {
                    "model_id": model_id,
                    "expr": "T",
                    "unit": "K",
                    "points": [[0.05, 0.05, 0.05]],
                    "dataset_tag": source["dataset_tag"],
                    "solution_index": 1,
                },
            )
        )
        assert ev["ok"] is True
        assert ev["data"]["study_tag"] == source["study_tag"]
        assert ev["data"]["solution_index"] == 1
        assert ev["data"]["stats"]["min"] == 300.0
        assert ev["data"]["stats"]["max"] == 400.0
        assert abs(ev["data"]["probes"][0]["value"] - 350.0) < 1e-6
        assert ev["data"]["model_fingerprint"] == pre["data"]["model_fingerprint"]

        png_path = tmp_path / "slice.png"
        csv_path = tmp_path / "nodes.csv"
        png_res = _decode_tool_result(
            await mcp.call_tool(
                "result_export",
                {
                    "model_id": model_id,
                    "expr": "T",
                    "output_path": str(png_path),
                    "format": "png",
                    "unit": "K",
                },
            )
        )
        csv_res = _decode_tool_result(
            await mcp.call_tool(
                "result_export",
                {
                    "model_id": model_id,
                    "expr": "T",
                    "output_path": str(csv_path),
                    "format": "csv",
                    "dataset_tag": source["dataset_tag"],
                    "solution_index": 1,
                },
            )
        )
        assert png_res["ok"] is True and png_path.exists() and png_path.stat().st_size > 1000
        assert csv_res["ok"] is True and csv_path.exists() and csv_path.stat().st_size > 100
        assert len(png_res["data"]["sha256"]) == 64
        assert len(csv_res["data"]["sha256"]) == 64
        assert csv_res["data"]["dataset_tag"] == source["dataset_tag"]

        script_res = _decode_tool_result(
            await mcp.call_tool("model_manage", {"action": "export_script", "model_id": model_id})
        )
        assert script_res["ok"] is True
        assert "mph.start()" in script_res["data"]["script"]
        compile(script_res["data"]["script"], "<mock_codegen>", "exec")

        res_contents = list(await mcp.read_resource(f"comsol://model/{model_id}/tree"))
        assert model_id in res_contents[0].content

        save_path = tmp_path / "saved_mock.py"
        saved = _decode_tool_result(
            await mcp.call_tool(
                "model_manage",
                {"action": "save", "model_id": model_id, "path": str(save_path)},
            )
        )
        assert saved["ok"] is True and save_path.exists()
        assert len(saved["data"]["sha256"]) == 64
        assert "backup_path" not in saved["data"]

        saved2 = _decode_tool_result(
            await mcp.call_tool(
                "model_manage",
                {"action": "save", "model_id": model_id, "path": str(save_path)},
            )
        )
        assert saved2["ok"] is True
        backup_file = Path(saved2["data"]["backup_path"])
        assert backup_file.exists() and ".bak-" in backup_file.name

    asyncio.run(_run())
    mcp._comsol_job_manager.shutdown()  # type: ignore[attr-defined]
    mcp._comsol_backend.shutdown()  # type: ignore[attr-defined]


def test_mock_parametric_sweep_updates_temperature_field() -> None:
    mcp = create_server(ComsolMcpConfig(backend="mock"))

    async def _run() -> None:
        created = _decode_tool_result(
            await mcp.call_tool("model_create", {"name": "SweepCube", "dim": 3})
        )
        model_id = created["data"]["model_id"]
        await mcp.call_tool(
            "param_set",
            {"model_id": model_id, "params": {"T_cold": "300 [K]", "T_hot": "350 [K]"}},
        )
        await mcp.call_tool(
            "geom_add_primitive",
            {
                "model_id": model_id,
                "shape": "Block",
                "tag": "blk1",
                "properties": {"size": [0.1, 0.1, 0.1]},
            },
        )
        built = _decode_tool_result(await mcp.call_tool("geom_build", {"model_id": model_id}))
        page = _decode_tool_result(await mcp.call_tool("boundary_inspect", {"model_id": model_id}))
        x_min_id = next(b["id"] for b in built["data"]["boundaries"] if "x_min" in b["labels"])
        x_max_id = next(b["id"] for b in built["data"]["boundaries"] if "x_max" in b["labels"])

        await mcp.call_tool(
            "material_define",
            {"model_id": model_id, "tag": "mat1", "label": "Aluminum", "preset": "aluminum"},
        )
        await mcp.call_tool(
            "physics_add",
            {"model_id": model_id, "tag": "ht", "interface": "HeatTransfer"},
        )
        await mcp.call_tool(
            "boundary_add",
            {
                "model_id": model_id,
                "physics_tag": "ht",
                "inspection_id": page["data"]["inspection_id"],
                "feature_tag": "t_cold",
                "feature_type": "TemperatureBoundary",
                "dim": 2,
                "properties": {"T0": "T_cold"},
                "selection": {"mode": "entities", "entities": [x_min_id]},
            },
        )
        await mcp.call_tool(
            "boundary_add",
            {
                "model_id": model_id,
                "physics_tag": "ht",
                "inspection_id": page["data"]["inspection_id"],
                "feature_tag": "t_hot",
                "feature_type": "TemperatureBoundary",
                "dim": 2,
                "properties": {"T0": "T_hot"},
                "selection": {"mode": "entities", "entities": [x_max_id]},
            },
        )

        observed_max: list[float] = []
        for target_k in (350, 500):
            await mcp.call_tool(
                "param_set",
                {"model_id": model_id, "params": {"T_hot": f"{target_k} [K]"}},
            )
            await mcp.call_tool("geom_build", {"model_id": model_id})
            await mcp.call_tool("mesh_build", {"model_id": model_id, "preset": "normal"})
            solved = _decode_tool_result(
                await mcp.call_tool(
                    "study_solve",
                    {"model_id": model_id, "study_tag": "std1", "study_type": "Stationary"},
                )
            )
            assert solved["ok"] is True
            ev = _decode_tool_result(
                await mcp.call_tool(
                    "field_evaluate",
                    {"model_id": model_id, "expr": "T", "unit": "K", "stats_only": True},
                )
            )
            observed_max.append(ev["data"]["stats"]["max"])

        assert observed_max == [350.0, 500.0]

    asyncio.run(_run())
    mcp._comsol_job_manager.shutdown()  # type: ignore[attr-defined]
    mcp._comsol_backend.shutdown()  # type: ignore[attr-defined]


def test_offline_mph_zip_and_placeholder_inspector(tmp_path: Path) -> None:
    mph_path = tmp_path / "sample_chip.mph"
    with zipfile.ZipFile(mph_path, "w") as zf:
        zf.writestr(
            "modelinfo.xml",
            '<modelInfo version="6.4" title="ChipTSV" author="tester"/>',
        )
        zf.writestr(
            "model.xml",
            (
                "<model>"
                '<param name="W_chip"/><param name="T_amb"/>'
                '<physics tag="ht" type="HeatTransfer"/>'
                '<mesh tag="mesh1"/><study tag="std1"/>'
                "</model>"
            ),
        )
        zf.writestr("mesh1.mphbin", b"mesh")
        zf.writestr("sol1.mphphb", b"sol")
        zf.writestr("modelimage.png", b"png")

    mcp = create_server(ComsolMcpConfig(backend="mock", workspace_dir=tmp_path))
    try:
        res = _decode_tool_result(
            asyncio.run(
                mcp.call_tool(
                    "model_manage",
                    {"action": "inspect_file", "path": str(mph_path)},
                )
            )
        )
        assert res["ok"] is True
        data = res["data"]
        assert data["archive_type"] == "comsol_mph_zip"
        assert data["metadata"]["version"] == "6.4"
        assert data["metadata"]["title"] == "ChipTSV"
        assert data["inventory"]["mesh_binaries"] == 1
        assert data["inventory"]["solution_binaries"] == 1
        assert data["inventory"]["has_thumbnail"] is True
        assert data["discovered"]["parameters"] == ["T_amb", "W_chip"]
        assert data["discovered"]["physics"] == [{"tag": "ht", "type": "HeatTransfer"}]
        assert data["discovered"]["study_tags"] == ["std1"]
        assert data["discovered"]["mesh_tags"] == ["mesh1"]
        assert len(data["sha256"]) == 64

        assert cli_main(["inspect", str(mph_path), "--workspace-dir", str(tmp_path)]) == 0
    finally:
        mcp._comsol_job_manager.shutdown()  # type: ignore[attr-defined]
        mcp._comsol_backend.shutdown()  # type: ignore[attr-defined]


def test_mock_electrolyzer_polarization_workflow_via_mcp(tmp_path: Path) -> None:
    mcp = create_server(ComsolMcpConfig(backend="mock", workspace_dir=tmp_path))

    async def _run() -> None:
        c1 = _decode_tool_result(
            await mcp.call_tool("model_create", {"name": "PEMWE_1D", "dim": 1})
        )
        assert c1["ok"] is True
        mid = c1["data"]["model_id"]

        await mcp.call_tool(
            "param_set",
            {
                "model_id": mid,
                "params": {"L_gdl": "200e-6 [m]", "L_mem": "180e-6 [m]", "E_cell": "1.6 [V]"},
            },
        )
        iv = _decode_tool_result(
            await mcp.call_tool(
                "geom_add_primitive",
                {
                    "model_id": mid,
                    "shape": "Interval",
                    "tag": "i1",
                    "properties": {
                        "specify": "coord",
                        "coord": ["0", "L_gdl", "L_gdl+L_mem", "2*L_gdl+L_mem"],
                    },
                },
            )
        )
        assert iv["ok"] is True

        built = _decode_tool_result(await mcp.call_tool("geom_build", {"model_id": mid}))
        assert built["ok"] is True
        assert built["data"]["entities"]["domains"] == 3
        assert len(built["data"]["domains"]) == 3
        assert len(built["data"]["boundaries"]) == 4

        mat = _decode_tool_result(
            await mcp.call_tool(
                "material_define",
                {"model_id": mid, "tag": "mat_mem", "label": "Nafion", "preset": "nafion_117"},
            )
        )
        assert mat["ok"] is True

        we = _decode_tool_result(
            await mcp.call_tool(
                "physics_add",
                {"model_id": mid, "tag": "we", "interface": "pemwe"},
            )
        )
        assert we["ok"] is True
        assert we["data"]["physics"]["interface"] == "WaterElectrolyzer"
        assert "icph1" in we["data"]["physics"]["default_features"]

        assert (
            _decode_tool_result(
                await mcp.call_tool(
                    "boundary_add",
                    {
                        "model_id": mid,
                        "physics_tag": "we",
                        "feature_tag": "icph1",
                        "feature_type": "ElectrolytePhase",
                        "dim": 1,
                        "properties": {"sigmal": "10 [S/m]"},
                        "mode": "update",
                    },
                )
            )["ok"]
            is True
        )

        for ftag, ftype, did, props in [
            ("h2gdl1", "H2GasDiffusionLayer", 1, {"sigmas": "1000 [S/m]"}),
            ("mem1", "Membrane", 2, {}),
            ("o2gdl1", "O2GasDiffusionLayer", 3, {"sigmas": "1000 [S/m]"}),
        ]:
            assert (
                _decode_tool_result(
                    await mcp.call_tool(
                        "boundary_add",
                        {
                            "model_id": mid,
                            "physics_tag": "we",
                            "feature_tag": ftag,
                            "feature_type": ftype,
                            "dim": 1,
                            "properties": props,
                            "selection": {"mode": "entities", "entities": [did]},
                        },
                    )
                )["ok"]
                is True
            )

        th2 = _decode_tool_result(
            await mcp.call_tool(
                "boundary_add",
                {
                    "model_id": mid,
                    "physics_tag": "we",
                    "feature_tag": "th2gde1",
                    "feature_type": "ThinH2GasDiffusionElectrode",
                    "dim": 0,
                    "selection": {"mode": "entities", "entities": [2]},
                },
            )
        )
        assert th2["ok"] is True
        assert (
            _decode_tool_result(
                await mcp.call_tool(
                    "boundary_add",
                    {
                        "model_id": mid,
                        "physics_tag": "we",
                        "feature_tag": "th2gder1",
                        "feature_type": "ThinH2GasDiffusionElectrodeReaction",
                        "dim": 0,
                        "properties": {"i0_ref": "100 [A/m^2]"},
                        "parent_feature": "th2gde1",
                        "mode": "update",
                    },
                )
            )["ok"]
            is True
        )

        assert (
            _decode_tool_result(
                await mcp.call_tool(
                    "boundary_add",
                    {
                        "model_id": mid,
                        "physics_tag": "we",
                        "feature_tag": "pot1",
                        "feature_type": "ElectricPotential",
                        "dim": 0,
                        "properties": {"phisbnd": "E_cell"},
                        "selection": {"mode": "entities", "entities": [4]},
                        "parent_feature": "ecph1",
                        "mode": "create",
                    },
                )
            )["ok"]
            is True
        )

        mesh = _decode_tool_result(
            await mcp.call_tool("mesh_build", {"model_id": mid, "preset": "normal"})
        )
        assert mesh["ok"] is True
        assert mesh["data"]["mesh"]["element_type"] == "Edge"

        pre = _decode_tool_result(
            await mcp.call_tool("model_preflight_check", {"model_id": mid})
        )
        assert pre["ok"] is True and pre["data"]["ready_to_solve"] is True

        currents: list[float] = []
        for v in (1.6, 1.9):
            await mcp.call_tool(
                "param_set", {"model_id": mid, "params": {"E_cell": f"{v} [V]"}}
            )
            await mcp.call_tool("geom_build", {"model_id": mid})
            await mcp.call_tool("mesh_build", {"model_id": mid, "preset": "normal"})
            sol = _decode_tool_result(
                await mcp.call_tool(
                    "study_solve",
                    {
                        "model_id": mid,
                        "study_tag": "std1",
                        "steps": [
                            {"tag": "cdi", "type": "CurrentDistributionInitialization"},
                            {"tag": "stat", "type": "Stationary"},
                        ],
                    },
                )
            )
            assert sol["ok"] is True and len(sol["data"]["steps"]) == 2
            integ = _decode_tool_result(
                await mcp.call_tool(
                    "field_integrate",
                    {
                        "model_id": mid,
                        "expr": "we.Isx",
                        "operation": "point",
                        "entity_dim": 0,
                        "unit": "A/m^2",
                        "selection": {"mode": "entities", "entities": [4]},
                    },
                )
            )
            assert integ["ok"] is True
            currents.append(abs(float(integ["data"]["value"])))

        assert currents[1] > currents[0] > 0.0

        png_1d = tmp_path / "pem1d_phil.png"
        exp_1d = _decode_tool_result(
            await mcp.call_tool(
                "result_export",
                {
                    "model_id": mid,
                    "expr": "we.phil",
                    "output_path": str(png_1d),
                    "format": "png",
                    "unit": "V",
                },
            )
        )
        assert exp_1d["ok"] is True and png_1d.exists() and png_1d.stat().st_size > 1000

        script_res = _decode_tool_result(
            await mcp.call_tool("model_manage", {"action": "export_script", "model_id": mid})
        )
        assert script_res["ok"] is True
        compile(script_res["data"]["script"], "<mock_pem1d>", "exec")

        # 2. 2D SecondaryCurrentDistribution + ElectrochemicalHeating workflow
        c2 = _decode_tool_result(
            await mcp.call_tool("model_create", {"name": "SCD_Thermal_2D", "dim": 2})
        )
        mid2 = c2["data"]["model_id"]
        await mcp.call_tool(
            "geom_add_primitive",
            {
                "model_id": mid2,
                "shape": "Rectangle",
                "tag": "r1",
                "properties": {"size": ["0.002", "0.01"], "pos": ["0", "0"]},
            },
        )
        await mcp.call_tool("geom_build", {"model_id": mid2})
        insp2 = _decode_tool_result(await mcp.call_tool("boundary_inspect", {"model_id": mid2}))
        insp2_id = insp2["data"]["inspection_id"]
        await mcp.call_tool(
            "material_define",
            {"model_id": mid2, "tag": "mat1", "label": "Nafion", "preset": "nafion_117"},
        )
        await mcp.call_tool(
            "physics_add", {"model_id": mid2, "tag": "cd", "interface": "scd"}
        )
        assert (
            _decode_tool_result(
                await mcp.call_tool(
                    "boundary_add",
                    {
                        "model_id": mid2,
                        "physics_tag": "cd",
                        "feature_tag": "es_ano",
                        "feature_type": "ElectrodeSurface",
                        "dim": 1,
                        "properties": {"phisext0": "1.8 [V]"},
                        "selection": {"mode": "entities", "entities": [4]},
                        "inspection_id": insp2_id,
                    },
                )
            )["ok"]
            is True
        )
        er_res = _decode_tool_result(
            await mcp.call_tool(
                "boundary_add",
                {
                    "model_id": mid2,
                    "physics_tag": "cd",
                    "feature_tag": "er1",
                    "feature_type": "ElectrodeReaction",
                    "dim": 1,
                    "properties": {"Eeq": "1.23 [V]", "alpha_a": "0.5", "alpha_c": "0.5"},
                    "parent_feature": "es_ano",
                    "mode": "update",
                },
            )
        )
        assert er_res["ok"] is True
        assert er_res["data"]["boundary"]["properties"]["alphaa"] == "0.5"
        await mcp.call_tool(
            "physics_add", {"model_id": mid2, "tag": "ht", "interface": "HeatTransfer"}
        )
        assert (
            _decode_tool_result(
                await mcp.call_tool(
                    "boundary_add",
                    {
                        "model_id": mid2,
                        "physics_tag": "ht",
                        "feature_tag": "t1",
                        "feature_type": "TemperatureBoundary",
                        "dim": 1,
                        "properties": {"T0": "333.15 [K]"},
                        "selection": {"mode": "entities", "entities": [2, 3]},
                        "inspection_id": insp2_id,
                    },
                )
            )["ok"]
            is True
        )
        await mcp.call_tool(
            "multiphysics_add",
            {"model_id": mid2, "tag": "ech1", "coupling": "ElectrochemicalHeating"},
        )
        await mcp.call_tool("mesh_build", {"model_id": mid2, "preset": "normal"})
        pre2 = _decode_tool_result(
            await mcp.call_tool("model_preflight_check", {"model_id": mid2})
        )
        assert pre2["ok"] is True and pre2["data"]["ready_to_solve"] is True
        await mcp.call_tool(
            "study_solve",
            {
                "model_id": mid2,
                "study_tag": "std1",
                "steps": [
                    {"tag": "cdi", "type": "CurrentDistributionInitialization"},
                    {"tag": "stat", "type": "Stationary"},
                ],
            },
        )
        ev_t = _decode_tool_result(
            await mcp.call_tool(
                "field_evaluate", {"model_id": mid2, "expr": "T", "unit": "K", "stats_only": True}
            )
        )
        assert ev_t["ok"] is True and ev_t["data"]["stats"]["max"] > 333.15

    asyncio.run(_run())
    mcp._comsol_job_manager.shutdown()  # type: ignore[attr-defined]
    mcp._comsol_backend.shutdown()  # type: ignore[attr-defined]


def test_mock_electrolyzer_build_analyze_and_subset_inspection(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    mcp = create_server(ComsolMcpConfig(backend="mock", workspace_dir=ws))

    async def _run() -> None:
        for topo in ("pem_1d", "alkaline_2d", "scd_thermal_2d", "rib_channel_2d", "rib_channel_3d"):
            built = _decode_tool_result(
                await mcp.call_tool("electrolyzer_build", {"topology": topo})
            )
            assert built["ok"] is True, built
            mid = built["data"]["model_id"]
            assert built["data"]["ready_to_solve"] is True

            out_dir = ws / topo
            analyzed = _decode_tool_result(
                await mcp.call_tool(
                    "electrolyzer_analyze",
                    {
                        "model_id": mid,
                        "voltages": [1.5, 1.75, 2.0],
                        "output_dir": str(out_dir),
                    },
                )
            )
            assert analyzed["ok"] is True, analyzed
            pts = analyzed["data"]["points"]
            assert len(pts) == 3
            assert pts[2]["current_density_A_m2"] > pts[0]["current_density_A_m2"] > 0.0
            assert analyzed["data"]["conservation_checks"]["passed"] is True
            artifacts = analyzed["data"]["artifacts"]
            for key in ("polarization_csv", "polarization_png", "dashboard_png", "reproduce_script"):
                assert Path(artifacts[key]["path"]).exists()
            compile(Path(artifacts["reproduce_script"]["path"]).read_text(encoding="utf-8"), topo, "exec")

            if topo == "pem_1d":
                escaped = _decode_tool_result(
                    await mcp.call_tool(
                        "electrolyzer_analyze",
                        {
                            "model_id": mid,
                            "output_dir": str(tmp_path / "escaped"),
                        },
                    )
                )
                assert escaped["ok"] is False

            await mcp.call_tool("model_manage", {"action": "close", "model_id": mid})

        # Verify boundary_inspect(allow_subset=True) + auxiliary_sweep via MCP tools
        c = _decode_tool_result(await mcp.call_tool("model_create", {"name": "SubsetRib", "dim": 2}))
        mid_s = c["data"]["model_id"]
        await mcp.call_tool("param_set", {"model_id": mid_s, "params": {"E_cell": "1.6 [V]"}})
        for tag, x0 in (("r1", "0"), ("r2", "0.002")):
            await mcp.call_tool(
                "geom_add_primitive",
                {
                    "model_id": mid_s,
                    "shape": "Rectangle",
                    "tag": tag,
                    "properties": {"size": ["0.002", "0.002"], "pos": [x0, "0"]},
                },
            )
        await mcp.call_tool("geom_build", {"model_id": mid_s})
        strict_fail = _decode_tool_result(
            await mcp.call_tool("boundary_inspect", {"model_id": mid_s, "position": "y_min"})
        )
        assert strict_fail["ok"] is False
        sub_ok = _decode_tool_result(
            await mcp.call_tool(
                "boundary_inspect",
                {"model_id": mid_s, "position": "y_min", "allow_subset": True},
            )
        )
        assert sub_ok["ok"] is True
        first_id = sub_ok["data"]["matched_entities"][0]
        await mcp.call_tool(
            "material_define",
            {"model_id": mid_s, "tag": "mat1", "label": "Nafion", "preset": "nafion_117"},
        )
        await mcp.call_tool("physics_add", {"model_id": mid_s, "tag": "cd", "interface": "scd"})
        bc_sub = _decode_tool_result(
            await mcp.call_tool(
                "boundary_add",
                {
                    "model_id": mid_s,
                    "physics_tag": "cd",
                    "feature_tag": "es_cat",
                    "feature_type": "ElectrodeSurface",
                    "dim": 1,
                    "properties": {"phisext0": "0 [V]"},
                    "selection": {"mode": "entities", "entities": [first_id]},
                    "inspection_id": sub_ok["data"]["inspection_id"],
                },
            )
        )
        assert bc_sub["ok"] is True
        await mcp.call_tool("mesh_build", {"model_id": mid_s, "preset": "normal"})
        sw = _decode_tool_result(
            await mcp.call_tool(
                "study_solve",
                {
                    "model_id": mid_s,
                    "auxiliary_sweep": {"param": "E_cell", "values": [1.6, 1.8], "unit": "V"},
                },
            )
        )
        assert sw["ok"] is True and sw["data"]["num_solutions"] == 2
        ev = _decode_tool_result(
            await mcp.call_tool("field_evaluate", {"model_id": mid_s, "expr": "phil", "stats_only": True})
        )
        assert len(ev["data"]["frame_stats"]) == 2

        for air_topo, air_vs in (
            ("air_cathode_1d", [1.30, 1.05, 0.85]),
            ("air_cathode_2d", [1.30, 1.00, 0.70]),
            ("air_cathode_3d", [1.30, 1.00, 0.70]),
        ):
            built_air = _decode_tool_result(
                await mcp.call_tool("air_cathode_build", {"topology": air_topo})
            )
            assert built_air["ok"] is True, built_air
            mid_air = built_air["data"]["model_id"]
            out_air = ws / air_topo
            analyzed_air = _decode_tool_result(
                await mcp.call_tool(
                    "air_cathode_analyze",
                    {
                        "model_id": mid_air,
                        "voltages": air_vs,
                        "output_dir": str(out_air),
                    },
                )
            )
            assert analyzed_air["ok"] is True, analyzed_air
            assert analyzed_air["data"]["conservation_checks"]["passed"] is True
            for key in ("polarization_csv", "polarization_png", "dashboard_png", "reproduce_script"):
                assert Path(analyzed_air["data"]["artifacts"][key]["path"]).exists()
            await mcp.call_tool("model_manage", {"action": "close", "model_id": mid_air})

    asyncio.run(_run())
    mcp._comsol_job_manager.shutdown()  # type: ignore[attr-defined]
    mcp._comsol_backend.shutdown()  # type: ignore[attr-defined]
