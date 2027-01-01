"""Live COMSOL tests. Pin COMSOL_MCP_COMSOL_VERSION to test one installation per process."""

from __future__ import annotations

import asyncio
import csv
import os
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
    version = os.getenv("COMSOL_MCP_COMSOL_VERSION")
    backend = LiveBackend(
        ComsolMcpConfig(backend="live", session="client-server", cores=2, comsol_version=version)
    )
    doc = backend.doctor(check_live=True)
    if not doc.get("ok"):
        if backend.config.comsol_version:
            pytest.fail(f"Requested COMSOL installation unavailable: {doc.get('errors')}")
        pytest.skip(f"Local COMSOL unavailable: {doc.get('errors')}")
    yield backend
    backend.shutdown()


def test_live_doctor_reports_selected_version_and_modules(live_backend: LiveBackend) -> None:
    doc = live_backend.doctor(check_live=True)
    assert doc["ok"] is True
    expected = live_backend.config.comsol_version or doc["data"]["selected_version"]
    assert doc["data"]["comsol_version"] == expected
    assert expected in doc["data"]["runtime_version"]
    assert doc["data"]["licensed_modules_count"] > 0


@pytest.mark.skipif(sys.platform != "win32", reason="Regression for Windows live stdio startup")
def test_live_windows_stdio_starts_jvm(live_backend: LiveBackend, tmp_path: Path) -> None:
    # The fixture confirms that failures in the subprocess are specific to the stdio path.
    server = StdioServerParameters(
        command=sys.executable,
        args=[
            "-X",
            "utf8",
            "-m",
            "comsol_mcp.cli",
            "serve",
            "--backend",
            "live",
            "--cores",
            "2",
            "--comsol-version",
            live_backend.config.comsol_version or "auto",
        ],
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


@pytest.fixture
def solved_beam(live_backend: LiveBackend) -> Iterator[str]:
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
        yield model_id
    finally:
        if model_id in live_backend._models:
            live_backend.model_close(model_id)


def test_live_3d_solid_mechanics_cantilever(live_backend: LiveBackend, solved_beam: str) -> None:
    ev = live_backend.field_evaluate(solved_beam, "solid.disp", unit="m", stats_only=True)
    assert ev["ok"] is True, ev
    assert ev["data"]["stats"]["max"] > 0.0


def test_live_study_dataset_selection(
    live_backend: LiveBackend, solved_beam: str, tmp_path: Path
) -> None:
    """A second solve must not read the first study's default dataset."""
    b, mid = live_backend, solved_beam
    static = b.field_evaluate(mid, "abs(w)", unit="m")["data"]
    assert static["study_tag"] == "std1"
    conflict = b.study_solve(mid, study_type="FrequencyDomain")
    assert not conflict["ok"] and "Stationary" in conflict["errors"][0]
    solved = b.study_solve(mid, "std2", "FrequencyDomain", {"plist": "10 20"})
    assert solved["ok"], solved
    catalog = b.model_inspect(mid)["data"]["tree"]["solution_datasets"]
    tags = {row["study_tag"]: row["dataset_tag"] for row in catalog}
    assert set(tags) == {"std1", "std2"}
    latest = b.field_evaluate(mid, "abs(w)", unit="m", points=[[0.1, 0.01, 0.01]])
    assert latest["ok"], latest
    data = latest["data"]
    assert data["dataset_tag"] == tags["std2"]
    assert data["timesteps"] == data["solution_index"] == 2
    assert data["probes"][0]["value"] == data["probes"][0]["time_series"][-1]
    assert not b.field_evaluate(mid, "abs(w)", solution_index=3)["ok"]
    first = b.field_evaluate(mid, "abs(w)", unit="m", solution_index=1)["data"]
    assert first["solution_index"] == 1
    assert first["stats"]["max"] != pytest.approx(data["stats"]["max"], rel=1e-6)
    path = tmp_path / "first.csv"
    out = b.result_export(mid, "abs(w)", str(path), "csv", "m", solution_index=1)
    assert out["ok"] and out["data"]["dataset_tag"] == tags["std2"]
    with path.open(encoding="utf-8", newline="") as stream:
        maximum = max(float(row["abs(w)"]) for row in csv.DictReader(stream))
    assert maximum == pytest.approx(first["stats"]["max"], rel=1e-7)
    assert not b.field_evaluate(mid, "(3+4*i)*x")["ok"]
    magnitude = b.field_evaluate(mid, "abs((3+4*i)*x)", unit="m")
    assert magnitude["data"]["stats"]["max"] == pytest.approx(0.5)
    saved = b.model_save(mid, str(tmp_path / "two_studies.mph"))
    assert saved["ok"], saved
    b.model_close(mid)
    reopened = b.model_open(saved["data"]["saved_path"])["data"]["model_id"]
    try:
        ambiguous = b.field_evaluate(reopened, "abs(w)")
        assert not ambiguous["ok"] and "dataset_tag" in ambiguous["errors"][0]
        original = b.field_evaluate(reopened, "abs(w)", unit="m", dataset_tag=tags["std1"])
        assert original["data"]["stats"]["max"] == pytest.approx(static["stats"]["max"])
    finally:
        b.model_close(reopened)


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


def test_live_3d_coupled_thermal_expansion(live_backend: LiveBackend, tmp_path: Path) -> None:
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
        saved = live_backend.model_save(model_id, str(tmp_path / "expansion.mph"))
        assert saved["ok"], saved
        live_backend.model_close(model_id)
        opened = live_backend.model_open(saved["data"]["saved_path"])
        assert opened["ok"], opened
        model_id = opened["data"]["model_id"]
        terms = live_backend.get_model_tree(model_id)["multiphysics"]
        assert len(terms) == 1, opened
        assert terms[0]["coupling"] == "ThermalExpansion"
        assert terms[0]["options"]["solid_tag"] == "solid"
        assert terms[0]["options"]["temp_expr"] == "T"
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
        inspected = live_backend.boundary_inspect(reopened_id, position="x_max", expected_count=1)
        assert inspected["ok"], inspected["errors"]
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


def test_live_nonisothermal_flow_against_zero_flow(
    live_backend: LiveBackend, tmp_path: Path
) -> None:
    """With an imposed downstream hot face, advection should cool the channel center."""
    b = live_backend
    mid = b.model_create("HeatedChannel")["data"]["model_id"]
    try:
        assert b.param_set(mid, {"U_in": "0[m/s]"})["ok"]
        assert b.geom_add_primitive(mid, "Block", "bar", {"size": ["0.1", "0.02", "0.02"]})["ok"]
        faces = b.geom_build(mid)["data"]["boundaries"]
        ends = {
            label: [f["id"] for f in faces if label in f["labels"]] for label in ("x_min", "x_max")
        }
        assert len(ends["x_min"]) == len(ends["x_max"]) == 1
        props = {
            "density": "1000[kg/m^3]",
            "dynamicviscosity": "0.001[Pa*s]",
            "thermalconductivity": "0.6[W/(m*K)]",
            "heatcapacity": "4180[J/(kg*K)]",
            "ratioofspecificheat": "1",
            "thermalexpansioncoefficient": "0.0002[1/K]",
        }
        assert b.material_define(mid, "mat1", "Fluid", props)["ok"]
        assert b.physics_add(mid, "ht", "HeatTransferInFluids")["ok"]
        assert b.physics_add(mid, "spf", "LaminarFlow")["ok"]
        for tag, key, feature, values, side in [
            ("ht", "tin", "TemperatureBoundary", {"T0": "300[K]"}, "x_min"),
            ("ht", "tout", "TemperatureBoundary", {"T0": "310[K]"}, "x_max"),
            ("spf", "inl", "InletBoundary", {"U0in": "U_in"}, "x_min"),
            ("spf", "outl", "OutletBoundary", {"p0": "0[Pa]"}, "x_max"),
        ]:
            bc = b.boundary_add(mid, tag, key, feature, 2, values, "entities", entities=ends[side])
            assert bc["ok"], bc
        failed = b.multiphysics_add(mid, "nitf", "NonIsothermalFlow", {"invalidPropForTest": "1"})
        assert not failed["ok"]
        assert b.get_model_tree(mid)["multiphysics"] == []
        result = b.multiphysics_add(mid, "nitf", "NonIsothermalFlow")
        assert result["ok"], result
        node = result["data"]["multiphysics"]
        assert node["selected_entities"] == 1 and node["active"]
        mesh = b.mesh_build(mid, preset="normal")
        assert mesh["ok"], mesh
        assert not run_preflight(b.get_model_tree(mid))[0]

        def solve() -> tuple[float, float]:
            solved = b.study_solve(mid, step_params={"usestol": "on", "stol": "1e-6"})
            assert solved["ok"], solved
            t = b.field_evaluate(mid, "T", unit="K", points=[[0.05, 0.01, 0.01]])["data"]
            assert 299.99 < t["stats"]["min"] < 300.01
            assert 309.99 < t["stats"]["max"] < 310.01
            probe = t["probes"][0]
            assert probe["distance"] < 0.005
            residual = probe["value"] - (300 + 100 * probe["nearest_coords"][0])
            speed = b.field_evaluate(mid, "spf.U", unit="m/s", stats_only=True)["data"]["stats"][
                "max"
            ]
            print("Flow check", probe, "residual_K", residual, "max_speed_m_s", speed)
            return residual, speed

        zero, stationary_speed = solve()
        assert abs(zero) < 0.01 and stationary_speed < 1e-10
        assert b.param_set(mid, {"U_in": "1e-6[m/s]"})["ok"]
        # A parameter change invalidates the geometry and mesh, even for a BC input.
        assert b.geom_build(mid)["ok"]
        assert b.mesh_build(mid, preset="normal")["ok"]
        flowing, speed = solve()
        assert flowing < -0.1 and 0.5e-6 < speed < 4e-6

        path = tmp_path / "HeatedChannel.java"
        java = b.model_export_java(mid, str(path))
        assert java["ok"], java
        assert b"NonIsothermalFlow" in path.read_bytes()
        saved = b.model_save(mid, str(tmp_path / "flow.mph"))
        assert saved["ok"], saved
        b.model_close(mid)
        opened = b.model_open(saved["data"]["saved_path"])
        assert opened["ok"], opened
        mid = opened["data"]["model_id"]
        reloaded = b.get_model_tree(mid)["multiphysics"][0]
        assert reloaded["coupling"] == "NonIsothermalFlow"
        assert reloaded["active"] and reloaded["selected_entities"] == 1
        assert reloaded["options"] == {"Fluid_physics": "spf", "Heat_physics": "ht"}
    finally:
        b.model_close(mid)


def test_live_boundary_pages_and_readback(live_backend: LiveBackend) -> None:
    b = live_backend
    mid = b.model_create("BoundaryPages", dim=3)["data"]["model_id"]
    try:
        for i in range(12):
            assert b.geom_add_primitive(
                mid, "Block", f"blk{i}", {"size": [1, 1, 1], "pos": [2 * i, 0, 0]}
            )["ok"]
        assert b.geom_build(mid)["data"]["boundary_catalog_truncated"]
        assert b.boundary_inspect(mid)["data"]["next_offset"] == 64
        last = b.boundary_inspect(mid, offset=64)["data"]
        assert last["matched_entities"] == list(range(65, 73))
        assert last["next_offset"] is None
        assert not b.boundary_inspect(mid, position="z_max")["ok"]
        top = b.boundary_inspect(mid, position="z_max", expected_count=12, expected_measure=12)
        assert top["ok"], top["errors"]
        ids = top["data"]["matched_entities"]
        token = top["data"]["inspection_id"]
        assert max(ids) > 64
        assert b.physics_add(mid, "ht", "HeatTransfer")["ok"]
        args = (mid, "ht", "hot", "TemperatureBoundary", 2, {"T0": "300[K]"}, "entities")
        assert not b.boundary_add(*args, entities=ids[:-1], inspection_id=token)["ok"]
        result = b.boundary_add(*args, entities=ids, inspection_id=token)
        assert result["ok"], result["errors"]
        assert result["data"]["boundary"]["readback_entities"] == ids
        assert b.geom_build(mid)["ok"]
        assert not b.boundary_add(*args, entities=ids, inspection_id=token)["ok"]
    finally:
        b.model_close(mid)


def test_live_1d_pem_water_electrolyzer(live_backend: LiveBackend, tmp_path: Path) -> None:
    created = live_backend.model_create("LivePEMWE1D", dim=1)
    assert created["ok"] is True
    model_id = created["data"]["model_id"]
    try:
        assert (
            live_backend.param_set(
                model_id,
                {
                    "L_gdl": "200e-6 [m]",
                    "L_mem": "180e-6 [m]",
                    "E_cell": "1.6 [V]",
                    "T_op": "353.15 [K]",
                },
            )["ok"]
            is True
        )
        assert (
            live_backend.geom_add_primitive(
                model_id,
                "Interval",
                "i1",
                {"specify": "coord", "coord": ["0", "L_gdl", "L_gdl+L_mem", "2*L_gdl+L_mem"]},
            )["ok"]
            is True
        )
        built = live_backend.geom_build(model_id)
        assert built["ok"] is True, built
        assert built["data"]["entities"]["domains"] == 3
        assert built["data"]["entities"]["boundaries"] == 4
        assert len(built["data"]["domains"]) == 3
        assert len(built["data"]["boundaries"]) == 4

        doms = built["data"]["domains"]
        dom_h2 = next(d["id"] for d in doms if "x_min_domain" in d["labels"])
        dom_mem = next(d["id"] for d in doms if "x_interior_domain" in d["labels"])
        dom_o2 = next(d["id"] for d in doms if "x_max_domain" in d["labels"])
        pts = sorted(built["data"]["boundaries"], key=lambda b: b["centroid"][0])
        pt_h2_ext, pt_h2_cl, pt_o2_cl, pt_o2_ext = [int(p["id"]) for p in pts]

        assert live_backend.physics_add(model_id, "we", "WaterElectrolyzer")["ok"] is True
        assert (
            live_backend.boundary_add(
                model_id,
                "we",
                "icph1",
                "ElectrolytePhase",
                1,
                {"sigmal": "10 [S/m]", "minput_temperature": "T_op"},
                mode="update",
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "we",
                "h2gdl1",
                "H2GasDiffusionLayer",
                1,
                {"sigmas": "1000 [S/m]"},
                selection_mode="entities",
                entities=[dom_h2],
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "we",
                "mem1",
                "Membrane",
                1,
                {},
                selection_mode="entities",
                entities=[dom_mem],
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "we",
                "o2gdl1",
                "O2GasDiffusionLayer",
                1,
                {"sigmas": "1000 [S/m]"},
                selection_mode="entities",
                entities=[dom_o2],
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "we",
                "th2gde1",
                "ThinH2GasDiffusionElectrode",
                0,
                {},
                selection_mode="entities",
                entities=[pt_h2_cl],
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "we",
                "th2gder1",
                "ThinH2GasDiffusionElectrodeReaction",
                0,
                {"i0_ref": "100 [A/m^2]"},
                parent_feature="th2gde1",
                mode="update",
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "we",
                "to2gde1",
                "ThinO2GasDiffusionElectrode",
                0,
                {},
                selection_mode="entities",
                entities=[pt_o2_cl],
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "we",
                "to2gder1",
                "ThinO2GasDiffusionElectrodeReaction",
                0,
                {"i0_ref": "1e-2 [A/m^2]"},
                parent_feature="to2gde1",
                mode="update",
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "we",
                "egnd1",
                "ElectricGround",
                0,
                {},
                selection_mode="entities",
                entities=[pt_h2_ext],
                parent_feature="ecph1",
                mode="create",
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "we",
                "pot1",
                "ElectricPotential",
                0,
                {"phisbnd": "E_cell"},
                selection_mode="entities",
                entities=[pt_o2_ext],
                parent_feature="ecph1",
                mode="create",
            )["ok"]
            is True
        )

        mesh = live_backend.mesh_build(model_id, preset="fine")
        assert mesh["ok"] is True, mesh
        assert mesh["data"]["mesh"]["element_type"] == "Edge"

        blocking, _warnings = run_preflight(live_backend.get_model_tree(model_id))
        assert blocking == []

        steps = [
            {"tag": "cdi", "type": "CurrentDistributionInitialization", "params": {}},
            {"tag": "stat", "type": "Stationary", "params": {}},
        ]
        currents: list[float] = []
        for v_cell in (1.6, 1.9):
            assert live_backend.param_set(model_id, {"E_cell": f"{v_cell} [V]"})["ok"] is True
            assert live_backend.geom_build(model_id)["ok"] is True
            assert live_backend.mesh_build(model_id, preset="fine")["ok"] is True
            solved = live_backend.study_solve(model_id, study_tag="std1", steps=steps)
            assert solved["ok"] is True, solved
            pt_j = live_backend.field_integrate(
                model_id,
                "we.Isx",
                operation="point",
                entity_dim=0,
                unit="A/m^2",
                selection_mode="entities",
                entities=[pt_o2_ext],
            )
            assert pt_j["ok"] is True, pt_j
            currents.append(abs(float(pt_j["data"]["value"])))

        assert currents[1] > currents[0] > 10.0

        eeq_o2 = live_backend.field_integrate(
            model_id,
            "we.Eeq_to2gder1",
            operation="point",
            entity_dim=0,
            unit="V",
            selection_mode="entities",
            entities=[pt_o2_cl],
        )
        assert eeq_o2["ok"] is True, eeq_o2
        assert 1.10 < float(eeq_o2["data"]["value"]) < 1.30

        ev_phil = live_backend.field_evaluate(
            model_id, "we.phil", unit="V", points=[[290e-6]]
        )
        assert ev_phil["ok"] is True, ev_phil
        assert ev_phil["data"]["stats"]["finite_nodes"] > 0
        dphi_pem = float(ev_phil["data"]["stats"]["max"]) - float(ev_phil["data"]["stats"]["min"])
        assert 0.0 < dphi_pem < (1.9 - 1.1)
        assert ev_phil["data"]["probes"][0]["value"] == ev_phil["data"]["probes"][0]["value"]

        ev_phis = live_backend.field_evaluate(model_id, "we.phis", unit="V", stats_only=True)
        assert ev_phis["ok"] is True, ev_phis
        assert abs(ev_phis["data"]["stats"]["max"] - 1.9) < 0.05

        ev_ilx = live_backend.field_evaluate(model_id, "we.Ilx", unit="A/m^2", stats_only=True)
        assert ev_ilx["ok"] is True, ev_ilx
        assert abs(abs(ev_ilx["data"]["stats"]["mean"]) - currents[1]) / currents[1] < 0.02

        png_path = tmp_path / "live_pem1d_phil.png"
        csv_path = tmp_path / "live_pem1d_phil.csv"
        png_res = live_backend.result_export(
            model_id, "we.phil", str(png_path), fmt="png", unit="V"
        )
        csv_res = live_backend.result_export(
            model_id, "we.phil", str(csv_path), fmt="csv", unit="V"
        )
        assert png_res["ok"] is True and png_path.exists() and png_path.stat().st_size > 1000
        assert csv_res["ok"] is True and csv_path.exists() and csv_path.stat().st_size > 100

        compile(live_backend.get_model_script(model_id), "<live_pem1d>", "exec")
    finally:
        live_backend.model_close(model_id)


def test_live_2d_alkaline_water_electrolyzer(live_backend: LiveBackend) -> None:
    created = live_backend.model_create("LiveAlkalineWE2D", dim=2)
    assert created["ok"] is True
    model_id = created["data"]["model_id"]
    try:
        assert (
            live_backend.geom_add_primitive(
                model_id, "Rectangle", "r_h2", {"size": ["0.002", "0.02"], "pos": ["0", "0"]}
            )["ok"]
            is True
        )
        assert (
            live_backend.geom_add_primitive(
                model_id, "Rectangle", "r_sep", {"size": ["0.0005", "0.02"], "pos": ["0.002", "0"]}
            )["ok"]
            is True
        )
        assert (
            live_backend.geom_add_primitive(
                model_id, "Rectangle", "r_o2", {"size": ["0.002", "0.02"], "pos": ["0.0025", "0"]}
            )["ok"]
            is True
        )
        built = live_backend.geom_build(model_id)
        assert built["ok"] is True, built
        assert built["data"]["entities"]["domains"] == 3
        doms = built["data"]["domains"]
        dom_h2 = next(d["id"] for d in doms if "x_min_domain" in d["labels"])
        dom_sep = next(d["id"] for d in doms if "x_interior_domain" in d["labels"])
        dom_o2 = next(d["id"] for d in doms if "x_max_domain" in d["labels"])
        bnds = built["data"]["boundaries"]
        bnd_cat = next(b["id"] for b in bnds if "x_min" in b["labels"])
        bnd_ano = next(b["id"] for b in bnds if "x_max" in b["labels"])

        assert (
            live_backend.material_define(
                model_id, "mat_koh", "KOH 30wt%", {}, preset="koh_30wt"
            )["ok"]
            is True
        )
        assert (
            live_backend.physics_add(
                model_id,
                "we",
                "WaterElectrolyzer",
                properties={
                    "DefaultElectrodeReactionSettings": {
                        "ChargeCarryingIon": "Hydroxide",
                        "Phase": "Liquid",
                    },
                    "H2GasMixture": {"H2O_l": "1"},
                    "O2GasMixture": {"H2O_l": "1"},
                },
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "we",
                "icph1",
                "ElectrolytePhase",
                2,
                {"minput_temperature": "333.15 [K]"},
                mode="update",
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "we",
                "h2gec1",
                "H2GasElectrolyteCompartment",
                2,
                {},
                selection_mode="entities",
                entities=[dom_h2],
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "we",
                "sep1",
                "Separator",
                2,
                {"epsl": "0.5"},
                selection_mode="entities",
                entities=[dom_sep],
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "we",
                "o2gec1",
                "O2GasElectrolyteCompartment",
                2,
                {},
                selection_mode="entities",
                entities=[dom_o2],
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "we",
                "h2es1",
                "H2ElectrodeSurface",
                1,
                {"phisext0": "0 [V]"},
                selection_mode="entities",
                entities=[bnd_cat],
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "we",
                "h2er1",
                "H2ElectrodeReaction",
                1,
                {"i0_ref": "10 [A/m^2]"},
                parent_feature="h2es1",
                mode="update",
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "we",
                "o2es1",
                "O2ElectrodeSurface",
                1,
                {"phisext0": "1.8 [V]"},
                selection_mode="entities",
                entities=[bnd_ano],
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "we",
                "o2er1",
                "O2ElectrodeReaction",
                1,
                {"i0_ref": "1e-2 [A/m^2]"},
                parent_feature="o2es1",
                mode="update",
            )["ok"]
            is True
        )

        mesh = live_backend.mesh_build(model_id, preset="normal")
        assert mesh["ok"] is True, mesh
        blocking, _warnings = run_preflight(live_backend.get_model_tree(model_id))
        assert blocking == []

        solved = live_backend.study_solve(
            model_id,
            study_tag="std1",
            steps=[
                {"tag": "cdi", "type": "CurrentDistributionInitialization", "params": {}},
                {"tag": "stat", "type": "Stationary", "params": {}},
            ],
        )
        assert solved["ok"] is True, solved

        ev_phil = live_backend.field_evaluate(model_id, "we.phil", unit="V", stats_only=True)
        assert ev_phil["ok"] is True, ev_phil
        dphi_alk = float(ev_phil["data"]["stats"]["max"]) - float(ev_phil["data"]["stats"]["min"])
        assert 0.0 < dphi_alk < (1.8 - 1.0)

        avg_ano = live_backend.field_integrate(
            model_id,
            "we.itot",
            operation="average",
            entity_dim=1,
            unit="A/m^2",
            selection_mode="entities",
            entities=[bnd_ano],
        )
        avg_cat = live_backend.field_integrate(
            model_id,
            "we.itot",
            operation="average",
            entity_dim=1,
            unit="A/m^2",
            selection_mode="entities",
            entities=[bnd_cat],
        )
        int_ano = live_backend.field_integrate(
            model_id,
            "we.itot",
            operation="integral",
            entity_dim=1,
            selection_mode="entities",
            entities=[bnd_ano],
        )
        assert avg_ano["ok"] is True and avg_cat["ok"] is True and int_ano["ok"] is True
        j_ano = abs(float(avg_ano["data"]["value"]))
        j_cat = abs(float(avg_cat["data"]["value"]))
        assert j_ano > 10.0
        assert abs(j_ano - j_cat) / j_ano < 0.02
        assert abs(abs(float(int_ano["data"]["value"])) / 0.02 - j_ano) / j_ano < 0.02

        compile(live_backend.get_model_script(model_id), "<live_alkaline2d>", "exec")
    finally:
        live_backend.model_close(model_id)


def test_live_2d_electrolyzer_secondary_current_and_heating(
    live_backend: LiveBackend,
) -> None:
    created = live_backend.model_create("LiveSCDThermal2D", dim=2)
    assert created["ok"] is True
    model_id = created["data"]["model_id"]
    try:
        assert (
            live_backend.geom_add_primitive(
                model_id, "Rectangle", "r1", {"size": ["0.002", "0.01"], "pos": ["0", "0"]}
            )["ok"]
            is True
        )
        built = live_backend.geom_build(model_id)
        assert built["ok"] is True
        bnds = built["data"]["boundaries"]
        bnd_cat = next(b["id"] for b in bnds if "x_min" in b["labels"])
        bnd_ano = next(b["id"] for b in bnds if "x_max" in b["labels"])
        bnd_bot = next(b["id"] for b in bnds if "y_min" in b["labels"])
        bnd_top = next(b["id"] for b in bnds if "y_max" in b["labels"])

        assert (
            live_backend.material_define(
                model_id, "mat1", "Nafion 117", {}, preset="nafion_117"
            )["ok"]
            is True
        )
        assert live_backend.physics_add(model_id, "cd", "SecondaryCurrentDistribution")["ok"] is True

        assert (
            live_backend.boundary_add(
                model_id,
                "cd",
                "es_cat",
                "ElectrodeSurface",
                1,
                {"phisext0": "0 [V]"},
                selection_mode="entities",
                entities=[bnd_cat],
            )["ok"]
            is True
        )
        er_cat = live_backend.boundary_add(
            model_id,
            "cd",
            "er1",
            "ElectrodeReaction",
            1,
            {
                "Eeq": "0 [V]",
                "ElectrodeKinetics": "ButlerVolmer",
                "i0": "10 [A/m^2]",
                "alpha_a": "0.5",
                "alpha_c": "0.5",
            },
            parent_feature="es_cat",
            mode="update",
        )
        assert er_cat["ok"] is True, er_cat
        assert er_cat["data"]["boundary"]["properties"]["alphaa"] == "0.5"
        assert any("alpha_a" in w for w in er_cat["warnings"])

        assert (
            live_backend.boundary_add(
                model_id,
                "cd",
                "es_ano",
                "ElectrodeSurface",
                1,
                {"phisext0": "1.8 [V]"},
                selection_mode="entities",
                entities=[bnd_ano],
            )["ok"]
            is True
        )
        assert (
            live_backend.boundary_add(
                model_id,
                "cd",
                "er1",
                "ElectrodeReaction",
                1,
                {
                    "Eeq": "1.23 [V]",
                    "ElectrodeKinetics": "ButlerVolmer",
                    "i0": "1e-2 [A/m^2]",
                    "alpha_a": "0.5",
                    "alpha_c": "0.5",
                },
                parent_feature="es_ano",
                mode="update",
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
                1,
                {"T0": "333.15 [K]"},
                selection_mode="entities",
                entities=[bnd_bot, bnd_top],
            )["ok"]
            is True
        )
        assert (
            live_backend.multiphysics_add(model_id, "ech1", "ElectrochemicalHeating")["ok"]
            is True
        )

        mesh = live_backend.mesh_build(model_id, preset="normal")
        assert mesh["ok"] is True, mesh
        blocking, _warnings = run_preflight(live_backend.get_model_tree(model_id))
        assert blocking == []

        solved = live_backend.study_solve(
            model_id,
            study_tag="std1",
            steps=[
                {"tag": "cdi", "type": "CurrentDistributionInitialization", "params": {}},
                {"tag": "stat", "type": "Stationary", "params": {}},
            ],
        )
        assert solved["ok"] is True, solved

        avg_j = live_backend.field_integrate(
            model_id,
            "cd.itot",
            operation="average",
            entity_dim=1,
            unit="A/m^2",
            selection_mode="entities",
            entities=[bnd_ano],
        )
        int_j = live_backend.field_integrate(
            model_id,
            "cd.itot",
            operation="integral",
            entity_dim=1,
            selection_mode="entities",
            entities=[bnd_ano],
        )
        assert avg_j["ok"] is True and int_j["ok"] is True
        j_val = abs(float(avg_j["data"]["value"]))
        assert j_val > 10.0

        ev_phil = live_backend.field_evaluate(model_id, "phil", unit="V", stats_only=True)
        assert ev_phil["ok"] is True, ev_phil
        dphi = float(ev_phil["data"]["stats"]["max"]) - float(ev_phil["data"]["stats"]["min"])
        expected_ohm = j_val * 0.002 / 10.0
        assert abs(dphi - expected_ohm) / expected_ohm < 0.05

        ev_t = live_backend.field_evaluate(model_id, "T", unit="K", stats_only=True)
        assert ev_t["ok"] is True, ev_t
        assert ev_t["data"]["stats"]["max"] > 333.15

        compile(live_backend.get_model_script(model_id), "<live_scd_thermal>", "exec")
    finally:
        live_backend.model_close(model_id)


def test_live_electrolyzer_build_and_auxiliary_sweep_analyze(
    live_backend: LiveBackend, tmp_path: Path
) -> None:
    from comsol_mcp.electrolyzer import analyze_electrolyzer, build_electrolyzer

    for topo, voltages in [
        ("pem_1d", [1.50, 1.75, 2.00]),
        ("alkaline_2d", [1.50, 1.80, 2.00]),
        ("scd_thermal_2d", [1.50, 1.80, 2.00]),
        ("rib_channel_2d", [1.50, 1.75, 2.00]),
        ("rib_channel_3d", [1.50, 1.75, 2.00]),
    ]:
        built = build_electrolyzer(live_backend, topo, name=f"LiveAuto_{topo}")
        assert built["ok"] is True, built
        mid = str(built["data"]["model_id"])
        try:
            out_dir = tmp_path / topo
            analyzed = analyze_electrolyzer(
                live_backend,
                mid,
                voltages=voltages,
                output_dir=str(out_dir),
                workspace_dir=live_backend.config.workspace_dir,
            )
            assert analyzed["ok"] is True, analyzed
            data = analyzed["data"]
            pts = data["points"]
            assert len(pts) == len(voltages)
            assert pts[-1]["current_density_A_m2"] > pts[0]["current_density_A_m2"] > 0.0
            assert pts[-1]["current_density_A_m2"] > 10.0

            checks = data["conservation_checks"]
            assert checks["passed"] is True, checks
            if checks["max_charge_balance_rel_error"] is not None:
                assert checks["max_charge_balance_rel_error"] < 0.01
            if checks["max_energy_balance_rel_error"] is not None:
                assert checks["max_energy_balance_rel_error"] < 0.01

            artifacts = data["artifacts"]
            for key in ("polarization_csv", "polarization_png", "dashboard_png", "reproduce_script"):
                assert Path(artifacts[key]["path"]).exists()
            compile(Path(artifacts["reproduce_script"]["path"]).read_text(encoding="utf-8"), topo, "exec")
        finally:
            live_backend.model_close(mid)


def test_live_air_cathode_build_and_analyze(
    live_backend: LiveBackend, tmp_path: Path
) -> None:
    from comsol_mcp.air_battery import analyze_air_cathode, build_air_cathode

    for topo, voltages in [
        ("air_cathode_1d", [1.30, 1.05, 0.85, 0.55]),
        ("air_cathode_2d", [1.30, 1.00, 0.70]),
        ("air_cathode_3d", [1.30, 1.00, 0.70]),
    ]:
        built = build_air_cathode(live_backend, topo, name=f"LiveAir_{topo}")
        assert built["ok"] is True, built
        mid = str(built["data"]["model_id"])
        try:
            out_dir = tmp_path / topo
            analyzed = analyze_air_cathode(
                live_backend,
                mid,
                voltages=voltages,
                output_dir=str(out_dir),
                workspace_dir=live_backend.config.workspace_dir,
            )
            assert analyzed["ok"] is True, analyzed
            data = analyzed["data"]
            pts = data["points"]
            assert len(pts) == len(voltages)
            assert pts[-1]["current_density_A_m2"] > pts[0]["current_density_A_m2"] > 0.0

            checks = data["conservation_checks"]
            assert checks["passed"] is True, checks
            assert checks["max_o2_mass_balance_rel_error"] < 2e-3
            if checks["max_charge_balance_rel_error"] is not None:
                assert checks["max_charge_balance_rel_error"] < 1e-3
            if checks["max_c_o2_abs_error_mol_m3"] is not None:
                assert checks["max_c_o2_abs_error_mol_m3"] < 1e-4

            artifacts = data["artifacts"]
            for key in ("polarization_csv", "polarization_png", "dashboard_png", "reproduce_script"):
                assert Path(artifacts[key]["path"]).exists()
            compile(Path(artifacts["reproduce_script"]["path"]).read_text(encoding="utf-8"), topo, "exec")
        finally:
            live_backend.model_close(mid)


def test_live_electrostatic_force_parallel_plate_and_pull_in(
    live_backend: LiveBackend, tmp_path: Path
) -> None:
    from comsol_mcp.electrostatic_force import (
        analyze_electrostatic_force,
        build_electrostatic_force,
    )

    b_pp = build_electrostatic_force(
        live_backend, "es_parallel_plate_3d", spec={"sweep_layers": 2}
    )
    assert b_pp["ok"] is True, b_pp
    mid_pp = str(b_pp["data"]["model_id"])
    try:
        a_pp = analyze_electrostatic_force(
            live_backend, mid_pp, sweep_values=[5.0, 10.0], output_dir=str(tmp_path / "pp")
        )
        assert a_pp["ok"] is True, a_pp
        chk = a_pp["data"]["verification_checks"]
        assert chk["passed"] is True and chk["max_fc_rel_error"] < 1e-6
        assert chk["max_dntz_rel_error"] < 1e-6 and chk["max_untz_silent_trap_N"] == 0.0
    finally:
        live_backend.model_close(mid_pp)

    b_pi = build_electrostatic_force(
        live_backend,
        "es_pull_in_2d",
        spec={"pull_in_mode": "displacement_controlled", "include_moving_mesh": True},
    )
    assert b_pi["ok"] is True, b_pi
    mid_pi = str(b_pi["data"]["model_id"])
    try:
        a_pi = analyze_electrostatic_force(
            live_backend,
            mid_pi,
            sweep_values=[-0.30, -0.35, -0.37, -0.40, -0.45],
            output_dir=str(tmp_path / "pull_in"),
        )
        assert a_pi["ok"] is True, a_pi
        chk2 = a_pi["data"]["verification_checks"]
        assert chk2["passed"] is True and chk2["fold_bifurcation_captured"] is True
        assert abs(chk2["pull_in_voltage_V"] - 63.4868) / 63.4868 < 0.005
    finally:
        live_backend.model_close(mid_pi)


def test_live_electromagnetics_parallel_wires_and_induction_heating(
    live_backend: LiveBackend, tmp_path: Path
) -> None:
    from comsol_mcp.electromagnetics import analyze_electromagnetics, build_electromagnetics

    b_w = build_electromagnetics(live_backend, topology="em_parallel_wires_2d")
    assert b_w["ok"] is True, b_w
    mid_w = str(b_w["data"]["model_id"])
    try:
        a_w = analyze_electromagnetics(
            live_backend,
            model_id=mid_w,
            sweep_values=[25.0, 50.0],
            output_dir=str(tmp_path / "em_wires"),
            workspace_dir=live_backend.config.workspace_dir,
        )
        assert a_w["ok"] is True, a_w
        chk_w = a_w["data"]["verification_checks"]
        assert chk_w["passed"] is True and chk_w["max_force_rel_error"] < 0.02
        assert Path(a_w["data"]["artifacts"]["native_png"]).stat().st_size > 10_000
    finally:
        live_backend.model_close(mid_w)

    b_ih = build_electromagnetics(live_backend, topology="em_induction_heating_2daxi")
    assert b_ih["ok"] is True, b_ih
    mid_ih = str(b_ih["data"]["model_id"])
    try:
        a_ih = analyze_electromagnetics(
            live_backend,
            model_id=mid_ih,
            output_dir=str(tmp_path / "em_ih"),
            workspace_dir=live_backend.config.workspace_dir,
        )
        assert a_ih["ok"] is True, a_ih
        chk_ih = a_ih["data"]["verification_checks"]
        assert chk_ih["passed"] is True and chk_ih["energy_balance_rel_error"] < 0.01
        assert Path(a_ih["data"]["artifacts"]["native_temp_png"]).stat().st_size > 10_000
        assert Path(a_ih["data"]["artifacts"]["native_bfield_png"]).stat().st_size > 10_000
    finally:
        live_backend.model_close(mid_ih)


def test_live_lithium_dendrite_plating_and_native_png(
    live_backend: LiveBackend, tmp_path: Path
) -> None:
    from comsol_mcp.lithium_plating import analyze_lithium_plating, build_lithium_plating

    b_dc = build_lithium_plating(
        live_backend,
        topology="li_dendrite_growth_2d",
        spec={"plating_mode": "dc", "include_deformed_geometry": True, "plating_time_s": 600.0},
    )
    assert b_dc["ok"] is True, b_dc
    mid_dc = str(b_dc["data"]["model_id"])
    try:
        a_dc = analyze_lithium_plating(
            live_backend,
            model_id=mid_dc,
            plating_time_s=600.0,
            num_time_steps=5,
            output_dir=str(tmp_path / "li_dc"),
            workspace_dir=live_backend.config.workspace_dir,
        )
        assert a_dc["ok"] is True, a_dc
        chk_dc = a_dc["data"]["verification_checks"]
        assert chk_dc["passed"] is True and chk_dc["dy_tip_um"] > 0.0
        assert Path(a_dc["data"]["artifacts"]["native_png"]).stat().st_size > 10_000
    finally:
        live_backend.model_close(mid_dc)

    b_1d = build_lithium_plating(
        live_backend,
        topology="li_plating_1d_onset",
        spec={"separator_height_m": 100e-6, "avg_current_density_A_m2": 80.0, "plating_time_s": 40.0},
    )
    assert b_1d["ok"] is True, b_1d
    mid_1d = str(b_1d["data"]["model_id"])
    try:
        a_1d = analyze_lithium_plating(
            live_backend,
            model_id=mid_1d,
            plating_time_s=40.0,
            num_time_steps=8,
            output_dir=str(tmp_path / "li_1d"),
            workspace_dir=live_backend.config.workspace_dir,
        )
        assert a_1d["ok"] is True, a_1d
        chk_1d = a_1d["data"]["verification_checks"]
        assert chk_1d["passed"] is True and chk_1d["max_sand_rel_error"] < 0.05
        assert Path(a_1d["data"]["artifacts"]["native_png"]).stat().st_size > 10_000
    finally:
        live_backend.model_close(mid_1d)


def test_live_ultrasonic_ndt_pulse_echo_and_lamb(
    live_backend: LiveBackend, tmp_path: Path
) -> None:
    from comsol_mcp.ultrasonic_ndt import analyze_ultrasonic_ndt, build_ultrasonic_ndt

    b_pe = build_ultrasonic_ndt(
        live_backend,
        topology="ut_pulse_echo_2d",
        spec={
            "specimen_material": "carbon_steel",
            "specimen_width_m": 0.06,
            "specimen_height_m": 0.03,
            "center_frequency_Hz": 500e3,
            "include_defect": True,
            "defect_depth_m": 0.015,
            "num_time_steps": 40,
            "mesh_preset": "coarse",
        },
    )
    assert b_pe["ok"] is True, b_pe
    mid_pe = str(b_pe["data"]["model_id"])
    try:
        a_pe = analyze_ultrasonic_ndt(
            live_backend,
            model_id=mid_pe,
            output_dir=str(tmp_path / "ut_pe"),
            workspace_dir=live_backend.config.workspace_dir,
        )
        assert a_pe["ok"] is True, a_pe
        chk_pe = a_pe["data"]["verification_checks"]
        assert chk_pe["passed"] is True, chk_pe
        assert chk_pe["cp_rel_error"] < 0.01
        assert chk_pe["cs_rel_error"] < 0.01
        assert Path(a_pe["data"]["artifacts"]["native_png"]).stat().st_size > 10_000
    finally:
        live_backend.model_close(mid_pe)

    b_lb = build_ultrasonic_ndt(
        live_backend,
        topology="ut_lamb_dispersion_2d",
        spec={
            "specimen_material": "carbon_steel",
            "plate_thickness_m": 0.004,
            "plate_width_m": 0.020,
            "lamb_frequencies_Hz": [200e3],
            "num_modes": 12,
            "mesh_preset": "normal",
        },
    )
    assert b_lb["ok"] is True, b_lb
    mid_lb = str(b_lb["data"]["model_id"])
    try:
        a_lb = analyze_ultrasonic_ndt(
            live_backend,
            model_id=mid_lb,
            output_dir=str(tmp_path / "ut_lb"),
            workspace_dir=live_backend.config.workspace_dir,
        )
        assert a_lb["ok"] is True, a_lb
        chk_lb = a_lb["data"]["verification_checks"]
        assert chk_lb["passed"] is True, chk_lb
        assert Path(a_lb["data"]["artifacts"]["native_png"]).stat().st_size > 10_000
    finally:
        live_backend.model_close(mid_lb)
