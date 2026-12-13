"""Unit tests for standalone mph ScriptRecorder and async JobManager."""

from __future__ import annotations

import time

from comsol_mcp.codegen import ScriptRecorder
from comsol_mcp.jobs import JobManager
from comsol_mcp.models import ok_response


def test_script_recorder_generates_client_server_mph_script() -> None:
    rec = ScriptRecorder(model_name="Heatsink", dim=3)
    rec.record_params({"L": "0.1 [m]"})
    rec.record_primitive("Block", "blk1", {"size": ["L", "L", "L"]})
    rec.record_geom_build()
    rec.record_selection("sel_left", "Explicit", {"entities": [1], "entitydim": "2"})
    rec.record_material("mat1", "Aluminum", {"density": "2700 [kg/m^3]"}, "all")
    rec.record_physics("ht", "HeatTransfer", "geom1")
    rec.record_physics("solid", "SolidMechanics", "geom1")
    rec.record_boundary(
        "solid",
        "load1",
        "BoundaryLoad",
        2,
        {"forceReferenceArea": ["0", "0", "-1e5[Pa]"]},
        "entities",
        entities=[6],
    )
    rec.record_thermal_expansion("solid", tag="tef1", dim=3, tref="300 [K]", temp_expr="T")
    rec.record_mesh(
        "mesh1",
        hmax="0.01 [m]",
        preset_hauto=5,
        local_refinements=[{"tag": "loc1", "hmax": "0.002 [m]", "selection_name": "sel_left"}],
    )
    rec.record_study_solve("std1", "Stationary", step_params={"useparam": True})

    script = rec.render()
    compile(script, "<codegen>", "exec")
    assert "mph.option('session', 'client-server')" in script
    assert "comp = j.component().create('comp1', True)" in script
    assert "mat_mat1.propertyGroup('def')" in script
    assert script.index("sel_sel_left.set('entitydim', '2')") < script.index(
        "sel_sel_left.set(jpype.JArray(jpype.JInt, 1)([1]))"
    )
    assert "jpype.JArray(jpype.JString, 1)(['0', '0', '-1e5[Pa]'])" in script
    assert "lemm_solid.create('tef1', 'ThermalExpansion', 3)" in script
    assert "tef_tef1.set('minput_strainreferencetemperature', '300 [K]')" in script
    assert "loc_loc1 = mesh.create('loc1', 'Size')" in script
    assert "if 'mesh1' in map(str, comp.mesh().tags())" in script
    assert "if 'el1' not in mesh_tags and not any(" in script
    assert "mesh.feature(t).getType()" in script
    assert "if 'std1' in map(str, j.study().tags())" in script
    assert "step = std.feature(step_tags[0])" in script
    assert "std.label('std1')" in script
    assert "step.set('useparam', jpype.JBoolean(True))" in script
    assert "pymodel.solve(study_node)" in script


def test_script_recorder_generates_electrolyzer_multistep_script() -> None:
    rec = ScriptRecorder(model_name="Electrolyzer1D", dim=1)
    rec.record_params({"L1": "200e-6 [m]", "E_cell": "1.8 [V]"})
    rec.record_primitive("Interval", "i1", {"specify": "coord", "coord": ["0", "L1"]})
    rec.record_geom_build()
    rec.record_material("mat1", "KOH", {"density": "1280 [kg/m^3]", "sigmal": "60 [S/m]"}, "all")
    rec.record_physics(
        "we",
        "WaterElectrolyzer",
        "geom1",
        properties={"DefaultElectrodeReactionSettings": {"ChargeCarryingIon": "Hydroxide"}},
    )
    rec.record_boundary(
        "we",
        "pot1",
        "ElectricPotential",
        0,
        {"phisbnd": "E_cell"},
        "entities",
        entities=[2],
        parent_feature="ecph1",
        mode="create",
    )
    rec.record_boundary(
        "we",
        "h2er1",
        "H2ElectrodeReaction",
        0,
        {"i0_ref": "10 [A/m^2]"},
        None,
        parent_feature="h2es1",
        mode="update",
    )
    rec.record_coupling(
        "ech1",
        "ElectrochemicalHeating",
        {"ECHeat_physics": "we", "Heat_physics": "ht"},
    )
    rec.record_mesh("mesh1", preset_hauto=4, element_type="Edge")
    rec.record_study_solve(
        "std1",
        "Stationary",
        steps=[
            {"tag": "cdi", "type": "CurrentDistributionInitialization", "params": {}},
            {"tag": "stat", "type": "Stationary", "params": {}},
        ],
    )
    script = rec.render()
    compile(script, "<electrolyzer_codegen>", "exec")
    assert "ElectrolyteConductivity" in script
    assert "phys_we.prop('DefaultElectrodeReactionSettings').set('ChargeCarryingIon', 'Hydroxide')" in script
    assert "parent_we_ecph1 = phys_we.feature('ecph1')" in script
    assert "parent_we_h2es1.feature('h2er1')" in script
    assert "comp.multiphysics().create('ech1', 'ElectrochemicalHeating', 'geom1')" in script
    assert "mesh.create('el1', 'Edge')" in script
    assert "std.create('cdi', 'CurrentDistributionInitialization')" in script
    assert "std.create('stat', 'Stationary')" in script
    assert "pymodel.solve(study_node)" in script


def test_job_manager_runs_async_and_tracks_failure() -> None:
    jm = JobManager()
    try:
        rec_ok = jm.submit("m1", "std1", lambda: ok_response({"solved": True}))
        for _ in range(40):
            st = jm.get_status(rec_ok.job_id)
            if st and st["status"] in {"succeeded", "failed"}:
                break
            time.sleep(0.02)
        st = jm.get_status(rec_ok.job_id)
        assert st is not None
        assert st["status"] == "succeeded"
        assert st["result"]["data"]["solved"] is True

        def _boom() -> dict[str, object]:
            raise RuntimeError("solver diverged")

        rec_fail = jm.submit("m1", "std2", _boom)  # type: ignore[arg-type]
        for _ in range(40):
            st2 = jm.get_status(rec_fail.job_id)
            if st2 and st2["status"] in {"succeeded", "failed"}:
                break
            time.sleep(0.02)
        st2 = jm.get_status(rec_fail.job_id)
        assert st2 is not None
        assert st2["status"] == "failed"
        assert "solver diverged" in (st2["error"] or "")
    finally:
        jm.shutdown()
