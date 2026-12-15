"""Live COMSOL 6.4 tests for deep inspection, pure Java BatchBackend, open-edit-save-reload, and mphserver."""

from __future__ import annotations

import hashlib
import subprocess
import time
from pathlib import Path

import pytest

from comsol_mcp.backends.batch import BatchBackend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.hpc import discover_local_comsol_binaries
from comsol_mcp.mph_inspector import inspect_mph_file

pytestmark = pytest.mark.live_comsol


def _require_comsol_bins() -> dict[str, Path | None]:
    bins = discover_local_comsol_binaries()
    if not bins.get("comsolcompile") or not bins.get("comsolbatch"):
        pytest.skip("Local COMSOL compile/batch binaries unavailable.")
    return bins


def _build_joule_heating_model(
    backend: BatchBackend,
    *,
    name: str,
    voltage: str,
    sigma: str = "1000 [S/m]",
    k: str = "10 [W/(m*K)]",
) -> str:
    mid = backend.model_create(name, dim=3)["data"]["model_id"]
    assert (
        backend.param_set(
            mid,
            {
                "L": "0.1 [m]",
                "w": "0.02 [m]",
                "Vapp": voltage,
                "Tend": "300 [K]",
                "sigma0": sigma,
                "k0": k,
            },
        )["ok"]
        is True
    )
    assert (
        backend.geom_add_primitive(mid, "Block", "bar", {"size": ["L", "w", "w"]})["ok"]
        is True
    )
    built = backend.geom_build(mid)
    assert built["ok"] is True, built
    insp = backend.boundary_inspect(mid)
    assert insp["ok"] is True, insp
    token = insp["data"]["inspection_id"]
    bnds = built["data"]["boundaries"]
    x_min_id = next(b["id"] for b in bnds if "x_min" in b["labels"])
    x_max_id = next(b["id"] for b in bnds if "x_max" in b["labels"])

    assert (
        backend.material_define(
            mid,
            "mat1",
            "JouleBar",
            {
                "electricconductivity": "sigma0",
                "relativepermittivity": "1",
                "thermalconductivity": "k0",
                "density": "1000 [kg/m^3]",
                "heatcapacity": "1000 [J/(kg*K)]",
            },
        )["ok"]
        is True
    )
    assert backend.physics_add(mid, "ec", "ElectricCurrents")["ok"] is True
    assert (
        backend.boundary_add(
            mid,
            "ec",
            "gnd1",
            "Ground",
            2,
            {},
            selection_mode="entities",
            entities=[x_min_id],
            inspection_id=token,
        )["ok"]
        is True
    )
    assert (
        backend.boundary_add(
            mid,
            "ec",
            "pot1",
            "ElectricPotential",
            2,
            {"V0": "Vapp"},
            selection_mode="entities",
            entities=[x_max_id],
            inspection_id=token,
        )["ok"]
        is True
    )
    assert backend.physics_add(mid, "ht", "HeatTransfer")["ok"] is True
    assert (
        backend.boundary_add(
            mid,
            "ht",
            "t_left",
            "TemperatureBoundary",
            2,
            {"T0": "Tend"},
            selection_mode="entities",
            entities=[x_min_id],
            inspection_id=token,
        )["ok"]
        is True
    )
    assert (
        backend.boundary_add(
            mid,
            "ht",
            "t_right",
            "TemperatureBoundary",
            2,
            {"T0": "Tend"},
            selection_mode="entities",
            entities=[x_max_id],
            inspection_id=token,
        )["ok"]
        is True
    )
    mp = backend.multiphysics_add(
        mid, "emh1", "JouleHeating", options={"ec_tag": "ec", "heat_tag": "ht"}
    )
    assert mp["ok"] is True, mp
    mesh = backend.mesh_build(mid, preset="fine")
    assert mesh["ok"] is True, mesh
    blocking, _warnings = run_preflight(backend.get_model_tree(mid))
    assert blocking == []
    return str(mid)


def test_live_deep_offline_inspect_real_comsol64_mph() -> None:
    bins = _require_comsol_bins()
    root = bins["root"]
    assert root is not None
    sample = root / "applications" / "ACDC_Module" / "Devices,_Capacitive" / "capacitive_position_sensor.mph"
    if not sample.is_file():
        pytest.skip(f"Tutorial model not present: {sample}")

    report = inspect_mph_file(str(sample))
    assert report["ok"] is True
    disc = report["data"]["discovered"]
    assert "L" in disc["parameters"]
    assert len(disc["materials"]) >= 2
    assert any(m["name"] == "Copper" for m in disc["materials"])
    es = next(p for p in disc["physics_details"] if p["tag"] == "es")
    ex_ops = {e["op"] for e in es["excitations"]}
    assert "Terminal" in ex_ops
    assert "Ground" in ex_ops


def test_live_batch_backend_joule_heating_and_exports(tmp_path: Path) -> None:
    _require_comsol_bins()
    cfg = ComsolMcpConfig(
        backend="batch",
        batch_transport="local",
        cores=4,
        workspace_dir=tmp_path,
        batch_workdir=tmp_path / "jobs",
    )
    backend = BatchBackend(cfg)
    try:
        doc = backend.doctor(check_live=True)
        assert doc["ok"] is True and doc["data"]["live_connected"] is True

        mid = _build_joule_heating_model(backend, name="BatchJoule2V", voltage="2 [V]")
        solved = backend.study_solve(
            mid,
            study_tag="std1",
            study_type="Stationary",
            step_params={"usestol": "on", "stol": "1e-6"},
        )
        assert solved["ok"] is True, solved
        assert solved["data"]["reload_verified"] is True

        ev = backend.field_evaluate(mid, "T", unit="K", points=[[0.05, 0.01, 0.01]])
        assert ev["ok"] is True, ev
        t_center_rise = float(ev["data"]["probes"][0]["value"]) - 300.0
        assert abs(t_center_rise - 50.0) / 50.0 < 0.005

        integ = backend.field_integrate(mid, "ec.Qh", operation="integral", entity_dim=3, unit="W")
        assert integ["ok"] is True, integ
        assert abs(float(integ["data"]["value"]) - 16.0) / 16.0 < 0.005

        csv_path = tmp_path / "batch_joule.csv"
        png_path = tmp_path / "batch_joule.png"
        java_path = tmp_path / "BatchJoule2V.java"
        assert backend.result_export(mid, "T", str(csv_path), fmt="csv", unit="K")["ok"] is True
        assert (
            backend.result_export(
                mid, "T", str(png_path), fmt="png", unit="K", slice_axis="z", slice_value=0.01
            )["ok"]
            is True
        )
        assert backend.model_export_java(mid, str(java_path))["ok"] is True
        assert csv_path.stat().st_size > 1000
        assert png_path.stat().st_size > 1000
        assert "ElectromagneticHeating" in java_path.read_text(encoding="utf-8")
    finally:
        backend.shutdown()


def test_live_batch_open_edit_material_excitation_save_reload(tmp_path: Path) -> None:
    _require_comsol_bins()
    cfg = ComsolMcpConfig(
        backend="batch",
        batch_transport="local",
        cores=4,
        workspace_dir=tmp_path,
        batch_workdir=tmp_path / "jobs",
    )
    backend = BatchBackend(cfg)
    try:
        mid = _build_joule_heating_model(
            backend, name="Baseline1V", voltage="1 [V]", sigma="500 [S/m]", k="10 [W/(m*K)]"
        )
        assert backend.study_solve(mid, study_tag="std1", study_type="Stationary")["ok"] is True
        base_ev = backend.field_evaluate(mid, "T", unit="K", points=[[0.05, 0.01, 0.01]])
        assert base_ev["ok"] is True
        base_rise = float(base_ev["data"]["probes"][0]["value"]) - 300.0
        assert abs(base_rise - 6.25) / 6.25 < 0.01

        base_mph = tmp_path / "baseline_1v.mph"
        assert backend.model_save(mid, str(base_mph))["ok"] is True
        base_sha = hashlib.sha256(base_mph.read_bytes()).hexdigest()
        backend.model_close(mid)

        # Fresh session opens baseline_1v.mph, adds a new material and updates excitation, saves to NEW mph
        backend2 = BatchBackend(cfg)
        opened = backend2.model_open(str(base_mph))
        assert opened["ok"] is True, opened
        mid2 = opened["data"]["model_id"]
        assert opened["data"]["source_sha256"] == base_sha

        assert backend2.param_set(mid2, {"Vapp": "2 [V]"})["ok"] is True
        # Add new material mat_new replacing domain material properties
        assert (
            backend2.material_define(
                mid2,
                "mat_new",
                "UpgradedConductor",
                {
                    "electricconductivity": "1000 [S/m]",
                    "relativepermittivity": "1",
                    "thermalconductivity": "10 [W/(m*K)]",
                    "density": "1000 [kg/m^3]",
                    "heatcapacity": "1000 [J/(kg*K)]",
                },
                selection_mode="all",
            )["ok"]
            is True
        )
        # Update electric potential excitation on pot1 to 2 [V] directly (mode="update")
        assert (
            backend2.boundary_add(
                mid2,
                "ec",
                "pot1",
                "ElectricPotential",
                2,
                {"V0": "2 [V]"},
                mode="update",
            )["ok"]
            is True
        )
        assert backend2.geom_build(mid2)["ok"] is True
        assert backend2.mesh_build(mid2, preset="fine")["ok"] is True
        assert (
            backend2.study_solve(
                mid2,
                study_tag="std1",
                study_type="Stationary",
                step_params={"usestol": "on", "stol": "1e-6"},
            )["ok"]
            is True
        )
        edited_mph = tmp_path / "edited_2v.mph"
        saved = backend2.model_save(mid2, str(edited_mph))
        assert saved["ok"] is True, saved
        assert saved["data"]["reload_verified"] is True
        assert saved["data"]["source_unchanged"] is True
        assert hashlib.sha256(base_mph.read_bytes()).hexdigest() == base_sha

        # Reopen edited_2v.mph in a third clean BatchBackend and verify persisted field + power
        backend3 = BatchBackend(cfg)
        reopened = backend3.model_open(str(edited_mph))
        assert reopened["ok"] is True
        mid3 = reopened["data"]["model_id"]
        ev3 = backend3.field_evaluate(mid3, "T", unit="K", points=[[0.05, 0.01, 0.01]])
        assert ev3["ok"] is True, ev3
        rise3 = float(ev3["data"]["probes"][0]["value"]) - 300.0
        assert abs(rise3 - 50.0) / 50.0 < 0.005
        integ3 = backend3.field_integrate(mid3, "ec.Qh", operation="integral", entity_dim=3, unit="W")
        assert integ3["ok"] is True
        assert abs(float(integ3["data"]["value"]) - 16.0) / 16.0 < 0.005

        # Multi-solve checkpoint reuse + BatchPost coalesced post-processing
        assert backend2.param_set(mid2, {"Vapp": "1 [V]"})["ok"] is True
        assert (
            backend2.boundary_add(
                mid2, "ec", "pot1", "ElectricPotential", 2, {"V0": "1 [V]"}, mode="update"
            )["ok"]
            is True
        )
        assert backend2.geom_build(mid2)["ok"] is True
        assert backend2.mesh_build(mid2, preset="fine")["ok"] is True
        assert backend2.study_solve(mid2, study_tag="std1", study_type="Stationary")["ok"] is True
        pre = backend2.prefetch_postprocess(
            mid2,
            evaluations=[{"expr": "T", "unit": "K"}, {"expr": "V", "unit": "V"}],
            integrations=[
                {"expr": "ec.Qh", "operation": "integral", "entity_dim": 3, "unit": "W"},
                {"expr": "T", "operation": "average", "entity_dim": 3, "unit": "K"},
            ],
        )
        assert pre["ok"] is True, pre
        ev_re2 = backend2.field_evaluate(mid2, "T", unit="K", points=[[0.05, 0.01, 0.01]])
        assert ev_re2["ok"] is True
        rise_1v = float(ev_re2["data"]["probes"][0]["value"]) - 300.0
        assert abs(rise_1v - 12.5) / 12.5 < 0.005
    finally:
        backend.shutdown()


def test_live_headless_mphserver_empty_prefsdir_and_connect(tmp_path: Path) -> None:
    bins = _require_comsol_bins()
    srv_bin = bins.get("comsolmphserver")
    if srv_bin is None:
        pytest.skip("comsolmphserver binary unavailable.")

    prefs_dir = tmp_path / "empty_srv_prefs"
    prefs_dir.mkdir(parents=True, exist_ok=True)
    portfile = tmp_path / "srv.port"
    srv_out = tmp_path / "srv.out"
    srv_err = tmp_path / "srv.err"

    proc = subprocess.Popen(
        [
            str(srv_bin),
            "-silent",
            "-login",
            "auto",
            "-port",
            "0",
            "-portfile",
            str(portfile),
            "-multi",
            "on",
            "-autosave",
            "off",
            "-np",
            "2",
            "-prefsdir",
            str(prefs_dir),
        ],
        stdout=srv_out.open("w", encoding="utf-8"),
        stderr=srv_err.open("w", encoding="utf-8"),
        shell=False,
    )
    try:
        for _ in range(40):
            if portfile.is_file() and portfile.read_text(encoding="utf-8").strip():
                break
            if proc.poll() is not None:
                pytest.fail(f"mphserver exited early with code {proc.returncode}")
            time.sleep(0.5)
        assert portfile.is_file() and int(portfile.read_text(encoding="utf-8").strip()) > 0
        assert (prefs_dir / "login.properties").is_file()

        cfg = ComsolMcpConfig(
            backend="batch",
            batch_transport="local",
            java_exec_mode="client-server",
            comsol_host="127.0.0.1",
            comsol_portfile=portfile,
            local_comsol_prefsdir=prefs_dir,
            workspace_dir=tmp_path,
            batch_workdir=tmp_path / "cs_jobs",
        )
        cs_backend = BatchBackend(cfg)
        doc = cs_backend.doctor(check_live=True)
        assert doc["ok"] is True

        mid = _build_joule_heating_model(cs_backend, name="ClientServerJoule", voltage="2 [V]")
        assert cs_backend.study_solve(mid, study_tag="std1", study_type="Stationary")["ok"] is True
        out_mph = tmp_path / "cs_saved.mph"
        saved = cs_backend.model_save(mid, str(out_mph))
        assert saved["ok"] is True and saved["data"]["reload_verified"] is True

        ev = cs_backend.field_evaluate(mid, "T", unit="K", points=[[0.05, 0.01, 0.01]])
        assert ev["ok"] is True
        rise = float(ev["data"]["probes"][0]["value"]) - 300.0
        assert abs(rise - 50.0) / 50.0 < 0.005
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
