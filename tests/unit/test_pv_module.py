"""Offline unit tests for PV module mechanical load simulation, structural guardrails, and live CSVs."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest
from pydantic import ValidationError

from comsol_mcp.backends.batch import BatchBackend
from comsol_mcp.backends.mock import MockBackend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.guardrails.registry import (
    get_material_preset,
    normalize_feature_properties,
    validate_boundary_tag,
    validate_physics_tag,
)
from comsol_mcp.java_codegen import render_standalone_java
from comsol_mcp.models import PvModuleSpec
from comsol_mcp.pv_module import (
    analyze_pv_module,
    build_pv_module,
    compute_laminate_effective_properties,
    encapsulant_modulus_Pa,
    solve_navier_plate_analytical,
)

ROOT = Path(__file__).resolve().parents[2]


def _read_csv(name: str) -> list[dict[str, str]]:
    with (ROOT / "docs" / "verification" / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def test_pv_spec_validation_and_analytical_models() -> None:
    spec = PvModuleSpec()
    assert spec.geometric_nonlinearity is True
    assert spec.module_type == "glass_backsheet"

    for bad in (
        {"length_m": 0.05},
        {"frame_flange_width_m": 0.48, "width_m": 1.0},
        {"clamp_offset_ratio": 0.55},
        {"clamp_offset_ratio": 0.40, "clamp_length_m": 0.30, "length_m": 1.0},
        {"unknown_field": 1},
    ):
        with pytest.raises(ValidationError):
            PvModuleSpec.model_validate(bad)

    # Temperature-dependent EVA/POE stiffness: cold (-40 C) >> room (25 C) >> hot (85 C)
    assert encapsulant_modulus_Pa("eva", -40.0) > encapsulant_modulus_Pa("eva", 25.0) > encapsulant_modulus_Pa("eva", 85.0)
    assert encapsulant_modulus_Pa("poe", -40.0) > encapsulant_modulus_Pa("poe", 25.0) > encapsulant_modulus_Pa("poe", 85.0)

    # Navier 1.0 x 1.0 m x 3.2 mm solar glass at 50 Pa
    nav = solve_navier_plate_analytical(50.0, 1.0, 1.0, 0.0032)
    assert abs(abs(nav["w_center_mm"]) - 0.9831) < 0.002
    assert abs(nav["f11_Hz"] - 15.97) < 0.05

    clt_bs = compute_laminate_effective_properties(PvModuleSpec(module_type="glass_backsheet"))
    clt_dg = compute_laminate_effective_properties(PvModuleSpec(module_type="dual_glass", encapsulant="poe"))
    assert clt_dg["D_eff_N_m"] > clt_bs["D_eff_N_m"]
    assert clt_dg["areal_mass_kg_m2"] > clt_bs["areal_mass_kg_m2"]


def test_structural_guardrails_swept_codegen_and_preflight() -> None:
    for raw, expected in [
        ("shell", "Shell"),
        ("layered_shell", "LayeredShell"),
        ("composite_shell", "LayeredShell"),
        ("solid", "SolidMechanics"),
    ]:
        resolved, _, errs = validate_physics_tag(raw)
        assert resolved == expected and not errs

    assert validate_boundary_tag("SolidMechanics", "Symmetry", dim=2)[0] == "SymmetrySolid"
    assert validate_boundary_tag("SolidMechanics", "PrescribedDisplacement", dim=2)[0] == "Displacement2"
    assert validate_boundary_tag("SolidMechanics", "PrescribedDisplacement", dim=1)[0] == "Displacement1"
    assert validate_boundary_tag("SolidMechanics", "PrescribedDisplacement", dim=0)[0] == "Displacement0"
    assert validate_boundary_tag("SolidMechanics", "SpringFoundation", dim=2)[0] == "SpringFoundation2"
    assert validate_boundary_tag("SolidMechanics", "SpringFoundation", dim=3)[0] == "SpringFoundation3"
    assert validate_boundary_tag("Shell", "BoundaryLoad", dim=2)[0] == "FaceLoad"

    for preset_name in (
        "solar_glass",
        "eva",
        "poe",
        "tedlar_backsheet",
        "aluminum_6063",
        "silicone_adhesive",
    ):
        props = get_material_preset(preset_name)
        assert props is not None and "youngsmodulus" in props and "poissonsratio" in props

    norm_bl, w_bl = normalize_feature_properties(
        "SolidMechanics",
        "BoundaryLoad",
        {"LoadType": "Pressure", "pressure": "5400 [Pa]"},
    )
    assert norm_bl["forceType"] == "FollowerPressure"
    assert norm_bl["pressure"] == "5400 [Pa]"
    assert len(w_bl) >= 1

    norm_bl2, _ = normalize_feature_properties(
        "SolidMechanics",
        "BoundaryLoad",
        {"FperArea": ["0", "0", "-P_load"]},
    )
    assert norm_bl2["forceType"] == "ForceArea"
    assert norm_bl2["forceReferenceArea"] == ["0", "0", "-P_load"]

    norm_disp, _ = normalize_feature_properties(
        "SolidMechanics",
        "Displacement2",
        {"Direction": [False, False, True], "U0": ["0", "0", "0"]},
    )
    assert norm_disp["Direction"] == ["0", "0", "1"]

    # Preflight catches unconstrained structural load & thin 3D FreeTet aspect ratio
    tree_unconstrained = {
        "component_tag": "comp1",
        "geometry": {"built": True, "bounds": [0.0, 1.0, 0.0, 0.5, 0.0, 0.004]},
        "params": {},
        "materials": [{"tag": "m1", "properties": {"youngsmodulus": "72e9", "poissonsratio": "0.22"}}],
        "physics": [
            {
                "tag": "solid",
                "interface": "SolidMechanics",
                "boundaries": [{"tag": "bl1", "type": "BoundaryLoad", "properties": {}}],
            }
        ],
        "multiphysics": [],
        "mesh": {"built": True, "element_type": "FreeTet"},
        "studies": [{"study_tag": "std1"}],
    }
    blocking, warns = run_preflight(tree_unconstrained)
    assert blocking == []
    assert any("rigid-body modes" in w for w in warns)
    assert any("method='swept'" in w for w in warns)

    # BatchBackend extrema num_type mapping & Java swept mesh codegen
    assert BatchBackend._resolve_num_type("max", 3) == "MaxVolume"
    assert BatchBackend._resolve_num_type("min", 3) == "MinVolume"
    assert BatchBackend._resolve_num_type("max", 2) == "MaxSurface"
    assert BatchBackend._resolve_num_type("min", 1) == "MinLine"

    java_src = render_standalone_java(
        "PvSweptTest",
        dim=3,
        ops=[
            {
                "op": "mesh_build",
                "mesh_tag": "mesh1",
                "method": "swept",
                "hmax": "0.08 [m]",
                "source_faces": [4],
                "sweep_layers": 2,
            }
        ],
    )
    assert '"FreeQuad"' in java_src
    assert '"Sweep"' in java_src
    assert '"Distribution"' in java_src
    assert 'set("numelem", 2)' in java_src


def test_pv_module_build_and_analyze_mock(tmp_path: Path) -> None:
    backend = MockBackend(ComsolMcpConfig(backend="mock", workspace_dir=tmp_path))
    assert not build_pv_module(backend, "unknown_pv_topo")["ok"]
    assert not analyze_pv_module(backend, "missing_id")["ok"]

    cases: list[tuple[str, dict[str, object], list[float], bool]] = [
        (
            "pv_glass_plate_3d",
            {"length_m": 1.0, "width_m": 1.0, "support_mode": "simply_supported", "geometric_nonlinearity": False},
            [50.0],
            True,
        ),
        (
            "pv_laminate_3d",
            {"module_type": "dual_glass", "encapsulant": "poe", "support_mode": "fixed_edges"},
            [600.0, 2400.0, 5400.0],
            True,
        ),
        (
            "pv_framed_3d",
            {
                "support_mode": "four_clamp",
                "include_gravity": True,
                "include_thermal": True,
                "operating_temperature_C": -40.0,
            },
            [-2400.0, 0.0, 2400.0, 5400.0],
            True,
        ),
    ]
    for topo, spec_dict, pressures, do_eig in cases:
        built = build_pv_module(backend, topo, spec=spec_dict)
        assert built["ok"], built
        mid = built["data"]["model_id"]
        out_dir = tmp_path / topo
        analyzed = analyze_pv_module(
            backend,
            mid,
            pressures_Pa=pressures,
            include_eigenfrequency=do_eig,
            output_dir=str(out_dir),
            workspace_dir=tmp_path,
        )
        assert analyzed["ok"], analyzed
        assert analyzed["data"]["verification_checks"]["passed"] is True
        assert analyzed["data"]["modal_frequencies_Hz"]
        assert len(analyzed["data"]["modal_frequencies_Hz"]) == 4
        assert (out_dir / "pv_load_summary.csv").exists()
        assert (out_dir / "pv_load_deflection.png").exists()
        assert (out_dir / "pv_module_dashboard.png").exists()
        script = out_dir / "reproduce_pv_module.py"
        assert script.exists()
        src = script.read_text(encoding="utf-8")
        assert "'Sweep'" in src
        compile(src, topo, "exec")
        backend.model_close(mid)


def test_published_pv_module_live_verification_csvs() -> None:
    nav = _read_csv("pv-navier-glass.csv")
    assert len(nav) == 1
    assert float(nav[0]["navier_rel_error"]) < 5e-4
    assert float(nav[0]["force_balance_rel_error"]) < 1e-6

    lin = _read_csv("pv-laminate-linear.csv")
    nl = _read_csv("pv-laminate-5400.csv")
    dg = _read_csv("pv-dual-glass.csv")
    fr = _read_csv("pv-framed-clamp.csv")
    cold = _read_csv("pv-cold-snow.csv")

    assert len(lin) == 1 and len(nl) == 5 and len(dg) == 5 and len(fr) == 7 and len(cold) == 3

    # Nonlinear membrane stiffening cuts 5400 Pa deflection by >4x vs linear small-strain
    assert float(lin[0]["max_deflection_mm"]) > 4.0 * float(nl[-1]["max_deflection_mm"])
    # Dual-glass puts Si wafer on neutral axis, cutting Si cell stress vs glass-backsheet
    assert float(dg[-1]["silicon_sp1_MPa"]) < float(nl[-1]["silicon_sp1_MPa"])
    assert float(dg[-1]["max_deflection_mm"]) < float(nl[-1]["max_deflection_mm"])
    # Framed glass-backsheet wind uplift (-2400 Pa) induces higher Si tension than +2400 Pa snow
    fr_by_p = {float(r["pressure_Pa"]): r for r in fr}
    assert float(fr_by_p[-2400.0]["silicon_sp1_MPa"]) > float(fr_by_p[2400.0]["silicon_sp1_MPa"])
    # Cold snow (-40 C) EVA stiffening reduces deflection at 5400 Pa while adding CTE mismatch stress
    assert float(cold[-1]["max_deflection_mm"]) < float(fr_by_p[5400.0]["max_deflection_mm"])
    assert float(cold[-1]["frame_mises_MPa"]) > float(fr_by_p[5400.0]["frame_mises_MPa"])

    for dataset in (lin, nl, dg, fr, cold):
        for row in dataset:
            assert float(row["force_balance_rel_error"]) < 1e-5
