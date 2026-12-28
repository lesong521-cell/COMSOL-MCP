"""Unit tests for COMSOL 6.4 electromagnetics analytical checks, registry, and MockBackend."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pytest

from comsol_mcp.backends.mock import MockBackend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.electromagnetics import (
    analyze_electromagnetics,
    build_electromagnetics,
    solve_cavity_resonator_analytical,
    solve_induction_heating_analytical,
    solve_parallel_wires_analytical,
)
from comsol_mcp.guardrails.registry import material_property_groups, validate_physics_tag
from comsol_mcp.models import ElectromagneticsSpec


def test_parallel_wires_and_cavity_analytical() -> None:
    w_same = solve_parallel_wires_analytical(50.0, 0.30, same_direction=True)
    w_opp = solve_parallel_wires_analytical(50.0, 0.30, same_direction=False)
    assert math.isclose(w_same["force_wire1_x_N_m"], 4e-7 * math.pi * 2500 / (2 * math.pi * 0.30), rel_tol=1e-12)
    assert math.isclose(w_same["force_wire1_x_N_m"], -w_same["force_wire2_x_N_m"], rel_tol=1e-12)
    assert w_opp["force_wire1_x_N_m"] < 0.0

    cav = solve_cavity_resonator_analytical(0.02286, 0.01016, 0.02286, sigma_wall_S_m=5.7e7)
    assert math.isclose(cav["freq_TE101_Hz"] / 1e9, 9.273197, rel_tol=1e-4)
    assert math.isclose(cav["q_factor_TE101"], 7769.97, rel_tol=1e-3)

    ih = solve_induction_heating_analytical(0.015, 0.06, 0.025, 800.0, 10000.0)
    assert ih["skin_depth_m"] > 0.0 and ih["q_total_est_W"] > 0.0
    ih_off = solve_induction_heating_analytical(
        0.015, 0.06, 0.025, 800.0, 10000.0, include_solid_amperes_law=False
    )
    assert ih_off["q_total_est_W"] == 0.0


def test_em_spec_validation_and_registry_guards() -> None:
    with pytest.raises(ValueError, match="wire_separation_m"):
        ElectromagneticsSpec(wire_radius_m=0.10, wire_separation_m=0.20)
    with pytest.raises(ValueError, match="coil_radius_m"):
        ElectromagneticsSpec(workpiece_radius_m=0.02, coil_radius_m=0.022, coil_wire_radius_m=0.004)

    resolved, warns, errs = validate_physics_tag("MagneticFields")
    assert resolved == "InductionCurrents" and not errs and warns

    grps = material_property_groups({"relativepermittivity": "2.5", "relativepermeability": "10"})
    assert grps["def"]["relpermittivity"] == "2.5"
    assert grps["def"]["relativepermittivity"] == "2.5"
    assert grps["def"]["relpermeability"] == "10"
    assert grps["def"]["relativepermeability"] == "10"


@pytest.mark.parametrize(
    ("topology", "params", "sweeps"),
    [
        ("em_parallel_wires_2d", {"wire_current_A": 50.0}, [25.0, 50.0, 100.0]),
        ("em_induction_heating_2daxi", {"include_solid_amperes_law": True}, None),
        ("em_induction_heating_2daxi", {"include_solid_amperes_law": False}, None),
        ("em_cavity_resonator_3d", {"use_impedance_walls": True}, None),
    ],
)
def test_mock_electromagnetics_build_analyze_and_replay(
    tmp_path: Path, topology: str, params: dict[str, object], sweeps: list[float] | None
) -> None:
    backend = MockBackend(ComsolMcpConfig(backend="mock", workspace_dir=tmp_path))
    built = build_electromagnetics(backend, topology=topology, spec=params)
    assert built["ok"] is True, built
    mid = built["data"]["model_id"]
    analyzed = analyze_electromagnetics(
        backend,
        model_id=mid,
        sweep_values=sweeps,
        output_dir=str(tmp_path),
        workspace_dir=tmp_path,
    )
    assert analyzed["ok"] is True, analyzed
    checks = analyzed["data"]["verification_checks"]
    assert checks["passed"] is True, checks
    if topology == "em_induction_heating_2daxi" and not params["include_solid_amperes_law"]:
        assert checks["silent_freespace_trap_detected"] is True
        assert "_no_amperes_law_summary.csv" in analyzed["data"]["artifacts"]["csv_path"]
    script = backend.get_model_script(mid)
    compile(script, f"<em_{topology}>", "exec")
    if topology == "em_cavity_resonator_3d":
        assert "selection().geom('geom1', 2)" in script
    if topology == "em_induction_heating_2daxi":
        assert "geom.axisymmetric(True)" in script
    backend.model_close(mid)


@pytest.mark.parametrize(
    ("include_feature", "q_em", "q_conv", "delta_t", "expected_pass"),
    [
        pytest.param(True, 17.043924000011472, 17.04392399990817, 48.526415, True, id="archived-nominal"),
        pytest.param(False, 2.37e-31, 0.0, 0.0, True, id="near-zero-control"),
        pytest.param(True, 1e-12, 1.0, 0.0, False, id="tiny-input-unbalanced"),
        pytest.param(False, 17.0, 17.0, 48.5, False, id="control-heats"),
        pytest.param(False, 0.0, 1.0, 0.0, False, id="control-unbalanced"),
        pytest.param(False, 0.0, 0.0, 1.0, False, id="control-temperature-rise"),
        pytest.param(True, 1e-12, 1e-12, 0.0, True, id="tiny-balanced-parametric"),
        pytest.param(True, 0.0, 0.0, 0.0, False, id="nominal-no-heating"),
        pytest.param(False, 0.9e-6, -0.9e-6, 0.0, False, id="opposing-near-zero-flux"),
        pytest.param(False, 0.0, 0.0, 0.0005, True, id="control-small-temperature-residual"),
        pytest.param(True, float("nan"), 0.0, 0.0, False, id="nonfinite-power"),
        pytest.param(False, 0.0, 0.0, float("inf"), False, id="nonfinite-temperature"),
    ],
)
def test_induction_verification_distinguishes_nominal_and_control(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    include_feature: bool,
    q_em: float,
    q_conv: float,
    delta_t: float,
    expected_pass: bool,
) -> None:
    # Inject scalar results into the actual analysis path; this tests verification,
    # not COMSOL's physics or the live solver.
    backend = MockBackend(ComsolMcpConfig(backend="mock", workspace_dir=tmp_path))
    built = build_electromagnetics(
        backend,
        topology="em_induction_heating_2daxi",
        spec={
            "include_solid_amperes_law": include_feature,
            "coil_current_A": 0.0001 if include_feature and 0.0 < q_em <= 1e-9 else 800.0,
        },
    )
    assert built["ok"], built
    mid = built["data"]["model_id"]
    original = backend.field_integrate
    values = {"2*pi*r*mf.Qrh": q_em, "2*pi*r*ht.ntflux": q_conv, "T": 293.15 + delta_t}

    def integrate(model_id: str, expr: str, **kwargs: Any) -> dict[str, Any]:
        result = original(model_id, expr, **kwargs)
        if expr in values and result["ok"]:
            result["data"]["value"] = values[expr]
        return result

    monkeypatch.setattr(backend, "field_integrate", integrate)
    try:
        analyzed = analyze_electromagnetics(backend, model_id=mid)
        if not all(math.isfinite(v) for v in (q_em, q_conv, delta_t)):
            assert not analyzed["ok"], analyzed
            assert "Non-finite induction heating" in analyzed["errors"][0]
        else:
            assert analyzed["ok"], analyzed
            checks = analyzed["data"]["verification_checks"]
            row = analyzed["data"]["rows"][0]
            assert checks["passed"] is expected_pass, checks
            assert checks["energy_balance_abs_error_W"] == pytest.approx(abs(q_em - q_conv))
            assert row["energy_balance_abs_error_W"] == checks["energy_balance_abs_error_W"]
            if abs(q_em) <= 1e-9:
                assert checks["energy_balance_rel_error"] is None
                assert row["energy_balance_rel_error"] is None
            else:
                assert checks["energy_balance_rel_error"] == pytest.approx(abs(q_em - q_conv) / abs(q_em))
    finally:
        backend.model_close(mid)
