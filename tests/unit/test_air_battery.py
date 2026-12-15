"""Offline unit tests for air-battery cathode mass transport, guardrails, and live CSVs."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest
from pydantic import ValidationError

from comsol_mcp.air_battery import (
    analyze_air_cathode,
    build_air_cathode,
    solve_air_cathode_1d_analytical,
)
from comsol_mcp.backends.mock import MockBackend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.guardrails.registry import (
    get_material_preset,
    normalize_feature_properties,
    validate_boundary_tag,
    validate_physics_tag,
)
from comsol_mcp.models import AirCathodeSpec

ROOT = Path(__file__).resolve().parents[2]


def _read_csv(name: str) -> list[dict[str, str]]:
    with (ROOT / "docs" / "verification" / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def test_air_cathode_spec_and_analytical_limiting_current() -> None:
    spec = AirCathodeSpec()
    assert spec.concentration_coupling is True
    for bad in (
        {"cell_voltage_V": -0.5},
        {"temperature_K": 100.0},
        {"o2_diffusivity_m2_s": 0.0},
        {"unknown_field": 1},
    ):
        with pytest.raises(ValidationError):
            AirCathodeSpec.model_validate(bad)

    sol_hi = solve_air_cathode_1d_analytical(1.30)
    sol_lo = solve_air_cathode_1d_analytical(0.55)
    assert sol_lo["j_A_m2"] > sol_hi["j_A_m2"] > 0.0
    assert sol_lo["j_A_m2"] < sol_lo["j_lim_A_m2"]
    assert 0.0 < sol_lo["c_cat_mol_m3"] < 0.05

    sol_uncoupled = solve_air_cathode_1d_analytical(0.85, concentration_coupling=False)
    assert sol_uncoupled["j_A_m2"] > sol_uncoupled["j_lim_A_m2"]


def test_mass_transport_guardrails_and_preflight() -> None:
    for raw, expected in [
        ("tds", "DilutedSpecies"),
        ("TransportOfDilutedSpecies", "DilutedSpecies"),
        ("TransportOfConcentratedSpecies", "ConcentratedSpecies"),
        ("BrinkmanEquations", "Brinkman"),
        ("darcys_law", "DarcysLaw"),
        ("fuel_cell", "HydrogenFuelCell"),
    ]:
        resolved, _, errs = validate_physics_tag(raw)
        assert resolved == expected and not errs

    assert validate_boundary_tag("DilutedSpecies", "flux")[0] == "FluxBoundary"
    assert validate_boundary_tag("DilutedSpecies", "transportproperties")[0] == "Fluid"
    assert get_material_preset("carbon_gdl") is not None

    norm_tds, w_tds = normalize_feature_properties(
        "DilutedSpecies",
        "Fluid",
        {"D_c": "3.5e-7 [m^2/s]"},
    )
    assert norm_tds["D_c_mat"] == "userdef"
    assert norm_tds["D_c"] == [
        "3.5e-7 [m^2/s]", "0", "0",
        "0", "3.5e-7 [m^2/s]", "0",
        "0", "0", "3.5e-7 [m^2/s]",
    ]
    assert len(w_tds) == 2

    norm_conc, w_conc = normalize_feature_properties(
        "DilutedSpecies",
        "Concentration",
        {"species": [True], "c0": "c_air"},
    )
    assert norm_conc["species"] == ["1"]
    assert norm_conc["c0"] == ["c_air"]
    assert len(w_conc) == 2

    norm_orr, w_orr = normalize_feature_properties(
        "SecondaryCurrentDistribution",
        "ElectrodeSurface",
        {
            "er1.ElectrodeKinetics": "ConcentrationDependent",
            "er1.C_O": "c/c_air",
            "er1.C_R": "1",
        },
    )
    assert norm_orr["er1.ElectrodeKinetics"] == "ConcentrationDependentKinetics"
    assert norm_orr["er1.CO"] == "c/c_air"
    assert norm_orr["er1.CR"] == "1"
    assert len(w_orr) == 3

    tree_tds = {
        "component_tag": "comp1",
        "geometry": {"built": True},
        "params": {},
        "materials": [],
        "physics": [
            {
                "tag": "tds",
                "interface": "DilutedSpecies",
                "boundaries": [{"tag": "cdm1", "type": "Fluid", "properties": {"D_c": ["D_eff"]}}],
            }
        ],
        "multiphysics": [],
        "mesh": {"built": True},
        "studies": [{"study_tag": "std1"}],
    }
    blocking, pre_warns = run_preflight(tree_tds)
    assert blocking == []
    assert any("Concentration or Inflow" in w for w in pre_warns)


def test_air_cathode_build_and_analyze_mock(tmp_path: Path) -> None:
    backend = MockBackend(ComsolMcpConfig(backend="mock", workspace_dir=tmp_path))
    assert not build_air_cathode(backend, "unknown_air_topo")["ok"]
    assert not analyze_air_cathode(backend, "missing_id")["ok"]

    for topo, vs in [
        ("air_cathode_1d", [1.30, 1.05, 0.85, 0.55]),
        ("air_cathode_2d", [1.30, 1.00, 0.70]),
        ("air_cathode_3d", [1.30, 1.00, 0.70]),
    ]:
        built = build_air_cathode(backend, topo)
        assert built["ok"], built
        mid = built["data"]["model_id"]
        out_dir = tmp_path / topo
        analyzed = analyze_air_cathode(
            backend,
            mid,
            voltages=vs,
            output_dir=str(out_dir),
            workspace_dir=tmp_path,
        )
        assert analyzed["ok"], analyzed
        assert analyzed["data"]["conservation_checks"]["passed"] is True
        assert (out_dir / "air_cathode_polarization.csv").exists()
        assert (out_dir / "air_cathode_polarization.png").exists()
        assert (out_dir / "air_cathode_dashboard.png").exists()
        script = out_dir / "reproduce_air_cathode.py"
        assert script.exists()
        compile(script.read_text(encoding="utf-8"), topo, "exec")
        backend.model_close(mid)


def test_published_air_cathode_live_verification_csvs() -> None:
    rows_1d = _read_csv("air-cathode-1d.csv")
    assert len(rows_1d) == 8
    for row in rows_1d:
        assert row["backend"] == "live" and row["status"] == "PASS"
        assert float(row["c_o2_abs_error_mol_m3"]) < 1e-5
        assert float(row["o2_mass_balance_rel_error"]) < 1e-5

    rows_2d = _read_csv("air-cathode-2d.csv")
    assert len(rows_2d) == 6
    for row in rows_2d:
        assert row["backend"] == "live" and row["status"] == "PASS"
        assert float(row["charge_balance_rel_error"]) < 1e-3
        assert float(row["o2_mass_balance_rel_error"]) < 1e-3

    rows_3d = _read_csv("air-cathode-3d.csv")
    assert len(rows_3d) == 3
    for row in rows_3d:
        assert row["backend"] == "live" and row["status"] == "PASS"
        assert float(row["charge_balance_rel_error"]) < 1e-3
        assert float(row["o2_mass_balance_rel_error"]) < 2e-3

    rows_nc = _read_csv("air-cathode-no-coupling.csv")
    assert len(rows_nc) == 3
    assert rows_nc[-1]["status"] == "EXPECTED_FAIL"
    assert float(rows_nc[-1]["current_density_A_m2"]) > float(rows_nc[-1]["limiting_current_1d_A_m2"])
    assert float(rows_nc[-1]["c_o2_cathode_mol_m3"]) < 0.0
