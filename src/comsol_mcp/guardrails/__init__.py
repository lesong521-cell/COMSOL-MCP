"""COMSOL Java API guardrails for tags, selections, expressions, and preflight checks."""

from comsol_mcp.guardrails.expressions import check_unit_hint, lint_expression
from comsol_mcp.guardrails.preflight import run_preflight
from comsol_mcp.guardrails.registry import (
    MATERIAL_PRESETS,
    MATERIAL_PROPERTY_GROUP_LABELS,
    PHYSICS_ALIASES,
    STUDY_TYPES,
    VERIFIED_BOUNDARY_FEATURES,
    VERIFIED_MULTIPHYSICS,
    VERIFIED_PHYSICS,
    boundary_property_target,
    export_verified_tags_doc,
    get_material_preset,
    material_property_groups,
    normalize_feature_properties,
    normalize_material_properties,
    normalize_physics_properties,
    validate_boundary_tag,
    validate_physics_tag,
)
from comsol_mcp.guardrails.selections import normalize_selection_kind, normalize_selection_params

__all__ = [
    "MATERIAL_PRESETS",
    "MATERIAL_PROPERTY_GROUP_LABELS",
    "PHYSICS_ALIASES",
    "STUDY_TYPES",
    "VERIFIED_BOUNDARY_FEATURES",
    "VERIFIED_MULTIPHYSICS",
    "VERIFIED_PHYSICS",
    "boundary_property_target",
    "check_unit_hint",
    "export_verified_tags_doc",
    "get_material_preset",
    "lint_expression",
    "material_property_groups",
    "normalize_feature_properties",
    "normalize_material_properties",
    "normalize_physics_properties",
    "normalize_selection_kind",
    "normalize_selection_params",
    "run_preflight",
    "validate_boundary_tag",
    "validate_physics_tag",
]
