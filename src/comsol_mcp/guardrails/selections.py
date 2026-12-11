"""Selection parameter normalization guardrails for COMSOL Java API."""

from __future__ import annotations

from typing import Any

SELECTION_KIND_MAP: dict[str, str] = {
    "box": "Box",
    "boxselection": "Box",
    "ball": "Ball",
    "ballselection": "Ball",
    "cylinder": "Cylinder",
    "cylinderselection": "Cylinder",
    "explicit": "Explicit",
    "explicitselection": "Explicit",
    "adjacent": "Adjacent",
    "adjacentselection": "Adjacent",
    "union": "Union",
    "unionselection": "Union",
    "difference": "Difference",
    "differenceselection": "Difference",
    "intersection": "Intersection",
    "intersectionselection": "Intersection",
}


def normalize_selection_kind(kind: str) -> tuple[str, list[str]]:
    """Strip erroneous '*Selection' suffixes required by COMSOL 6.x Java API."""
    warnings: list[str] = []
    raw = kind.strip()
    canonical = SELECTION_KIND_MAP.get(raw.lower())
    if canonical is None:
        return raw, warnings

    if canonical != raw:
        warnings.append(
            f"Normalized selection kind '{raw}' to '{canonical}' "
            "(COMSOL 6.x rejects the '*Selection' suffix)."
        )
    return canonical, warnings


def normalize_selection_params(
    kind: str,
    entity_dim: int,
    params: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    """Coerce entitydim to string and remap known property mistakes (e.g. radius -> r)."""
    warnings: list[str] = []
    normalized = dict(params)

    # COMSOL JPype overloads fail when entitydim is passed as an int.
    if "entitydim" in normalized and not isinstance(normalized["entitydim"], str):
        normalized["entitydim"] = str(normalized["entitydim"])
        warnings.append("Coerced selection property 'entitydim' to string for JPype safety.")
    elif kind in {"Box", "Ball", "Cylinder", "Explicit"} and "entitydim" not in normalized:
        normalized["entitydim"] = str(entity_dim)

    if kind == "Ball" and "radius" in normalized and "r" not in normalized:
        normalized["r"] = normalized.pop("radius")
        warnings.append("Mapped Ball selection property 'radius' to COMSOL API property 'r'.")

    return normalized, warnings
