"""COMSOL Java API guardrails for tags, selections, expressions, and preflight checks."""

from comsol_mcp.guardrails.expressions import check_unit_hint, lint_expression
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.guardrails.registry import (
    MATERIAL_PRESETS,
    PHYSICS_ALIASES,
    STUDY_TYPES,
    VERIFIED_BOUNDARY_FEATURES,
    VERIFIED_PHYSICS,
    export_verified_tags_doc,
    get_material_preset,
    validate_boundary_tag,
    validate_physics_tag,
)
from comsol_mcp.guardrails.selections import normalize_selection_kind, normalize_selection_params

__all__ = [
    "MATERIAL_PRESETS",
    "PHYSICS_ALIASES",
    "STUDY_TYPES",
    "VERIFIED_BOUNDARY_FEATURES",
    "VERIFIED_PHYSICS",
    "check_unit_hint",
    "export_verified_tags_doc",
    "get_material_preset",
    "lint_expression",
    "normalize_selection_kind",
    "normalize_selection_params",
    "run_preflight",
    "validate_boundary_tag",
    "validate_physics_tag",
]
