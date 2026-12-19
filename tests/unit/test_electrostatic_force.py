"""Offline unit tests for electrostatic force simulation, Moving Mesh guardrails, and codegen."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest
from pydantic import ValidationError

from comsol_mcp.backends.batch import BatchBackend
from comsol_mcp.backends.mock import MockBackend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.electrostatic_force import (
    analyze_electrostatic_force,
    build_electrostatic_force,
    solve_cantilever_eb_analytical,
    solve_parallel_plate_analytical,
    solve_pull_in_fixed_beam_analytical,
)
from comsol_mcp.guardrails.couplings import read_coupling
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.guardrails.registry import (
    get_material_preset,
    normalize_feature_properties,
    validate_boundary_tag,
)
from comsol_mcp.java_codegen import render_standalone_java
from comsol_mcp.models import ElectrostaticForceSpec
from comsol_mcp.mph_inspector import inspect_mph_xml_payload


def test_electrostatic_spec_and_analytical_models() -> None:
    spec = ElectrostaticForceSpec()
    assert spec.include_moving_mesh is True
    assert spec.pull_in_mode == "displacement_controlled"

    for bad in (
        {"electrode_half_length_m": 25e-6, "resonator_half_length_m": 22.5e-6},
        {"air_height_m": 3e-6, "cantilever_gap_m": 2e-6, "beam_thickness_m": 2e-6},
        {"unknown_field": 1},
    ):
        with pytest.raises(ValidationError):
            ElectrostaticForceSpec.model_validate(bad)

    pp = solve_parallel_plate_analytical(10.0, 100e-6 * 100e-6, 10e-6)
    assert abs(pp["force_z_N"] - (-4.42709391e-8)) < 1e-13
    assert abs(pp["capacitance_F"] - 8.85418782e-15) < 1e-20
    assert abs(pp["energy_J"] - 4.42709391e-13) < 1e-18

    pp_diel = solve_parallel_plate_analytical(10.0, 100e-6 * 100e-6, 10e-6, eps_r=3.9)
    assert abs(pp_diel["force_z_N"] / pp["force_z_N"] - 3.9) < 1e-9

    c_coupled = solve_cantilever_eb_analytical(6.0, 300e-6, 20e-6, 2e-6, 2e-6, include_gap_closure=True)
    c_frozen = solve_cantilever_eb_analytical(6.0, 300e-6, 20e-6, 2e-6, 2e-6, include_gap_closure=False)
    assert abs(c_coupled["tip_deflection_um"]) > abs(c_frozen["tip_deflection_um"])

    pi_mid = solve_pull_in_fixed_beam_analytical(22.5e-6, 2.0e-6, 10.0e-6, 0.1985e-6, vrel=-0.333)
    pi_lo = solve_pull_in_fixed_beam_analytical(22.5e-6, 2.0e-6, 10.0e-6, 0.1985e-6, vrel=-0.10)
    pi_hi = solve_pull_in_fixed_beam_analytical(22.5e-6, 2.0e-6, 10.0e-6, 0.1985e-6, vrel=-0.60)
    assert pi_mid["voltage_V"] > pi_lo["voltage_V"]
    assert pi_mid["voltage_V"] > pi_hi["voltage_V"]


def test_electromechanics_guardrails_inspector_and_codegen() -> None:
    assert validate_boundary_tag("Electrostatics", "domain_terminal")[0] == "DomainTerminal"
    assert validate_boundary_tag("Electrostatics", "maxwellforce")[0] == "ForceCalculation"
    assert validate_boundary_tag("Electrostatics", "global_equations")[0] == "GlobalEquations"
    assert validate_boundary_tag("Electrostatics", "symmetry")[0] == "SymmetryPlane"

    for preset_name in ("polysilicon", "silicon_nitride", "silicon_dioxide"):
        props = get_material_preset(preset_name)
        assert props is not None and "relativepermittivity" in props and "youngsmodulus" in props

    norm_fc, w_fc = normalize_feature_properties("Electrostatics", "ForceCalculation", {"name": "plate"})
    assert norm_fc["ForceName"] == "plate" and w_fc

    norm_dt, w_dt = normalize_feature_properties("Electrostatics", "DomainTerminal", {"voltage": "10 [V]"})
    assert norm_dt["TerminalType"] == "Voltage" and norm_dt["V0"] == "10 [V]" and len(w_dt) >= 2

    norm_ge, w_ge = normalize_feature_properties(
        "Electrostatics", "GlobalEquations", {"name": "Vdc", "equation": "vrel-ave_mid(v)/gap"}
    )
    assert norm_ge["name"] == ["Vdc"] and norm_ge["equation"] == ["vrel-ave_mid(v)/gap"] and w_ge

    # Preflight warnings: missing DeformingDomain and ForceCalculation selecting all domains
    tree = {
        "component_tag": "comp1",
        "geometry": {"built": True},
        "params": {},
        "materials": [{"tag": "m1", "properties": {"relativepermittivity": "1", "youngsmodulus": "160e9", "poissonsratio": "0.22"}}],
        "physics": [
            {
                "tag": "es",
                "interface": "Electrostatics",
                "boundaries": [
                    {"tag": "fc1", "type": "ForceCalculation", "selection": {"mode": "all"}, "properties": {}},
                    {"tag": "gnd1", "type": "Ground", "selection": {"mode": "entities"}, "properties": {}},
                ],
            },
            {
                "tag": "solid",
                "interface": "SolidMechanics",
                "boundaries": [],
            },
        ],
        "multiphysics": [
            {
                "tag": "eme1",
                "coupling": "ElectromechanicalForces",
                "active": True,
                "options": {"Solid_physics": "solid", "Electrostatics_physics": "es"},
                "selected_entities": 1,
            }
        ],
        "common_features": [],
        "mesh": {"built": True},
        "studies": [],
    }
    blocking, warns = run_preflight(tree)
    assert blocking == []
    assert any("DeformingDomain" in w for w in warns)
    assert any("ForceCalculation" in w and "cancel" in w for w in warns)
    assert any("voltage/terminal/ground" in w for w in warns)
    assert any("structural constraint" in w for w in warns)

    # mph_inspector parses COMSOL 6.x MultiphysicsCouplingList and CommonList
    sample_xml = """<Model>
      <PhysicsList><Physics tag="es" op="Electrostatics" name="Electrostatics"/></PhysicsList>
      <MultiphysicsCouplingList>
        <MultiphysicsCoupling tag="eme1" op="ElectromechanicalForces" name="Electromechanics, Solid 1"/>
      </MultiphysicsCouplingList>
      <CommonList>
        <CommonFeature tag="cminpt" op="CommonInputDefault" name="Default Model Inputs"/>
        <CommonFeature tag="free1" op="DeformingDomain" name="Deforming Domain 1"/>
        <CommonFeature tag="sym1" op="Symmetry" name="Symmetry/Roller 1"/>
      </CommonList>
    </Model>"""
    rep = inspect_mph_xml_payload(
        path="sample.mph", size_bytes=123, sha256="abc", dmodel_xml=sample_xml
    )
    disc = rep["data"]["discovered"]
    assert disc["multiphysics"][0]["type"] == "ElectromechanicalForces"
    assert [c["type"] for c in disc["common_features"]] == ["DeformingDomain", "Symmetry"]

    # Java codegen emits defineAllFrames(true), 2-arg common().create, and ComponentCoupling
    java_src = render_standalone_java(
        "EsJavaTest",
        dim=2,
        ops=[
            {
                "op": "common_feature",
                "tag": "free1",
                "java_type": "DeformingDomain",
                "selection_mode": "entities",
                "entities": [1, 2],
                "properties": {"smoothingType": "hyperelastic"},
            },
            {
                "op": "component_coupling",
                "tag": "ave_mid",
                "kind": "Average",
                "entity_dim": 0,
                "selection_mode": "entities",
                "entities": [3],
            },
            {
                "op": "multiphysics_add",
                "tag": "eme1",
                "coupling": "ElectromechanicalForces",
                "java_type": "ElectromechanicalForces",
                "properties": {"Solid_physics": "solid", "Electrostatics_physics": "es"},
                "entities": [3, 4],
            },
        ],
    )
    assert "comp.defineAllFrames(true);" in java_src
    assert 'comp.common().create("free1", "DeformingDomain")' in java_src
    assert 'comp.cpl().create("ave_mid", "Average", "geom1")' in java_src
    assert 'mp_eme1_3.set("Solid_physics", "solid");' in java_src
    assert 'mp_eme1_3.set("Electrostatics_physics", "es");' in java_src
    assert "mp_eme1_3.selection()" not in java_src

    # Verify read_coupling reads ElectromechanicalForces bindings
    class _FakeNode:
        def tag(self) -> str:
            return "eme1"

        def getType(self) -> str:
            return "ElectromechanicalForces"

        def isActive(self) -> bool:
            return True

        def properties(self) -> list[str]:
            return ["Solid_physics", "Electrostatics_physics"]

        def getString(self, key: str) -> str:
            return {"Solid_physics": "solid", "Electrostatics_physics": "es", "ElectromagneticStressTensor": "Minkowski"}[key]

        def selection(self) -> object:
            class _S:
                def entities(self) -> list[int]:
                    return [2]
            return _S()

    rc = read_coupling(_FakeNode())
    assert rc["options"]["Solid_physics"] == "solid"
    assert rc["options"]["Electrostatics_physics"] == "es"
    assert rc["selected_entities"] == 1


def test_batch_electromechanics_ops(tmp_path: Path) -> None:
    b = BatchBackend(ComsolMcpConfig(backend="batch", workspace_dir=tmp_path))
    mid = b.model_create("BatchES", dim=2)["data"]["model_id"]
    b.physics_add(mid, "es", "Electrostatics")
    b.physics_add(mid, "solid", "SolidMechanics")
    res_cpl = b.multiphysics_add(mid, "ave1", "ComponentCoupling", {"kind": "Average", "entity_dim": 0, "entities": [1]})
    assert res_cpl["ok"]
    res_mp = b.multiphysics_add(
        mid,
        "eme1",
        "Electromechanics",
        {"deforming_domains": [1], "mesh_symmetry_boundaries": [2], "entities": [3]},
    )
    assert res_mp["ok"]
    script = b.get_model_script(mid)
    compile(script, "<batch_es>", "exec")
    assert "comp.defineAllFrames(True)" in script
    assert "comp.common().create('free1', 'DeformingDomain')" in script
    assert "comp.cpl().create('ave1', 'Average', 'geom1')" in script


def test_electrostatic_force_build_and_analyze_mock(tmp_path: Path) -> None:
    backend = MockBackend(ComsolMcpConfig(backend="mock", workspace_dir=tmp_path))
    assert not build_electrostatic_force(backend, "unknown_es_topo")["ok"]
    assert not analyze_electrostatic_force(backend, "missing_id")["ok"]

    cases = [
        ("es_parallel_plate_3d", {"sweep_layers": 2}, [2.0, 5.0, 10.0, 20.0]),
        ("es_cantilever_3d", {"include_moving_mesh": True}, [1.0, 3.0, 5.0, 6.1]),
        ("es_pull_in_2d", {"pull_in_mode": "displacement_controlled"}, [-0.10, -0.25, -0.33, -0.42]),
    ]
    for topo, spec_dict, vals in cases:
        built = build_electrostatic_force(backend, topo, spec=spec_dict)
        assert built["ok"], built
        mid = built["data"]["model_id"]
        out_dir = tmp_path / topo
        analyzed = analyze_electrostatic_force(
            backend,
            mid,
            sweep_values=vals,
            output_dir=str(out_dir),
            workspace_dir=tmp_path,
        )
        assert analyzed["ok"], analyzed
        assert analyzed["data"]["verification_checks"]["passed"] is True
        assert (out_dir / "es_summary.csv").exists()
        assert (out_dir / "es_curves.png").exists()
        assert (out_dir / "es_dashboard.png").exists()
        script = out_dir / "reproduce_electrostatic_force.py"
        assert script.exists()
        src = script.read_text(encoding="utf-8")
        assert "ElectromechanicalForces" in src
        assert "DeformingDomain" in src
        compile(src, topo, "exec")
        backend.model_close(mid)


def test_published_electrostatic_force_live_verification_csvs() -> None:
    vdir = Path(__file__).resolve().parents[2] / "docs" / "verification"

    def _read(name: str) -> list[dict[str, str]]:
        with (vdir / name).open(encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))

    pp = _read("es-parallel-plate.csv")
    pp_sio2 = _read("es-parallel-plate-sio2.csv")
    checks = _read("es-parallel-plate-checks.csv")
    cant = _read("es-cantilever-3d.csv")
    cant_nomm = _read("es-cantilever-no-moving-mesh.csv")
    cant_off = _read("es-cantilever-official.csv")
    pull = _read("es-pull-in-2d.csv")
    vsweep = _read("es-pull-in-2d-voltage-sweep.csv")

    assert len(pp) == 5 and len(pp_sio2) == 5
    for row in pp:
        assert float(row["fc_rel_error"]) < 1e-6
        assert float(row["dntz_rel_error"]) < 1e-6
        assert float(row["rfz_balance_rel_error"]) < 1e-4
        assert float(row["force_untz_trap_uN"]) == 0.0
    for row_a, row_d in zip(pp, pp_sio2, strict=True):
        assert float(row_d["fc_rel_error"]) < 1e-6
        assert abs(float(row_d["force_fc_uN"]) / float(row_a["force_fc_uN"]) - 3.9) < 1e-6
    assert any(r["check_type"] == "virtual_work_fd" and float(r["rel_error_vs_analytical"]) < 5e-3 for r in checks)

    # Moving mesh negative control misses gap-closure stiffening (>40% tip underprediction at 6.1 V)
    assert len(cant) == 8 and len(cant_nomm) == 8 and len(cant_off) == 8
    assert abs(float(cant[-1]["tip_disp_um"])) > 1.7 * abs(float(cant_nomm[-1]["tip_disp_um"]))
    assert abs(float(cant_nomm[-1]["capacitance_fF"]) - float(cant_nomm[0]["capacitance_fF"])) < 1e-6
    assert abs(float(cant[-1]["capacitance_fF"]) / float(cant_off[-1]["capacitance_fF"]) - 1.0) < 0.01

    # 2D pull-in captures exact fold bifurcation peak within 0.5% of official 63.4868 V
    assert len(pull) == 15 and len(vsweep) == 6
    peak = max(pull, key=lambda r: float(r["voltage_V"]))
    assert abs(float(peak["vrel"]) - (-0.37)) < 1e-6
    assert abs(float(peak["voltage_V"]) - 63.4868) / 63.4868 < 0.005
    assert float(peak["voltage_V"]) > float(pull[0]["voltage_V"])
    assert float(peak["voltage_V"]) > float(pull[-1]["voltage_V"])
