"""Unit tests for COMSOL 6.4 ultrasonic NDT analytical checks, guardrails, and MockBackend."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from comsol_mcp.backends.mock import MockBackend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.guardrails.couplings import resolve_coupling
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.guardrails.registry import (
    STUDY_TYPES,
    get_material_preset,
    material_property_groups,
    normalize_feature_properties,
    validate_boundary_tag,
    validate_physics_tag,
)
from comsol_mcp.models import UltrasonicNdtSpec
from comsol_mcp.ultrasonic_ndt import (
    analyze_ultrasonic_ndt,
    build_ultrasonic_ndt,
    solve_elastic_wave_speeds,
    solve_immersion_interface_analytical,
    solve_pulse_echo_tof_analytical,
    solve_rayleigh_lamb_analytical,
    solve_snell_angle_beam_analytical,
)


def test_ultrasonic_analytical_solvers() -> None:
    steel = solve_elastic_wave_speeds(205e9, 0.29, 7850.0)
    assert math.isclose(steel["cp_m_s"], 5849.945, rel_tol=1e-4)
    assert math.isclose(steel["cs_m_s"], 3181.502, rel_tol=1e-4)
    assert 0.90 * steel["cs_m_s"] < steel["rayleigh_cR_m_s"] < steel["cs_m_s"]
    assert steel["acoustic_impedance_MRayl"] > 40.0

    tof = solve_pulse_echo_tof_analytical(0.03, 0.015, steel["cp_m_s"], 500e3, 3, cs_m_s=steel["cs_m_s"])
    assert math.isclose(tof["flaw_echo_tof_s"], 2.0 * 0.015 / steel["cp_m_s"], rel_tol=1e-12)
    assert tof["backwall_peak_time_s"] > tof["flaw_peak_time_s"]

    al = solve_elastic_wave_speeds(70e9, 0.33, 2700.0)
    snell = solve_snell_angle_beam_analytical(
        28.0, cp_wedge_m_s=2080.0, cp_solid_m_s=al["cp_m_s"], cs_solid_m_s=al["cs_m_s"]
    )
    assert snell["mode_conversion_regime"] == "pure_refracted_shear"
    assert snell["refracted_p_angle_deg"] is None
    assert 43.0 < float(snell["refracted_s_angle_deg"]) < 47.0
    assert 19.0 < snell["first_critical_angle_deg"] < 20.5
    assert 41.0 < snell["second_critical_angle_deg"] < 46.0

    imm = solve_immersion_interface_analytical(0.015, 0.020, cp_solid_m_s=al["cp_m_s"], rho_solid=2700.0)
    assert 0.80 < imm["reflection_coeff"] < 0.88
    assert imm["backwall_arrival_s"] > imm["interface_arrival_s"]

    lamb = solve_rayleigh_lamb_analytical(0.004, 200e3, steel["cp_m_s"], steel["cs_m_s"])
    assert lamb["a0_phase_vel_m_s"] is not None and 1500.0 < lamb["a0_phase_vel_m_s"] < steel["cs_m_s"]
    assert lamb["s0_phase_vel_m_s"] is not None and lamb["s0_phase_vel_m_s"] > steel["cs_m_s"]
    assert lamb["sh0_phase_vel_m_s"] == steel["cs_m_s"]


def test_ultrasonic_spec_validation_and_guardrails() -> None:
    with pytest.raises(ValueError, match="defect_depth_m"):
        UltrasonicNdtSpec(specimen_height_m=0.02, defect_depth_m=0.0195)
    with pytest.raises(ValueError, match="plate_thickness_m"):
        UltrasonicNdtSpec(plate_width_m=0.01, plate_thickness_m=0.012)

    assert validate_physics_tag("PressureAcousticsTransient")[0] == "TransientPressureAcoustics"
    assert validate_physics_tag("elte")[0] == "ElasticWavesTimeExplicit"
    assert validate_physics_tag("pate")[0] == "PressureAcousticsTimeExplicit"
    assert "ModeAnalysis" in STUDY_TYPES

    assert validate_boundary_tag("ElasticWavesTimeExplicit", "Velocity")[0] == "PrescribedVelocity"
    assert validate_boundary_tag("ElasticWavesTimeExplicit", "SymmetrySolid")[0] == "Symmetry"
    assert validate_boundary_tag("ElasticWavesTimeExplicit", "crack")[0] == "Fracture"

    norm_bl, w_bl = normalize_feature_properties(
        "ElasticWavesTimeExplicit",
        "BoundaryLoad",
        {"forceReferenceArea": ["0", "-1e6[Pa]"]},
    )
    assert len(norm_bl["forceReferenceArea"]) == 3 and norm_bl["forceReferenceArea"][2] == "0"
    assert any("length 3" in w for w in w_bl)

    norm_fr, _ = normalize_feature_properties(
        "ElasticWavesTimeExplicit",
        "Fracture",
        {"kPerArea": "0"},
    )
    assert norm_fr["kPerArea"] == ["0"] * 9

    pzt = get_material_preset("pzt_5h")
    assert pzt is not None
    grps = material_property_groups(pzt)
    assert len(grps["StressCharge"]["cE"]) == 36
    assert len(grps["StressCharge"]["eES"]) == 18
    assert grps["StressCharge"]["eES"][8] == "23.2403[C/m^2]"
    assert grps["def"]["relpermittivity"] == ["1704.4", "1704.4", "1433.6"]
    assert "relativepermittivity" not in grps["def"]

    water = get_material_preset("water")
    assert water is not None and water["soundspeed"] == "1480 [m/s]"

    # Coupling aliases & coordSystem resolution
    cname, jtype, _, _ = resolve_coupling({}, "BaseVectorSystem", {"outofplane": "1"}, "geom1")
    assert cname == "VectorBase" and jtype == "VectorBase"
    cname2, jtype2, _, _ = resolve_coupling({}, "PerfectlyMatchedLayer", {"entities": [1]}, "geom1")
    assert cname2 == "PML" and jtype2 == "PML"

    # Preflight warns when 2D piezo coupling omits VectorBase
    tree = {
        "dim": 2,
        "component_tag": "comp1",
        "geometry": {"built": True},
        "materials": [{"tag": "m", "properties": {"density": "7500 [kg/m^3]", "StressCharge.cE": ["1"]}}],
        "physics": [
            {"tag": "elte", "interface": "ElasticWavesTimeExplicit", "boundaries": []},
            {"tag": "es", "interface": "Electrostatics", "boundaries": []},
        ],
        "multiphysics": [{"tag": "pzete1", "coupling": "PiezoelectricEffectTimeExplicit", "active": True}],
        "coord_systems": [],
        "mesh": {"built": True},
        "studies": [],
    }
    _, pf_warns = run_preflight(tree)
    assert any("VectorBase" in w for w in pf_warns)
    assert any("LowReflectingBoundary" in w for w in pf_warns)


@pytest.mark.parametrize(
    ("topology", "params"),
    [
        ("ut_pulse_echo_2d", {"include_defect": True, "excitation_mode": "traction"}),
        ("ut_pulse_echo_2d", {"include_defect": False, "excitation_mode": "traction"}),
        ("ut_pulse_echo_2d", {"include_defect": False, "excitation_mode": "piezo_pzt5h"}),
        ("ut_angle_beam_2d", {"include_defect": True, "wedge_angle_deg": 28.0}),
        ("ut_immersion_2d", {"include_fluid_solid_coupling": True}),
        ("ut_immersion_2d", {"include_fluid_solid_coupling": False}),
        ("ut_lamb_dispersion_2d", {"lamb_frequencies_Hz": [100e3, 200e3, 300e3]}),
    ],
)
def test_mock_ultrasonic_ndt_build_analyze_and_replay(
    tmp_path: Path, topology: str, params: dict[str, object]
) -> None:
    backend = MockBackend(ComsolMcpConfig(backend="mock", workspace_dir=tmp_path))
    built = build_ultrasonic_ndt(backend, topology=topology, spec=params)
    assert built["ok"] is True, built
    mid = built["data"]["model_id"]
    analyzed = analyze_ultrasonic_ndt(
        backend,
        model_id=mid,
        output_dir=str(tmp_path),
        workspace_dir=tmp_path,
    )
    assert analyzed["ok"] is True, analyzed
    checks = analyzed["data"]["verification_checks"]
    assert checks["passed"] is True, checks
    if topology == "ut_immersion_2d" and not params["include_fluid_solid_coupling"]:
        assert checks["uncoupled_zero_transmission_verified"] is True
        assert "_uncoupled_summary.csv" in analyzed["data"]["artifacts"]["csv_path"]
    script = backend.get_model_script(mid)
    compile(script, f"<ut_{topology}>", "exec")
    if params.get("excitation_mode") == "piezo_pzt5h":
        assert "comp.coordSystem().create('sys_p', 'geom1', 'VectorBase')" in script
        assert "jpype.JArray(jpype.JString, 2)" in script
        assert "PiezoelectricEffectTimeExplicit" in script
    if topology == "ut_immersion_2d" and params["include_fluid_solid_coupling"]:
        assert "mp_asbte1.selection().all()" in script
    backend.model_close(mid)
