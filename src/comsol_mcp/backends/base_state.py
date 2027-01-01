"""Shared model state container used by both LiveBackend and MockBackend."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from comsol_mcp.codegen import ScriptRecorder
from comsol_mcp.security import validate_tag


def normalize_auxiliary_sweep(
    step_type: str,
    sweep: dict[str, Any],
    defined_params: Iterable[str],
) -> dict[str, Any]:
    """Validate and normalize an auxiliary_sweep specification for Stationary study steps."""
    if step_type != "Stationary":
        raise ValueError("auxiliary_sweep is only supported on Stationary study steps.")
    if not isinstance(sweep, dict):
        raise ValueError("auxiliary_sweep must be an object.")
    param = validate_tag(str(sweep.get("param", "")), "auxiliary_sweep.param")
    known = {str(p) for p in defined_params}
    if param not in known:
        raise ValueError(
            f"auxiliary_sweep parameter '{param}' is not defined in model parameters (call param_set first)."
        )
    raw_vals = sweep.get("values")
    if not isinstance(raw_vals, list) or not raw_vals:
        raise ValueError("auxiliary_sweep.values must be a non-empty list of finite numbers.")
    clean_vals: list[float] = []
    for item in raw_vals:
        if isinstance(item, bool):
            raise ValueError("auxiliary_sweep.values cannot contain booleans.")
        try:
            fval = float(item)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid auxiliary_sweep value {item!r}.") from exc
        if not math.isfinite(fval):
            raise ValueError(f"auxiliary_sweep values must be finite (got {item!r}).")
        clean_vals.append(fval)

    continuation = str(sweep.get("continuation", "last")).strip().lower()
    if continuation not in {"last", "manual", "off"}:
        raise ValueError("auxiliary_sweep.continuation must be 'last', 'manual', or 'off'.")
    unit = str(sweep["unit"]).strip() if sweep.get("unit") is not None else None
    if unit == "":
        unit = None
    return {
        "param": param,
        "values": clean_vals,
        "unit": unit,
        "continuation": continuation,
    }


@dataclass
class BaseModelState:
    """Common metadata and recorded history for an open COMSOL model."""

    model_id: str
    name: str
    dim: int
    component_tag: str
    geom_tag: str
    recorder: ScriptRecorder
    axisymmetric: bool = False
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
    common_features: list[dict[str, Any]] = field(default_factory=list)
    component_couplings: list[dict[str, Any]] = field(default_factory=list)
    coord_systems: list[dict[str, Any]] = field(default_factory=list)
    mesh: dict[str, Any] = field(default_factory=lambda: {"built": False})
    studies: list[dict[str, Any]] = field(default_factory=list)
    solved: bool = False
    electrolyzer_meta: dict[str, Any] | None = None
    air_cathode_meta: dict[str, Any] | None = None
    pv_module_meta: dict[str, Any] | None = None
    electrostatic_force_meta: dict[str, Any] | None = None
    electromagnetics_meta: dict[str, Any] | None = None
    lithium_plating_meta: dict[str, Any] | None = None
    ultrasonic_ndt_meta: dict[str, Any] | None = None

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
        tree: dict[str, Any] = {
            "model_id": self.model_id,
            "name": self.name,
            "dim": self.dim,
            "axisymmetric": self.axisymmetric,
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
            "common_features": list(self.common_features),
            "component_couplings": list(self.component_couplings),
            "coord_systems": list(self.coord_systems),
            "mesh": dict(self.mesh),
            "studies": list(self.studies),
            "solved": self.solved,
        }
        if self.electrolyzer_meta is not None:
            tree["electrolyzer_meta"] = dict(self.electrolyzer_meta)
        if self.air_cathode_meta is not None:
            tree["air_cathode_meta"] = dict(self.air_cathode_meta)
        if self.pv_module_meta is not None:
            tree["pv_module_meta"] = dict(self.pv_module_meta)
        if self.electrostatic_force_meta is not None:
            tree["electrostatic_force_meta"] = dict(self.electrostatic_force_meta)
        if self.electromagnetics_meta is not None:
            tree["electromagnetics_meta"] = dict(self.electromagnetics_meta)
        if self.lithium_plating_meta is not None:
            tree["lithium_plating_meta"] = dict(self.lithium_plating_meta)
        if self.ultrasonic_ndt_meta is not None:
            tree["ultrasonic_ndt_meta"] = dict(self.ultrasonic_ndt_meta)
        return tree
