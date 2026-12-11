"""Unit tests for COMSOL Java API guardrails."""

from __future__ import annotations

import pytest

from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.guardrails.expressions import check_unit_hint, lint_expression
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.guardrails.registry import (
    export_verified_tags_doc,
    get_material_preset,
    validate_boundary_tag,
    validate_physics_tag,
)
from comsol_mcp.guardrails.selections import normalize_selection_kind, normalize_selection_params
from comsol_mcp.knowledge import (
    get_best_practices_markdown,
    get_physics_guides_markdown,
    get_troubleshooting_markdown,
)
from comsol_mcp.spatial import classify_boundaries, synthesize_mock_boundaries


def test_validate_physics_tag_resolves_aliases_and_warns_64_standalone() -> None:
    tag, warnings, errors = validate_physics_tag(
        "HeatTransferInSolids", session_mode="stand-alone", comsol_version="6.4"
    )
    assert tag == "HeatTransfer"
    assert not errors
    assert any("Auto-corrected" in w for w in warnings)
    assert any("stand-alone" in w and "HeatTransfer" in w for w in warnings)


def test_validate_physics_tag_clean_in_client_server() -> None:
    tag, warnings, errors = validate_physics_tag(
        "HeatTransfer", session_mode="client-server", comsol_version="6.4"
    )
    assert tag == "HeatTransfer"
    assert warnings == []
    assert errors == []


def test_validate_boundary_tag_corrects_llm_hallucinations() -> None:
    tag_ht, w_ht = validate_boundary_tag("HeatTransfer", "InwardHeatFlux")
    assert tag_ht == "BoundaryHeatSource"
    assert len(w_ht) == 1

    tag_sm, w_sm = validate_boundary_tag("SolidMechanics", "FixedConstraint")
    assert tag_sm == "Fixed"
    assert len(w_sm) == 1


def test_selection_guardrails_strip_suffix_and_coerce_types() -> None:
    kind, kw = normalize_selection_kind("BallSelection")
    assert kind == "Ball"
    assert len(kw) == 1

    params, pw = normalize_selection_params(
        kind="Ball",
        entity_dim=3,
        params={"entitydim": 3, "radius": "5 [mm]", "posx": "0"},
    )
    assert params["entitydim"] == "3"
    assert params["r"] == "5 [mm]"
    assert "radius" not in params
    assert len(pw) == 2


def test_expression_lint_catches_underflow_and_broken_funcs() -> None:
    warnings = lint_expression("if(x > 0, Q0 * exp(-r^2 / 1e-6), 0)")
    assert any("if()" in w for w in warnings)
    assert any("1e-06" in w or "1e-6" in w for w in warnings)

    assert check_unit_hint("Lx", "0.1") is not None
    assert check_unit_hint("Lx", "0.1 [m]") is None


def test_material_preset_and_verified_tags_doc() -> None:
    al = get_material_preset("aluminum")
    assert al is not None
    assert "thermalconductivity" in al

    doc = export_verified_tags_doc()
    assert '"comsol_version": "6.4"' in doc
    assert '"client-server"' in doc


def test_preflight_detects_blocking_gaps_and_passes_complete_tree() -> None:
    incomplete = {
        "component_tag": "comp1",
        "geometry": {"built": False},
        "materials": [],
        "physics": [],
        "mesh": {"built": False},
        "studies": [],
    }
    blocking, _warnings = run_preflight(incomplete)
    assert len(blocking) == 4

    complete = {
        "component_tag": "comp1",
        "geometry": {"built": True},
        "materials": [{"tag": "mat1", "properties": {"thermalconductivity": "238 [W/(m*K)]"}}],
        "physics": [{"tag": "ht", "interface": "HeatTransfer", "boundaries": [{"tag": "temp1"}]}],
        "mesh": {"built": True},
        "studies": [],
    }
    blocking2, warnings2 = run_preflight(complete)
    assert blocking2 == []
    assert len(warnings2) == 1


def test_preflight_physics_material_cross_checks() -> None:
    tree = {
        "component_tag": "comp1",
        "geometry": {"built": True},
        "materials": [{"tag": "mat1", "properties": {"density": "2700 [kg/m^3]"}}],
        "physics": [
            {"tag": "solid", "interface": "SolidMechanics", "boundaries": [{"tag": "fix1"}]}
        ],
        "multiphysics": [{"tag": "tef1", "coupling": "ThermalExpansion", "options": {}}],
        "mesh": {"built": True},
        "studies": [{"study_tag": "std1"}],
    }
    blocking, warnings = run_preflight(tree)
    assert blocking == []
    assert any("youngsmodulus" in w for w in warnings)
    assert any("thermalexpansioncoefficient" in w for w in warnings)
    assert any("HeatTransfer" in w for w in warnings)


def test_spatial_boundary_classification_3d_and_2d() -> None:
    bnds_3d = synthesize_mock_boundaries([0.0, 0.1, 0.0, 0.04, 0.0, 0.02], dim=3)
    assert len(bnds_3d) == 6
    by_id = {b["id"]: b for b in bnds_3d}
    assert "x_min" in by_id[1]["labels"]
    assert "y_min" in by_id[2]["labels"]
    assert "z_min" in by_id[3]["labels"]
    assert "z_max" in by_id[4]["labels"]
    assert "y_max" in by_id[5]["labels"]
    assert "x_max" in by_id[6]["labels"]

    curved = classify_boundaries(
        [0.0, 1.0, 0.0, 1.0, 0.0, 1.0],
        [{"id": 9, "bbox": [0.1, 0.9, 0.1, 0.9, 0.1, 0.9], "measure": 0.5}],
        dim=3,
    )
    assert curved[0]["labels"] == ["curved_or_oblique"]


def test_expanded_material_presets_and_comsol_port_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("titanium", "gold", "silver", "glass", "fr4", "pdms"):
        preset = get_material_preset(name)
        assert preset is not None
        assert "density" in preset
        assert "thermalconductivity" in preset
        assert "relativepermittivity" in preset

    monkeypatch.setenv("COMSOL_MCP_COMSOL_HOST", "192.168.1.50")
    monkeypatch.setenv("COMSOL_MCP_COMSOL_PORT", "2036")
    cfg = ComsolMcpConfig.from_env()
    assert cfg.comsol_host == "192.168.1.50"
    assert cfg.comsol_port == 2036


def test_expanded_physics_boundaries_and_knowledge_docs() -> None:
    pde_tag, _, pde_err = validate_physics_tag("pde")
    assert pde_tag == "CoefficientFormPDE" and not pde_err

    bat_tag, _, bat_err = validate_physics_tag("battery")
    assert bat_tag == "LithiumIonBatteryMPH" and not bat_err

    ht_conv, ht_w = validate_boundary_tag("HeatTransfer", "convection")
    assert ht_conv == "ConvectiveHeatFlux" and len(ht_w) == 1

    ac_wall, ac_w = validate_boundary_tag("PressureAcoustics", "hardwall")
    assert ac_wall == "SoundHard" and len(ac_w) == 1

    assert "HeatTransfer" in get_physics_guides_markdown()
    assert "ASHRAE" in get_troubleshooting_markdown()
    assert "model_preflight_check" in get_best_practices_markdown()

