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
