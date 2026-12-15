"""Inspect finalized geometry and bind selections to one model and geometry revision."""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable
from typing import Any

from comsol_mcp.backends.base_state import BaseModelState
from comsol_mcp.models import SelectionRef, ok_response

Face = dict[str, Any]


def inspect_faces(
    state: BaseModelState,
    count: int,
    read: Callable[[int, int], list[Face]],
    offset: int,
    limit: int,
    position: str | None,
    expected_count: int | None,
    expected_measure: float | None,
    allow_subset: bool = False,
) -> dict[str, Any]:
    if not state.geom_built or state.dim not in (2, 3) or count <= 0:
        raise ValueError("No finalized 2D/3D boundaries. Call geom_build first.")
    if not 1 <= limit <= 256 or not 0 <= offset < count:
        raise ValueError("Use limit 1..256 and an offset inside the boundary catalog.")
    if position is None:
        if expected_count is not None or expected_measure is not None or allow_subset:
            raise ValueError("Coverage checks and allow_subset require a position.")
        end = min(offset + limit, count)
        faces = read(offset, end)
        if len(faces) != end - offset:
            raise ValueError("Incomplete boundary page.")
    else:
        if offset or position not in {
            f"{axis}_{side}" for axis in "xyz"[: state.dim] for side in ("min", "max")
        }:
            raise ValueError("Use a valid axis end and offset=0 for complete coverage.")
        faces = []
        for start in range(0, count, 128):
            stop = min(start + 128, count)
            page = read(start, stop)
            if len(page) != stop - start:
                raise ValueError("Incomplete boundary scan.")
            faces.extend(f for f in page if position in f["labels"])
        end = count
        if not faces:
            raise ValueError(f"No faces matched {position}.")
        if expected_count is not None and len(faces) != expected_count:
            raise ValueError(f"Expected {expected_count} faces at {position}, found {len(faces)}.")
        if (
            not allow_subset
            and len(faces) > 1
            and expected_count is None
            and expected_measure is None
        ):
            raise ValueError(
                f"{len(faces)} faces at {position}. Inspect pages and confirm expected_count "
                "or expected_measure before selecting all of them (or pass allow_subset=True)."
            )
    ids = [f["id"] for f in faces]
    total = math.fsum(f["measure"] for f in faces)
    if not math.isfinite(total) or total <= 0 or len(set(ids)) != len(ids):
        raise ValueError("Invalid boundary measurements or duplicate IDs.")
    if expected_measure is not None and (
        not math.isfinite(expected_measure)
        or expected_measure <= 0
        or not math.isclose(total, expected_measure, rel_tol=1e-5)
    ):
        raise ValueError(
            f"Incomplete {position} coverage: measured {total}, expected {expected_measure}."
        )
    token = uuid.uuid4().hex
    if len(state.inspections) >= 256:
        del state.inspections[next(iter(state.inspections))]
    state.inspections[token] = (frozenset(ids), position is not None and not allow_subset)
    return ok_response(
        {
            "model_id": state.model_id,
            "geom_tag": state.geom_tag,
            "dim": state.dim - 1,
            "total_boundaries": count,
            "next_offset": end if end < count else None,
            "boundaries": faces[:limit],
            "matched_entities": ids,
            "total_measure": total,
            "details_truncated": len(faces) > limit,
            "inspection_id": token,
            "position": position,
        }
    )


def check_faces(
    state: BaseModelState,
    geom_tag: str,
    dim: int,
    selection: SelectionRef,
    inspection_id: str | None,
) -> None:
    if dim != state.dim - 1 or selection.mode != "entities":
        if inspection_id:
            raise ValueError(
                "inspection_id requires numbered boundaries of dimension model_dim - 1."
            )
        return
    if not state.geom_built or geom_tag != state.geom_tag:
        raise ValueError("Build the physics geometry and call boundary_inspect first.")
    ids = set(selection.entities or [])
    if state.dim == 1:
        # boundary_inspect covers 2D/3D faces/edges; 1D point entities come from geom_build.
        if ids <= {f["id"] for f in state.boundary_catalog}:
            return
    if inspection_id is None:
        # Direct Python callers can also use the small catalog returned by geom_build.
        if ids <= {f["id"] for f in state.boundary_catalog}:
            return
    else:
        inspected, exact = state.inspections.get(inspection_id, (frozenset(), False))
        if ids <= inspected and (not exact or ids == inspected):
            return
    raise ValueError("Unknown, stale or mismatched IDs. Call boundary_inspect on this geometry.")


def check_explicit(
    state: BaseModelState, dim: int, params: Face, inspection_id: str | None,
) -> None:
    if str(params.get("entitydim", dim)) != str(dim):
        raise ValueError("entitydim must match entity_dim.")
    if "entities" in params:
        selection = SelectionRef(mode="entities", entities=params["entities"])
        check_faces(state, state.geom_tag, dim, selection, inspection_id)


def verify_readback(actual: list[int], expected: list[int]) -> None:
    if not actual or sorted(actual) != sorted(expected):
        raise ValueError(f"Boundary readback mismatch: expected {expected}, got {actual}.")
