"""A partial selection must never silently apply a material or load to every entity."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from typing import Any

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import ValidationError

from comsol_mcp.backends.live import LiveBackend
from comsol_mcp.backends.mock import MockBackend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.models import SelectionRef
from comsol_mcp.server import create_server


@pytest.mark.parametrize(
    "payload",
    [
        {"entities": [3]},
        {"name": "left"},
        {"entity": [3]},
        {"mode": "all", "name": "left"},
        {"mode": "named"},
        {"mode": "named", "name": " "},
        {"mode": "named", "name": "left", "entities": [1]},
        {"mode": "entities", "entities": [1], "name": "left"},
        {"mode": "entities"},
        {"mode": "entities", "entities": []},
        {"mode": "entities", "entities": [1, 1]},
        {"mode": "entities", "entities": [0]},
        {"mode": "entities", "entities": [-1]},
        {"mode": "entities", "entities": [2**31]},
        {"mode": "entities", "entities": [True]},
        {"mode": "entities", "entities": ["1"]},
        {"mode": "entities", "entities": [1.0]},
    ],
)
def test_reject_ambiguous_or_invalid_selection(payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        SelectionRef.model_validate(payload)


def test_mcp_rejects_entity_ids_without_mode() -> None:
    server = create_server(ComsolMcpConfig(backend="mock"))
    args = {"model_id": "dummy", "tag": "mat1", "selection": {"entities": [3]}}
    with pytest.raises(ToolError, match="mode='entities'"):
        asyncio.run(server.call_tool("material_define", args))


def test_direct_backend_rejection_precedes_changes_and_java_import(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock = MockBackend()
    model_id = mock.model_create("selection")["data"]["model_id"]
    assert mock.physics_add(model_id, "ht", "HeatTransfer")["ok"]
    before = deepcopy(mock.get_model_tree(model_id))
    script = mock.get_model_script(model_id)

    live = LiveBackend(ComsolMcpConfig(backend="live"))
    monkeypatch.setattr(live, "_import_comsol", lambda: pytest.fail("Unexpected COMSOL import"))
    for backend in (mock, live):
        material = backend.material_define(model_id, "mat1", "Test", {}, "steel", entities=[3])
        boundary = backend.boundary_add(
            model_id,
            "ht",
            "temp1",
            "TemperatureBoundary",
            2,
            {"T0": "300[K]"},
            selection_mode="named",
        )
        for result in (material, boundary):
            assert not result["ok"] and "SelectionRef" in result["errors"][0]
    assert mock.get_model_tree(model_id) == before
    assert mock.get_model_script(model_id) == script


def test_default_and_explicit_selections_are_preserved() -> None:
    mock = MockBackend()
    model_id = mock.model_create("selection")["data"]["model_id"]
    material = mock.material_define(model_id, "mat1", "Test", {}, "steel")
    assert material["data"]["material"]["selection"] == SelectionRef().model_dump()
    assert mock.physics_add(model_id, "ht", "HeatTransfer")["ok"]
    assert mock.geom_build(model_id)["ok"]
    for index, selection in enumerate(
        [SelectionRef(mode="named", name="left"), SelectionRef(mode="entities", entities=[2, 5])]
    ):
        result = mock.boundary_add(
            model_id,
            "ht",
            f"temp{index}",
            "TemperatureBoundary",
            2,
            {"T0": "300[K]"},
            selection_mode=selection.mode,
            selection_name=selection.name,
            entities=selection.entities,
        )
        assert result["data"]["boundary"]["selection"] == selection.model_dump()


def test_paging_and_inspection_scope() -> None:
    backend = MockBackend()
    mid = backend.model_create("pages", dim=3)["data"]["model_id"]
    backend.geom_build(mid)
    state = backend._models[mid]
    state.boundary_catalog = [
        {"id": i, "measure": 1, "labels": ["z_max"] if i in (2, 130) else []}
        for i in range(1, 131)
    ]
    assert backend.boundary_inspect(mid)["data"]["next_offset"] == 64
    page = backend.boundary_inspect(mid, offset=128)["data"]
    assert page["matched_entities"] == [129, 130] and page["next_offset"] is None
    end = backend.boundary_inspect(mid, position="z_max", expected_count=2, limit=1)["data"]
    assert end["matched_entities"] == [2, 130] and end["details_truncated"]
    assert not backend.boundary_inspect(mid, offset=130)["ok"]
    assert not backend.boundary_inspect(mid, limit=0)["ok"]
    assert not backend.boundary_inspect(mid, position="x_min")["ok"]
    args = (mid, "top", "Explicit", 2, {"entities": [2]})
    assert not backend.selection_create(*args, inspection_id=page["inspection_id"])["ok"]
    other = backend.model_create("other", dim=3)["data"]["model_id"]
    backend.geom_build(other)
    assert not backend.selection_create(other, *args[1:], inspection_id=end["inspection_id"])["ok"]
    backend.geom_build(mid)
    assert not backend.selection_create(*args, inspection_id=end["inspection_id"])["ok"]


def test_readback_fails_closed() -> None:
    from comsol_mcp.backends.boundaries import verify_readback

    verify_readback([9, 4], [4, 9])
    for actual in ([], [4], [9, 5], [4, 9, 11]):
        with pytest.raises(ValueError, match="readback"):
            verify_readback(actual, [4, 9])


def test_2d_edge_inspection_and_parameter_invalidation() -> None:
    backend = MockBackend()
    mid = backend.model_create("edges", dim=2)["data"]["model_id"]
    backend.geom_build(mid)
    assert not backend.boundary_inspect(mid, position="z_min")["ok"]
    edge = backend.boundary_inspect(mid, position="y_min", expected_count=1)["data"]
    assert edge["dim"] == 1
    backend.param_set(mid, {"width": "3[m]"})
    assert not backend.boundary_inspect(mid)["ok"]
    backend.geom_build(mid)
    assert not backend.selection_create(
        mid, "bottom", "Explicit", 1, {"entities": edge["matched_entities"]},
        inspection_id=edge["inspection_id"],
    )["ok"]
