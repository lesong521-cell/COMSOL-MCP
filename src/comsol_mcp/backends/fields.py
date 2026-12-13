"""Select a solved MPh dataset and keep nodal fields aligned with their coordinates."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass(frozen=True)
class SolutionDataset:
    node: Any
    dataset_tag: str
    solution_tag: str
    study_tag: str
    stored: bool = False

    def describe(self) -> dict[str, Any]:
        info: dict[str, Any] = {
            "dataset_tag": self.dataset_tag,
            "solution_tag": self.solution_tag,
            "study_tag": self.study_tag,
        }
        if self.stored:
            info["stored"] = True
        return info


def _stored_solution_tags(model: Any, sol_tags: set[str]) -> set[str]:
    """Identify sub-solutions created by StoreSolution (e.g. initialization steps)."""
    stored: set[str] = set()
    for tag in sol_tags:
        try:
            sol = model.java.sol(tag)
            ftags = [str(ft) for ft in sol.feature().tags()]
        except Exception:
            continue
        for ftag in ftags:
            try:
                feat = sol.feature(ftag)
                if str(feat.getType()) == "StoreSolution":
                    target = str(feat.getString("sol") or "").strip()
                    if target:
                        stored.add(target)
            except Exception:
                continue
    return stored


def solution_datasets(model: Any) -> list[SolutionDataset]:
    """List direct, nonempty solution datasets. Derived plots cannot be evaluated by MPh."""
    datasets = []
    tags = set(map(str, model.java.sol().tags()))
    stored_tags = _stored_solution_tags(model, tags)
    for node in model / "datasets":
        if node.type() != "Solution":
            continue
        tag = str(node.property("solution"))
        if tag not in tags:
            continue
        sol = model.java.sol(tag)
        if not sol.isEmpty():
            datasets.append(
                SolutionDataset(
                    node,
                    str(node.tag()),
                    tag,
                    str(sol.study()),
                    stored=(tag in stored_tags),
                )
            )
    return datasets


def select_dataset(
    model: Any, dataset_tag: str | None, latest_study: str | None
) -> SolutionDataset:
    """MPh's default can still point to the first study after another one solves."""
    available = solution_datasets(model)
    if dataset_tag is not None:
        matches = [ds for ds in available if ds.dataset_tag == dataset_tag]
    elif latest_study is not None:
        matches = [ds for ds in available if ds.study_tag == latest_study]
        if len(matches) > 1:
            primary = [ds for ds in matches if not ds.stored]
            if len(primary) == 1:
                matches = primary
    else:
        matches = available
    if len(matches) != 1:
        choices = [ds.describe() for ds in available]
        raise ValueError(
            f"Expected one solved dataset, found {len(matches)}. "
            f"Specify dataset_tag from model_manage(action='inspect'). Available: {choices}"
        )
    return matches[0]


def _real_array(data: Any, name: str) -> np.ndarray:
    arr = np.asarray(data)
    if arr.size == 0 or arr.ndim not in (1, 2):
        raise ValueError(f"Expected a nonempty scalar nodal field for '{name}', got {arr.shape}.")
    if np.iscomplexobj(arr):
        if np.any(arr.imag != 0):
            raise ValueError(f"'{name}' is complex. Select abs(), real() or imag() explicitly.")
        arr = arr.real
    return np.asarray(arr, dtype=float)


def evaluate_nodes(
    model: Any,
    dim: int,
    dataset: SolutionDataset,
    expr: str,
    unit: str | None,
    solution_index: int | None,
) -> tuple[np.ndarray, np.ndarray]:
    if solution_index is not None and (type(solution_index) is not int or solution_index < 1):
        raise ValueError("solution_index must be a positive integer (1-based).")
    info = model.java.sol(dataset.solution_tag).getSolutioninfo()
    if len(info.getOuterSolnum()) > 1:
        raise ValueError(
            "This dataset contains multiple outer solutions. Select a single sweep case "
            "in COMSOL or solve each parameter value independently."
        )
    # MPh 1.4 slices the full array before removing the temporary evaluation
    # node. Validate the index first so an invalid request leaves no such node.
    if solution_index is not None and solution_index > len(info.getSolnum(1, True)):
        raise ValueError(f"solution_index {solution_index} is out of range.")
    inner = [solution_index] if solution_index is not None else None

    # A separate Eval for each coordinate can sample a different point set
    # along internal boundaries. Request the field and coordinates together.
    axes = list("xyz"[:dim])
    units = [unit, *(["m"] * dim)] if unit else None
    raw = model.evaluate([expr, *axes], units, dataset=dataset.node, inner=inner)
    values = _real_array(raw[0], expr)
    columns = []
    for axis, column in zip(axes, raw[1:], strict=True):
        coords = _real_array(column, axis)
        if coords.shape != values.shape and coords.shape != values.shape[-1:]:
            raise ValueError(
                f"Inconsistent nodal shapes: {axis} {coords.shape}, {expr} {values.shape}."
            )
        # Pair final-frame statistics, probes and exports with that same frame's mesh.
        columns.append(coords[-1] if coords.ndim == 2 else coords)
    points = np.column_stack(columns)
    if not np.isfinite(points).all():
        raise ValueError("Nodal coordinates must be finite.")
    return points, values
