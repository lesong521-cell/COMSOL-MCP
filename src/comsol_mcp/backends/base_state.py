"""Shared model state container used by both LiveBackend and MockBackend."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from comsol_mcp.codegen import ScriptRecorder


@dataclass
class BaseModelState:
    """Common metadata and recorded history for an open COMSOL model."""

    model_id: str
    name: str
    dim: int
    component_tag: str
    geom_tag: str
    recorder: ScriptRecorder
    params: dict[str, str] = field(default_factory=dict)
    primitives: list[dict[str, Any]] = field(default_factory=list)
    operations: list[dict[str, Any]] = field(default_factory=list)
    geom_built: bool = False
    bounds: list[float] = field(default_factory=list)
    domain_catalog: list[dict[str, Any]] = field(default_factory=list)
    boundary_catalog: list[dict[str, Any]] = field(default_factory=list)
    inspections: dict[str, tuple[frozenset[int], bool]] = field(default_factory=dict)
    selections: dict[str, dict[str, Any]] = field(default_factory=dict)
    materials: list[dict[str, Any]] = field(default_factory=list)
    physics: dict[str, dict[str, Any]] = field(default_factory=dict)
    multiphysics: list[dict[str, Any]] = field(default_factory=list)
    mesh: dict[str, Any] = field(default_factory=lambda: {"built": False})
    studies: list[dict[str, Any]] = field(default_factory=list)
    solved: bool = False

    def invalidate_mesh(self) -> None:
        self.mesh = {"built": False}
        self.solved = False

    def invalidate_geometry(self) -> None:
        self.geom_built = False
        self.domain_catalog.clear()
        self.boundary_catalog.clear()
        self.inspections.clear()
        self.invalidate_mesh()

    def to_summary(self) -> dict[str, Any]:
        """Return compact summary dict for model_list."""
        return {
            "model_id": self.model_id,
            "name": self.name,
            "dim": self.dim,
            "solved": self.solved,
            "physics_count": len(self.physics),
        }

    def to_tree(self) -> dict[str, Any]:
        """Return full JSON-serializable model tree snapshot."""
        return {
            "model_id": self.model_id,
            "name": self.name,
            "dim": self.dim,
            "component_tag": self.component_tag,
            "geom_tag": self.geom_tag,
            "params": dict(self.params),
            "geometry": {
                "built": self.geom_built,
                "primitives": list(self.primitives),
                "operations": list(self.operations),
                "bounds": list(self.bounds),
                "domains": list(self.domain_catalog),
                "boundaries": list(self.boundary_catalog),
            },
            "selections": dict(self.selections),
            "materials": list(self.materials),
            "physics": list(self.physics.values()),
            "multiphysics": list(self.multiphysics),
            "mesh": dict(self.mesh),
            "studies": list(self.studies),
            "solved": self.solved,
        }
