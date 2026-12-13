"""Model semantics and script replay are testable without a licensed workstation."""

import asyncio
import json
from unittest.mock import Mock

import pytest

from comsol_mcp.backends.mock import MockBackend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.guardrails.couplings import read_coupling
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.server import create_server
from comsol_mcp.versions import COMSOL_VERSIONS


@pytest.mark.parametrize("version", COMSOL_VERSIONS)
def test_joule_bindings_and_replay(version: str) -> None:
    backend = MockBackend(ComsolMcpConfig(backend="mock", comsol_version=version, cores=2))
    mid = backend.model_create("Test")["data"]["model_id"]
    assert (
        backend.physics_add(mid, "current", "ElectricCurrents")["data"]["physics"]["interface"]
        == "ConductiveMedia"
    )
    assert backend.physics_add(mid, "temp", "HeatTransfer")["ok"]
    assert backend.multiphysics_add(mid, "emh", "JouleHeating")["ok"]
    entry = backend.get_model_tree(mid)["multiphysics"][0]
    assert entry["options"] == {"EMHeat_physics": "current", "Heat_physics": "temp"}
    script = backend.get_model_script(mid)
    compile(script, "<joule>", "exec")
    assert f"mph.start(version='{version}', cores=2)" in script
    assert "comp.multiphysics().create('emh', 'ElectromagneticHeating', 'geom1')" in script
    assert "mp_emh.set('Heat_physics', 'temp')" in script
    assert "mp_emh.set('EMHeat_physics', 'current')" in script
    assert not backend.multiphysics_add(mid, "emh", "JouleHeating")["ok"]
    assert backend.get_model_script(mid) == script


def test_coupling_requires_unambiguous_correct_interfaces() -> None:
    b = MockBackend()
    mid = b.model_create("Test")["data"]["model_id"]
    for tag, interface in [("es", "Electrostatics"), ("a", "ec"), ("b", "ec"), ("t", "ht")]:
        assert b.physics_add(mid, tag, interface)["ok"]
    previous = b.get_model_script(mid)
    for options in (
        {},
        {"ec_tag": "es"},
        {"ec_tag": "a", "EMHeat_physics": "b"},
        {"ec_tag": "bad tag"},
        {"ec_tag": "a", "heat_tag": "other"},
    ):
        assert not b.multiphysics_add(mid, "emh", "JouleHeating", options)["ok"]
    assert not b.multiphysics_add(mid, "tef", "ThermalExpansion", {"solid_tag": "a"})["ok"]
    assert not b.multiphysics_add(mid, "asb", "AcousticStructureBoundary")["ok"]
    assert b.get_model_script(mid) == previous
    assert not b.get_model_tree(mid)["multiphysics"]
    result = b.multiphysics_add(mid, "emh", "JouleHeating", {"ec_tag": "b"})
    assert result["ok"]
    assert result["data"]["multiphysics"]["options"]["EMHeat_physics"] == "b"


def test_native_coupling_and_replay_are_preserved() -> None:
    b = MockBackend()
    mid = b.model_create("Test")["data"]["model_id"]
    result = b.multiphysics_add(mid, "raw", "CustomCoupling", {"custom": ["a", "b"]})
    assert result["ok"] and result["warnings"]
    script = b.get_model_script(mid)
    compile(script, "<native>", "exec")
    assert "'CustomCoupling'" in script
    assert "mp_raw.set('custom', jpype.JArray(jpype.JString" in script


def test_preflight_empty_inactive_and_unknown_selections() -> None:
    b = MockBackend()
    mid = b.model_create("Test")["data"]["model_id"]
    b.physics_add(mid, "flow", "spf")
    b.physics_add(mid, "ht", "htf")
    result = b.multiphysics_add(mid, "nitf", "NonisothermalFlow")
    assert result["data"]["multiphysics"]["options"] == {
        "Fluid_physics": "flow",
        "Heat_physics": "ht",
    }
    tree = b.get_model_tree(mid)
    node = tree["multiphysics"][0]
    node["selected_entities"] = 0
    assert any("empty selection" in msg for msg in run_preflight(tree)[0])
    node["active"] = False
    blocking, warnings = run_preflight(tree)
    assert not any("empty selection" in msg for msg in blocking)
    assert any("inactive" in msg for msg in warnings)
    node.update(active=True, selected_entities=None)
    assert not any("empty selection" in msg for msg in run_preflight(tree)[0])


def test_mcp_resource_and_java_export_in_mock_mode() -> None:
    server = create_server(ComsolMcpConfig(backend="mock", comsol_version="6.2"))

    async def check() -> None:
        content = list(await server.read_resource("comsol://api/capabilities"))[0].content
        report = json.loads(content)
        assert report["requested_version"] == "6.2"
        assert report["couplings"]["JouleHeating"]["java_type"] == "ElectromagneticHeating"
        assert list(report["evidence"]) == ["6.4.0.293 Windows"]
        created = await server.call_tool("model_create", {"name": "MockModel"})
        mid = created[1]["data"]["model_id"]
        result = await server.call_tool(
            "model_manage", {"action": "export_java", "model_id": mid, "path": "Bar.java"}
        )
        assert "live COMSOL" in str(result)

    asyncio.run(check())


def test_unreadable_binding_and_selection_are_unknown_not_verified() -> None:
    node = Mock()
    node.tag.return_value = "emh"
    node.getType.return_value = "ElectromagneticHeating"
    node.properties.return_value = ["Heat_physics"]
    node.getString.side_effect = lambda key: {"Heat_physics": "ht"}[key]
    node.selection.side_effect = RuntimeError("unavailable")
    observed = read_coupling(node, ("EMHeat_physics", "Heat_physics"))
    assert observed["partial"] is True
    assert observed["options"] == {"Heat_physics": "ht"}
    assert observed["selected_entities"] is None


def test_acoustic_structure_uses_java_binding_names() -> None:
    b = MockBackend()
    mid = b.model_create("Interface")["data"]["model_id"]
    b.physics_add(mid, "air", "PressureAcoustics")
    b.physics_add(mid, "wall", "SolidMechanics")
    result = b.multiphysics_add(mid, "asb", "AcousticStructure")
    assert result["ok"]
    node = result["data"]["multiphysics"]
    assert node["java_type"] == "AcousticStructureBoundary"
    assert node["options"] == {"Acoustics_physics": "air", "Structure_physics": "wall"}
    assert result["warnings"]


@pytest.mark.parametrize("mode", ["FullyCoupled", "FluidLoading", "VelocityTransmission"])
def test_fsi_readback_and_preflight(mode: str) -> None:
    node = Mock()
    node.tag.return_value = "fsi1"
    node.getType.return_value = "FluidStructureInteractionBC"
    node.properties.return_value = []
    node.isActive.return_value = True
    opts = {"Fluid_physics": "spf", "Structure_physics": "solid", "CouplingType": mode}
    node.getString.side_effect = opts.__getitem__
    node.selection.return_value.entities.return_value = [4, 6, 9, 10]
    mp = read_coupling(node)
    assert mp["options"] == opts and mp["selected_entities"] == 4
    tree = {
        "component_tag": "comp1", "geometry": {"built": True}, "mesh": {"built": True},
        "materials": [{}], "physics": [{"tag": "spf"}, {"tag": "solid"}],
        "multiphysics": [mp],
    }
    assert not run_preflight(tree)[0]
    mp["selected_entities"] = 0
    assert any("empty selection" in msg for msg in run_preflight(tree)[0])
    mp.update(selected_entities=None)
    assert any("unverified" in msg for msg in run_preflight(tree)[1])
    mp["options"]["Structure_physics"] = "missing"
    assert any("Structure_physics" in msg for msg in run_preflight(tree)[0])
    mp.update(active=False)
    assert not run_preflight(tree)[0]


def test_electrochemical_heating_coupling_and_replay() -> None:
    b = MockBackend()
    mid = b.model_create("ElectrolyzerCoupled")["data"]["model_id"]
    assert b.physics_add(mid, "we", "pemwe")["data"]["physics"]["interface"] == "WaterElectrolyzer"
    assert b.physics_add(mid, "ht", "HeatTransfer")["ok"]
    res = b.multiphysics_add(mid, "ech1", "ElectrochemicalHeating")
    assert res["ok"], res
    mp = res["data"]["multiphysics"]
    assert mp["java_type"] == "ElectrochemicalHeating"
    assert mp["options"] == {"ECHeat_physics": "we", "Heat_physics": "ht"}
    script = b.get_model_script(mid)
    compile(script, "<electrochemical_heating>", "exec")
    assert "comp.multiphysics().create('ech1', 'ElectrochemicalHeating', 'geom1')" in script
    assert "mp_ech1.set('ECHeat_physics', 'we')" in script
    assert "mp_ech1.set('Heat_physics', 'ht')" in script
