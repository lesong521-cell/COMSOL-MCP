"""Unit tests for COMSOL Java API guardrails."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from comsol_mcp.backends.postprocess import export_field_png
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.guardrails.expressions import check_unit_hint, lint_expression
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.guardrails.registry import (
    STUDY_TYPES,
    VERIFIED_MULTIPHYSICS,
    export_verified_tags_doc,
    get_material_preset,
    normalize_feature_properties,
    normalize_material_properties,
    normalize_physics_properties,
    validate_boundary_tag,
    validate_physics_tag,
)
from comsol_mcp.guardrails.selections import normalize_selection_kind, normalize_selection_params
from comsol_mcp.knowledge import (
    get_best_practices_markdown,
    get_physics_guides_markdown,
    get_troubleshooting_markdown,
)
from comsol_mcp.spatial import (
    classify_boundaries,
    classify_domains,
    synthesize_mock_boundaries,
    synthesize_mock_domains,
)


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
    assert ht_conv == "HeatFluxBoundary" and len(ht_w) == 1
    hf_props, hf_warns = normalize_feature_properties(
        "HeatTransfer", "HeatFluxBoundary", {"h": "50 [W/(m^2*K)]", "Text": "293.15 [K]"}
    )
    assert hf_props["HeatFluxType"] == "ConvectiveHeatFlux" and len(hf_warns) == 1

    ac_wall, ac_w = validate_boundary_tag("PressureAcoustics", "hardwall")
    assert ac_wall == "SoundHard" and len(ac_w) == 1

    assert "HeatTransfer" in get_physics_guides_markdown()
    assert "WaterElectrolyzer" in get_physics_guides_markdown()
    assert "ASHRAE" in get_troubleshooting_markdown()
    assert "alphaa" in get_troubleshooting_markdown()
    assert "model_preflight_check" in get_best_practices_markdown()


def test_electrolyzer_registry_presets_and_normalization(tmp_path: Path) -> None:

    for alias, expected in [
        ("pemwe", "WaterElectrolyzer"),
        ("alkaline_electrolyzer", "WaterElectrolyzer"),
        ("scd", "SecondaryCurrentDistribution"),
        ("tcd", "TertiaryCurrentDistributionNernstPlanck"),
        ("porous_flow", "FreeAndPorousMediaFlow"),
        ("TransportOfDilutedSpecies", "DilutedSpecies"),
        ("BrinkmanEquations", "Brinkman"),
    ]:
        resolved, _, errs = validate_physics_tag(alias)
        assert resolved == expected and not errs

    assert validate_boundary_tag("WaterElectrolyzer", "cathode")[0] == "H2ElectrodeSurface"
    assert validate_boundary_tag("WaterElectrolyzer", "anode")[0] == "O2ElectrodeSurface"
    assert (
        validate_boundary_tag("SecondaryCurrentDistribution", "butler_volmer")[0]
        == "ElectrodeReaction"
    )
    assert "CurrentDistributionInitialization" in STUDY_TYPES
    assert "ElectrochemicalHeating" in VERIFIED_MULTIPHYSICS

    for name in ("nafion_117", "koh_30wt", "nickel", "graphite", "platinum"):
        preset = get_material_preset(name)
        assert preset is not None and "density" in preset

    koh = get_material_preset("koh_30wt")
    assert koh is not None
    def_p, ec_p, m_warn = normalize_material_properties(
        {**koh, "electrolyteconductivity": "60 [S/m]"}
    )
    assert def_p["sigmal"] == "60 [S/m]"
    assert ec_p == {"sigmal": "60 [S/m]"}
    assert len(m_warn) == 1

    norm_rxn, w_rxn = normalize_feature_properties(
        "SecondaryCurrentDistribution",
        "ElectrodeReaction",
        {"alpha_a": "0.5", "alpha_c": "0.5", "i0": "10 [A/m^2]"},
    )
    assert norm_rxn["alphaa"] == "0.5" and norm_rxn["alphac"] == "0.5"
    assert "alpha_a" not in norm_rxn and len(w_rxn) == 2

    norm_es, w_es = normalize_feature_properties(
        "WaterElectrolyzer",
        "O2ElectrodeSurface",
        {"V0": "1.8 [V]"},
    )
    assert norm_es["phisext0"] == "1.8 [V]" and len(w_es) == 1

    norm_ice, w_ice = normalize_feature_properties(
        "WaterElectrolyzer",
        "ElectrolytePhase",
        {"sigmal": "10 [S/m]", "minput_temperature": "353.15 [K]"},
    )
    keys_order = list(norm_ice.keys())
    assert keys_order.index("sigmal_mat") < keys_order.index("sigmal")
    assert keys_order.index("minput_temperature_src") < keys_order.index("minput_temperature")
    assert norm_ice["sigmal_mat"] == "userdef"
    assert norm_ice["minput_temperature_src"] == "userdef"
    assert len(w_ice) == 2

    norm_we, w_we = normalize_physics_properties("WaterElectrolyzer", None)
    assert norm_we["DefaultElectrodeReactionSettings"]["OperationMode"] == "Electrolyzer"
    assert norm_we["H2GasMixture"]["H2O"] == "1"
    assert norm_we["O2GasMixture"]["H2O"] == "1"
    assert len(w_we) == 3

    override_we, w_ov = normalize_physics_properties(
        "WaterElectrolyzer",
        {"DefaultElectrodeReactionSettings": {"OperationMode": "FuelCell"}},
    )
    assert override_we["DefaultElectrodeReactionSettings"]["OperationMode"] == "FuelCell"
    assert len(w_ov) == 2

    ec_userdef_tree = {
        "component_tag": "comp1",
        "geometry": {"built": True},
        "materials": [],
        "physics": [
            {
                "tag": "we",
                "interface": "WaterElectrolyzer",
                "boundaries": [{"tag": "icph1", "properties": {"sigmal": "10 [S/m]"}}],
            }
        ],
        "multiphysics": [{"tag": "ech1", "coupling": "ElectrochemicalHeating", "options": {}}],
        "mesh": {"built": True},
        "studies": [],
    }
    blocking, pre_warns = run_preflight(ec_userdef_tree)
    assert blocking == []
    assert any("HeatTransfer" in w for w in pre_warns)
    assert any("CurrentDistributionInitialization" in w for w in pre_warns)

    coords_1d = [0.0, 200e-6, 380e-6, 580e-6]
    doms_1d = synthesize_mock_domains([0.0, 580e-6], dim=1, coords_1d=coords_1d)
    bnds_1d = synthesize_mock_boundaries([0.0, 580e-6], dim=1, coords_1d=coords_1d)
    assert len(doms_1d) == 3 and len(bnds_1d) == 4
    assert "x_min_domain" in doms_1d[0]["labels"]
    assert "x_interior_domain" in doms_1d[1]["labels"]
    assert "x_max_domain" in doms_1d[2]["labels"]
    assert "x_min" in bnds_1d[0]["labels"]
    assert "interior_point" in bnds_1d[1]["labels"]
    assert "x_max" in bnds_1d[3]["labels"]
    assert classify_domains([0.0, 1.0], [{"id": 1, "bbox": [0.0, 1.0], "measure": 1.0}], dim=1)[0][
        "labels"
    ] == ["full_span_domain"]

    out_png = tmp_path / "profile_1d.png"
    png_info = export_field_png(
        np.linspace(0.0, 580e-6, 21)[:, None],
        np.linspace(0.05, 0.25, 21),
        str(out_png),
        "we.phil",
        unit="V",
    )
    assert out_png.exists() and out_png.stat().st_size > 1000
    assert png_info["slice_axis"] is None

