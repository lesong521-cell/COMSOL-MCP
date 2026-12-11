"""Live COMSOL 6.4 integration tests using a single shared client-server session."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from comsol_mcp.backends.live import LiveBackend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.guardrails.preflight import run_preflight

pytestmark = pytest.mark.live_comsol


@pytest.fixture(scope="module")
def live_backend() -> Iterator[LiveBackend]:
    backend = LiveBackend(ComsolMcpConfig(backend="live", session="client-server", cores=2))
    doc = backend.doctor(check_live=True)
    if not doc.get("ok"):
        pytest.skip(f"Local COMSOL 6.4 unavailable: {doc.get('errors')}")
    yield backend
    backend.shutdown()


def test_live_doctor_reports_64_and_modules(live_backend: LiveBackend) -> None:
    doc = live_backend.doctor(check_live=True)
    assert doc["ok"] is True
    assert str(doc["data"]["comsol_version"]).startswith("6.4")
    assert doc["data"]["licensed_modules_count"] > 0


@pytest.mark.skipif(sys.platform != "win32", reason="Regression for Windows live stdio startup")
def test_live_windows_stdio_starts_jvm(live_backend: LiveBackend, tmp_path: Path) -> None:
    # The fixture confirms that failures in the subprocess are specific to the stdio path.
    server = StdioServerParameters(
        command=sys.executable,
        args=["-X", "utf8", "-m", "comsol_mcp.cli", "serve", "--backend", "live", "--cores", "2"],
    )

    async def check() -> None:
        with (tmp_path / "stdio-server.log").open("w", encoding="utf-8") as log:
            async with (
                stdio_client(server, errlog=log) as (reader, writer),
                ClientSession(
                    reader, writer, read_timeout_seconds=timedelta(seconds=90)
                ) as session,
            ):
                await session.initialize()
                result = await session.call_tool("comsol_doctor", {"check_live": True})
                assert not result.isError
                assert result.structuredContent is not None
                assert result.structuredContent["ok"] is True
                assert result.structuredContent["data"]["live_connected"] is True

    asyncio.run(check())


def test_live_3d_heat_transfer_and_exports(live_backend: LiveBackend, tmp_path: Path) -> None:
    created = live_backend.model_create("LiveHeat3D", dim=3)
    assert created["ok"] is True
    model_id = created["data"]["model_id"]
    try:
        assert live_backend.param_set(model_id, {"L": "0.1 [m]"})["ok"] is True
        assert (
            live_backend.geom_add_primitive(
                model_id, "Block", "blk1", {"size": ["L", "L", "L"]}
            )["ok"]
            is True
        )
        built = live_backend.geom_build(model_id)
        assert built["ok"] is True
        assert built["data"]["entities"]["domains"] == 1
        assert built["data"]["entities"]["boundaries"] == 6
        bnds = {b["id"]: b for b in built["data"]["boundaries"]}
        assert "x_min" in bnds[1]["labels"]
        assert "x_max" in bnds[6]["labels"]

        sel = live_backend.selection_create(
            model_id,
            "sel_xmin",
            "Box",
            2,
            {"xmin": "-1e-6", "xmax": "1e-6", "condition": "inside"},
        )
        assert sel["ok"] is True, sel
        assert sel["data"]["selection"]["matched_entities"] == [1]

        assert (
            live_backend.material_define(
                model_id, "mat1", "Aluminum", {}, preset="aluminum"
            )["ok"]
            is True
        )
        assert live_backend.physics_add(model_id, "ht", "HeatTransfer")["ok"] is True
        assert (
            live_backend.boundary_add(
                model_id,
                "ht",
                "temp1",
                "TemperatureBoundary",
                2,
                {"T0": "300 [K]"},
                selection_mode="entities",
                entities=[1],
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "ht",
                "temp2",
                "TemperatureBoundary",
                2,
                {"T0": "400 [K]"},
                selection_mode="entities",
                entities=[6],
            )["ok"]
            is True
        )
        mesh = live_backend.mesh_build(model_id, preset="normal")
        assert mesh["ok"] is True, mesh
        assert mesh["data"]["mesh"]["num_elements"] > 0

        blocking, _warnings = run_preflight(live_backend.get_model_tree(model_id))
        assert blocking == []

        solved = live_backend.study_solve(model_id, study_tag="std1", study_type="Stationary")
        assert solved["ok"] is True, solved

        ev = live_backend.field_evaluate(
            model_id, "T", unit="K", points=[[0.05, 0.05, 0.05]]
        )
        assert ev["ok"] is True, ev
        assert abs(ev["data"]["stats"]["min"] - 300.0) < 0.1
        assert abs(ev["data"]["stats"]["max"] - 400.0) < 0.1
        assert 340.0 < ev["data"]["probes"][0]["value"] < 360.0

        png_path = tmp_path / "live_heat.png"
        csv_path = tmp_path / "live_heat.csv"
        png_res = live_backend.result_export(
            model_id, "T", str(png_path), fmt="png", unit="K", slice_axis="z", slice_value=0.05
        )
        csv_res = live_backend.result_export(model_id, "T", str(csv_path), fmt="csv", unit="K")
        assert png_res["ok"] is True and png_path.exists() and png_path.stat().st_size > 1000
        assert csv_res["ok"] is True and csv_path.exists() and csv_path.stat().st_size > 100
    finally:
        live_backend.model_close(model_id)


def test_live_3d_solid_mechanics_cantilever(live_backend: LiveBackend) -> None:
    created = live_backend.model_create("LiveCantilever3D", dim=3)
    assert created["ok"] is True
    model_id = created["data"]["model_id"]
    try:
        assert (
            live_backend.geom_add_primitive(
                model_id, "Block", "blk1", {"size": ["0.1", "0.02", "0.02"]}
            )["ok"]
            is True
        )
        assert live_backend.geom_build(model_id)["ok"] is True
        assert (
            live_backend.material_define(model_id, "mat1", "Steel", {}, preset="steel")["ok"]
            is True
        )
        assert live_backend.physics_add(model_id, "solid", "SolidMechanics")["ok"] is True
        assert (
            live_backend.boundary_add(
                model_id,
                "solid",
                "fix1",
                "Fixed",
                2,
                {},
                selection_mode="entities",
                entities=[1],
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "solid",
                "load1",
                "BoundaryLoad",
                2,
                {"forceReferenceArea": ["0", "0", "-1e5[Pa]"]},
                selection_mode="entities",
                entities=[6],
            )["ok"]
            is True
        )
        mesh = live_backend.mesh_build(model_id, preset="normal")
        assert mesh["ok"] is True, mesh
        solved = live_backend.study_solve(model_id)
        assert solved["ok"] is True, solved

        ev = live_backend.field_evaluate(model_id, "solid.disp", unit="m", stats_only=True)
        assert ev["ok"] is True, ev
        assert ev["data"]["stats"]["max"] > 0.0
    finally:
        live_backend.model_close(model_id)


def test_live_3d_electrostatics(live_backend: LiveBackend) -> None:
    created = live_backend.model_create("LiveElectrostatics3D", dim=3)
    assert created["ok"] is True
    model_id = created["data"]["model_id"]
    try:
        assert (
            live_backend.geom_add_primitive(
                model_id, "Block", "blk1", {"size": ["0.05", "0.05", "0.05"]}
            )["ok"]
            is True
        )
        assert live_backend.geom_build(model_id)["ok"] is True
        assert (
            live_backend.material_define(
                model_id, "mat1", "Air", {"relativepermittivity": "1"}
            )["ok"]
            is True
        )
        assert live_backend.physics_add(model_id, "es", "Electrostatics")["ok"] is True
        assert (
            live_backend.boundary_add(
                model_id,
                "es",
                "gnd1",
                "Ground",
                2,
                {},
                selection_mode="entities",
                entities=[1],
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "es",
                "ep1",
                "ElectricPotential",
                2,
                {"V0": "10 [V]"},
                selection_mode="entities",
                entities=[6],
            )["ok"]
            is True
        )
        mesh = live_backend.mesh_build(model_id, preset="normal")
        assert mesh["ok"] is True, mesh
        solved = live_backend.study_solve(model_id)
        assert solved["ok"] is True, solved

        ev = live_backend.field_evaluate(model_id, "V", unit="V", stats_only=True)
        assert ev["ok"] is True, ev
        assert abs(ev["data"]["stats"]["min"] - 0.0) < 1e-4
        assert abs(ev["data"]["stats"]["max"] - 10.0) < 1e-4
    finally:
        live_backend.model_close(model_id)


def test_live_3d_coupled_thermal_expansion(live_backend: LiveBackend) -> None:
    created = live_backend.model_create("LiveCoupledThermalExp3D", dim=3)
    assert created["ok"] is True
    model_id = created["data"]["model_id"]
    try:
        assert (
            live_backend.geom_add_primitive(
                model_id, "Block", "blk1", {"size": ["0.1", "0.02", "0.02"]}
            )["ok"]
            is True
        )
        built = live_backend.geom_build(model_id)
        assert built["ok"] is True, built
        boundaries = built["data"]["boundaries"]
        x_min_id = next(b["id"] for b in boundaries if "x_min" in b["labels"])
        x_max_id = next(b["id"] for b in boundaries if "x_max" in b["labels"])

        assert (
            live_backend.material_define(
                model_id, "mat1", "Aluminum", {}, preset="aluminum"
            )["ok"]
            is True
        )
        assert live_backend.physics_add(model_id, "ht", "HeatTransfer")["ok"] is True
        assert (
            live_backend.boundary_add(
                model_id,
                "ht",
                "t1",
                "TemperatureBoundary",
                2,
                {"T0": "300 [K]"},
                selection_mode="entities",
                entities=[x_min_id],
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "ht",
                "t2",
                "TemperatureBoundary",
                2,
                {"T0": "400 [K]"},
                selection_mode="entities",
                entities=[x_max_id],
            )["ok"]
            is True
        )

        assert live_backend.physics_add(model_id, "solid", "SolidMechanics")["ok"] is True
        assert (
            live_backend.boundary_add(
                model_id,
                "solid",
                "fix1",
                "Fixed",
                2,
                {},
                selection_mode="entities",
                entities=[x_min_id],
            )["ok"]
            is True
        )
        mp = live_backend.multiphysics_add(
            model_id,
            "tef1",
            "ThermalExpansion",
            options={"solid_tag": "solid", "Tref": "300 [K]", "temp_expr": "T"},
        )
        assert mp["ok"] is True, mp

        mesh = live_backend.mesh_build(model_id, preset="normal")
        assert mesh["ok"] is True, mesh

        blocking, _warnings = run_preflight(live_backend.get_model_tree(model_id))
        assert blocking == []

        solved = live_backend.study_solve(model_id, study_tag="std1", study_type="Stationary")
        assert solved["ok"] is True, solved

        ev_t = live_backend.field_evaluate(model_id, "T", unit="K", stats_only=True)
        assert ev_t["ok"] is True, ev_t
        assert abs(ev_t["data"]["stats"]["min"] - 300.0) < 0.2
        assert abs(ev_t["data"]["stats"]["max"] - 400.0) < 0.2

        ev_d = live_backend.field_evaluate(model_id, "solid.disp", unit="m", stats_only=True)
        assert ev_d["ok"] is True, ev_d
        assert 1.0e-4 < ev_d["data"]["stats"]["max"] < 1.35e-4

        compile(live_backend.get_model_script(model_id), "<live_coupled>", "exec")
    finally:
        live_backend.model_close(model_id)


def test_live_atomic_rollback_on_bad_property_allows_retry(live_backend: LiveBackend) -> None:
    created = live_backend.model_create("LiveRollback3D", dim=3)
    assert created["ok"] is True
    model_id = created["data"]["model_id"]
    try:
        assert (
            live_backend.geom_add_primitive(
                model_id, "Block", "blk1", {"size": ["0.05", "0.05", "0.05"]}
            )["ok"]
            is True
        )
        assert live_backend.geom_build(model_id)["ok"] is True
        assert live_backend.physics_add(model_id, "ht", "HeatTransfer")["ok"] is True

        # First call fails on non-existent property; node 't_retry' MUST be rolled back.
        failed = live_backend.boundary_add(
            model_id,
            "ht",
            "t_retry",
            "TemperatureBoundary",
            2,
            {"nonExistentPropXYZ": "123"},
            selection_mode="entities",
            entities=[1],
        )
        assert failed["ok"] is False

        # Immediate retry with the exact same feature_tag must succeed.
        retried = live_backend.boundary_add(
            model_id,
            "ht",
            "t_retry",
            "TemperatureBoundary",
            2,
            {"T0": "350 [K]"},
            selection_mode="entities",
            entities=[1],
        )
        assert retried["ok"] is True, retried
    finally:
        live_backend.model_close(model_id)


def test_live_save_and_reopen_solved_mph(live_backend: LiveBackend, tmp_path: Path) -> None:
    created = live_backend.model_create("LiveReopen3D", dim=3)
    assert created["ok"] is True
    model_id = created["data"]["model_id"]
    reopened_id: str | None = None
    mph_path = tmp_path / "reopen_test.mph"
    try:
        assert (
            live_backend.geom_add_primitive(
                model_id, "Block", "blk1", {"size": ["0.05", "0.05", "0.05"]}
            )["ok"]
            is True
        )
        assert live_backend.geom_build(model_id)["ok"] is True
        assert (
            live_backend.material_define(
                model_id, "mat1", "Aluminum", {}, preset="aluminum"
            )["ok"]
            is True
        )
        assert live_backend.physics_add(model_id, "ht", "HeatTransfer")["ok"] is True
        assert (
            live_backend.boundary_add(
                model_id,
                "ht",
                "t1",
                "TemperatureBoundary",
                2,
                {"T0": "300 [K]"},
                selection_mode="entities",
                entities=[1],
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "ht",
                "t2",
                "TemperatureBoundary",
                2,
                {"T0": "400 [K]"},
                selection_mode="entities",
                entities=[6],
            )["ok"]
            is True
        )
        assert live_backend.mesh_build(model_id, preset="coarse")["ok"] is True
        assert live_backend.study_solve(model_id)["ok"] is True

        saved = live_backend.model_save(model_id, str(mph_path))
        assert saved["ok"] is True, saved
        saved_path = saved["data"]["saved_path"]
        live_backend.model_close(model_id)
        model_id = ""

        opened = live_backend.model_open(saved_path)
        assert opened["ok"] is True, opened
        reopened_id = opened["data"]["model_id"]
        tree = live_backend.get_model_tree(reopened_id)
        assert tree["mesh"]["built"] is True
        assert tree["solved"] is True

        ev = live_backend.field_evaluate(reopened_id, "T", unit="K", stats_only=True)
        assert ev["ok"] is True, ev
        assert abs(ev["data"]["stats"]["min"] - 300.0) < 0.2
        assert abs(ev["data"]["stats"]["max"] - 400.0) < 0.2

        script = live_backend.get_model_script(reopened_id)
        compile(script, "<reopened_script>", "exec")
        assert "client.load(" in script

        native_model = live_backend._models[reopened_id].pymodel
        for tag in native_model.java.sol().tags():
            native_model.java.sol(str(tag)).clearSolutionData()
        cleared_path = tmp_path / "cleared.mph"
        assert live_backend.model_save(reopened_id, str(cleared_path))["ok"] is True
        cleared = live_backend.model_open(str(cleared_path))
        assert cleared["ok"] is True, cleared
        cleared_id = cleared["data"]["model_id"]
        try:
            assert cleared["data"]["solved"] is False
            assert live_backend.field_evaluate(cleared_id, "T", unit="K")["ok"] is False
        finally:
            live_backend.model_close(cleared_id)
    finally:
        if model_id:
            live_backend.model_close(model_id)
        if reopened_id:
            live_backend.model_close(reopened_id)
