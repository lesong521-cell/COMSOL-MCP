"""Offline unit tests for electrolyzer builders, auxiliary sweeps, guardrails, and evidence CSVs."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest
from pydantic import ValidationError

from comsol_mcp.backends.mock import MockBackend
from comsol_mcp.codegen import ScriptRecorder
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.electrolyzer import analyze_electrolyzer, build_electrolyzer
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.models import AuxiliarySweepSpec, ElectrolyzerSpec

ROOT = Path(__file__).resolve().parents[2]


def _read_csv(name: str) -> list[dict[str, str]]:
    with (ROOT / "docs" / "verification" / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def test_auxiliary_sweep_and_electrolyzer_schemas() -> None:
    sweep = AuxiliarySweepSpec(param="E_cell", values=[1.5, 1.7, 1.9], unit="V")
    assert sweep.continuation == "last"
    for bad in (
        {"param": "1bad", "values": [1.5]},
        {"param": "E_cell", "values": []},
        {"param": "E_cell", "values": [True]},
        {"param": "E_cell", "values": [float("nan")]},
        {"param": "E_cell", "values": [1.5], "extra": 1},
    ):
        with pytest.raises(ValidationError):
            AuxiliarySweepSpec.model_validate(bad)

    spec = ElectrolyzerSpec(cell_voltage_V=1.9, temperature_K=353.15, porosity=0.6)
    assert spec.porosity == 0.6
    for bad_spec in (
        {"cell_voltage_V": -1.0},
        {"temperature_K": 100.0},
        {"porosity": 1.5},
        {"unknown_field": 1},
    ):
        with pytest.raises(ValidationError):
            ElectrolyzerSpec.model_validate(bad_spec)


def test_script_recorder_auxiliary_sweep_single_and_multistep() -> None:
    rec = ScriptRecorder("SweepSingle", dim=2)
    rec.record_params({"E_cell": "1.6 [V]"})
    rec.record_study_solve(
        "std1",
        "Stationary",
        auxiliary_sweep={"param": "E_cell", "values": [1.5, 1.8], "unit": "V"},
    )
    single_code = rec.render()
    compile(single_code, "<sweep_single>", "exec")
    assert "step.set('useparam', 'on')" in single_code
    assert "step.set('pname', jpype.JArray(jpype.JString, 1)(['E_cell']))" in single_code
    assert "step.set('plistarr', jpype.JArray(jpype.JString, 1)(['1.5 1.8']))" in single_code
    assert "step.set('punit', jpype.JArray(jpype.JString, 1)(['V']))" in single_code
    assert "step.set('pcontinuationmode', 'last')" in single_code

    rec2 = ScriptRecorder("SweepMulti", dim=1)
    rec2.record_params({"E_cell": "1.6 [V]"})
    rec2.record_study_solve(
        "std1",
        "Stationary",
        steps=[
            {"tag": "cdi", "type": "CurrentDistributionInitialization", "params": {}},
            {"tag": "stat", "type": "Stationary", "params": {}},
        ],
        auxiliary_sweep={"param": "E_cell", "values": [1.5, 1.7, 1.9], "unit": "V"},
    )
    multi_code = rec2.render()
    compile(multi_code, "<sweep_multi>", "exec")
    assert "step_std1_stat.set('useparam', 'on')" in multi_code
    assert "step_std1_stat.set('plistarr', jpype.JArray(jpype.JString, 1)(['1.5 1.7 1.9']))" in multi_code


def test_mock_auxiliary_sweep_multiframe_and_subset_inspection() -> None:
    backend = MockBackend(ComsolMcpConfig(backend="mock"))
    mid = backend.model_create("AuxMock", dim=2)["data"]["model_id"]
    backend.param_set(mid, {"E_cell": "1.6 [V]"})
    backend.geom_add_primitive(mid, "Rectangle", "r1", {"size": ["0.002", "0.01"], "pos": ["0", "0"]})
    backend.geom_add_primitive(mid, "Rectangle", "r2", {"size": ["0.002", "0.01"], "pos": ["0.002", "0"]})
    backend.geom_build(mid)

    # Strict inspection rejects multiple faces on y_min without count/measure, allow_subset permits it
    assert not backend.boundary_inspect(mid, position="y_min")["ok"]
    sub = backend.boundary_inspect(mid, position="y_min", allow_subset=True)
    assert sub["ok"] and len(sub["data"]["matched_entities"]) == 2
    assert not backend.boundary_inspect(mid, allow_subset=True)["ok"]

    backend.material_define(mid, "mat1", "Nafion", {}, preset="nafion_117")
    backend.physics_add(mid, "cd", "SecondaryCurrentDistribution")
    backend.boundary_add(
        mid,
        "cd",
        "es_cat",
        "ElectrodeSurface",
        1,
        {"phisext0": "0 [V]"},
        selection_mode="entities",
        entities=[sub["data"]["matched_entities"][0]],
        inspection_id=sub["data"]["inspection_id"],
    )
    sub_top = backend.boundary_inspect(mid, position="y_max", allow_subset=True)
    assert sub_top["ok"]
    backend.boundary_add(
        mid,
        "cd",
        "es_ano",
        "ElectrodeSurface",
        1,
        {"phisext0": "E_cell"},
        selection_mode="entities",
        entities=[sub_top["data"]["matched_entities"][0]],
        inspection_id=sub_top["data"]["inspection_id"],
    )
    backend.mesh_build(mid, preset="normal")

    # Missing parameter in auxiliary_sweep is rejected
    bad = backend.study_solve(
        mid,
        auxiliary_sweep={"param": "NO_SUCH_PARAM", "values": [1.5, 1.8]},
    )
    assert not bad["ok"]

    solved = backend.study_solve(
        mid,
        steps=[
            {"tag": "cdi", "type": "CurrentDistributionInitialization"},
            {"tag": "stat", "type": "Stationary"},
        ],
        auxiliary_sweep={"param": "E_cell", "values": [1.5, 1.75, 2.0], "unit": "V"},
    )
    assert solved["ok"] and solved["data"]["num_solutions"] == 3

    ev = backend.field_evaluate(mid, "phil", unit="V", stats_only=True)
    assert ev["ok"]
    assert len(ev["data"]["frame_stats"]) == 3
    assert ev["data"]["frame_stats"][2]["max"] > ev["data"]["frame_stats"][0]["max"]

    f1 = backend.field_evaluate(mid, "phil", unit="V", stats_only=True, solution_index=1)
    assert f1["ok"] and f1["data"]["stats"]["max"] == pytest.approx(ev["data"]["frame_stats"][0]["max"])
    assert not backend.field_evaluate(mid, "phil", solution_index=4)["ok"]

    integ = backend.field_integrate(mid, "cd.itot", operation="average", entity_dim=1)
    assert integ["ok"] and len(integ["data"]["values"]) == 3
    assert integ["data"]["values"][2] > integ["data"]["values"][0]


def test_electrolyzer_preflight_warnings() -> None:
    tree_scd = {
        "component_tag": "comp1",
        "geometry": {"built": True},
        "params": {"T_op": "353.15 [K]"},
        "materials": [{"tag": "mat1", "properties": {"sigmal": "10 [S/m]"}}],
        "physics": [
            {
                "tag": "cd",
                "interface": "SecondaryCurrentDistribution",
                "boundaries": [
                    {"tag": "es_cat", "type": "ElectrodeSurface", "properties": {"phisext0": "0 [V]"}}
                ],
            }
        ],
        "multiphysics": [],
        "mesh": {"built": True},
        "studies": [{"study_tag": "std1"}],
    }
    blocking, warnings = run_preflight(tree_scd)
    assert blocking == []
    assert any("both cathode and anode" in w for w in warnings)
    assert any("293.15 K" in w for w in warnings)

    tree_we = {
        "component_tag": "comp1",
        "geometry": {"built": True},
        "params": {},
        "materials": [{"tag": "mat1", "properties": {"sigmal": "10 [S/m]"}}],
        "physics": [
            {
                "tag": "we",
                "interface": "WaterElectrolyzer",
                "boundaries": [
                    {"tag": "th2gde1", "type": "ThinH2GasDiffusionElectrode", "properties": {}}
                ],
            }
        ],
        "multiphysics": [],
        "mesh": {"built": True},
        "studies": [{"study_tag": "std1"}],
    }
    blocking_we, warnings_we = run_preflight(tree_we)
    assert blocking_we == []
    assert any("both H2 cathode and O2 anode" in w for w in warnings_we)
    assert any("ecph1" in w for w in warnings_we)


def test_electrolyzer_build_and_analyze_mock_all_topologies(tmp_path: Path) -> None:
    backend = MockBackend(ComsolMcpConfig(backend="mock", workspace_dir=tmp_path))
    assert not build_electrolyzer(backend, "unknown_topo")["ok"]
    assert not analyze_electrolyzer(backend, "missing_id")["ok"]

    for topo in ("pem_1d", "alkaline_2d", "scd_thermal_2d", "rib_channel_2d", "rib_channel_3d"):
        built = build_electrolyzer(backend, topo)
        assert built["ok"], built
        mid = built["data"]["model_id"]
        out_dir = tmp_path / topo
        analyzed = analyze_electrolyzer(
            backend,
            mid,
            voltages=[1.5, 1.75, 2.0],
            output_dir=str(out_dir),
            workspace_dir=tmp_path,
        )
        assert analyzed["ok"], analyzed
        assert analyzed["data"]["conservation_checks"]["passed"] is True
        assert (out_dir / "polarization_curve.csv").exists()
        assert (out_dir / "polarization_curve.png").exists()
        assert (out_dir / "electrolyzer_dashboard.png").exists()
        assert (out_dir / "reproduce_electrolyzer.py").exists()
        backend.model_close(mid)


def test_published_electrolyzer_live_verification_csvs() -> None:
    pem_rows = _read_csv("electrolyzer-pem1d.csv")
    assert len(pem_rows) == 7
    for row in pem_rows:
        assert row["backend"] == "live" and row["status"] == "PASS"
        assert float(row["ohmic_abs_error_V"]) < 1e-6

    alk_rows = _read_csv("electrolyzer-alkaline2d.csv")
    assert len(alk_rows) == 6
    for row in alk_rows:
        assert row["backend"] == "live" and row["status"] == "PASS"
        assert float(row["charge_balance_rel_error"]) < 1e-4

    scd_rows = _read_csv("electrolyzer-scd-thermal.csv")
    assert len(scd_rows) == 6
    for row in scd_rows:
        assert row["backend"] == "live" and row["status"] == "PASS"
        assert float(row["charge_balance_rel_error"]) < 1e-4
        assert float(row["energy_balance_rel_error"]) < 1e-4
        assert float(row["delta_T_K"]) > 0.0

    neg_rows = _read_csv("electrolyzer-scd-no-coupling.csv")
    assert len(neg_rows) == 3
    for row in neg_rows:
        assert row["status"] == "FAIL_AS_EXPECTED"
        assert float(row["delta_T_K"]) < 1e-6

    rib_rows = _read_csv("electrolyzer-rib-channel.csv")
    assert len(rib_rows) == 6
    for row in rib_rows:
        assert row["backend"] == "live" and row["status"] == "PASS"
        assert float(row["charge_balance_rel_error"]) < 1e-3
        assert float(row["energy_balance_rel_error"]) < 0.01
