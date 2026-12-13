"""Shared post-processing, nearest-node probing, CSV export, and matplotlib PNG rendering."""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def file_sha256(path: Path) -> str:
    """Return lowercase SHA-256 hex digest of a regular file."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def backup_existing_file(target: Path) -> Path | None:
    """Create a timestamped `.bak-YYYYMMDD-HHMMSS` copy before overwriting an existing file."""
    if not target.exists() or not target.is_file():
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate = target.with_name(f"{target.stem}.bak-{stamp}{target.suffix}")
    counter = 1
    while candidate.exists():
        candidate = target.with_name(f"{target.stem}.bak-{stamp}-{counter}{target.suffix}")
        counter += 1
    shutil.copy2(target, candidate)
    return candidate


def model_tree_fingerprint(tree: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 provenance fingerprint for the current model state."""
    geom = tree.get("geometry") or {}
    payload = {
        "params": tree.get("params") or {},
        "primitives": geom.get("primitives") or [],
        "operations": geom.get("operations") or [],
        "materials": tree.get("materials") or [],
        "physics": tree.get("physics") or [],
        "multiphysics": tree.get("multiphysics") or [],
        "mesh": tree.get("mesh") or {},
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def flatten_latest_timestep(values: np.ndarray) -> tuple[np.ndarray, int]:
    """Return 1D nodal values (using the final timestep if transient) and timestep count."""
    arr = np.asarray(values, dtype=float)
    if arr.ndim == 1:
        return arr, 1
    if arr.ndim == 2:
        return arr[-1], arr.shape[0]
    flat = arr.reshape(-1, arr.shape[-1])
    return flat[-1], flat.shape[0]


def compute_field_stats_and_probes(
    coords: np.ndarray,
    values: np.ndarray,
    points: list[list[float]] | None = None,
    stats_only: bool = False,
) -> dict[str, Any]:
    """Compute summary statistics and nearest-node probes on nodal field arrays."""
    arr = np.asarray(values, dtype=float)
    latest, n_steps = flatten_latest_timestep(arr)

    finite = latest[np.isfinite(latest)]
    stats: dict[str, float | int | None]
    if finite.size == 0:
        stats = {"min": None, "max": None, "mean": None, "std": None, "finite_nodes": 0}
    else:
        stats = {
            "min": float(np.min(finite)),
            "max": float(np.max(finite)),
            "mean": float(np.mean(finite)),
            "std": float(np.std(finite)),
            "finite_nodes": int(finite.size),
        }

    payload: dict[str, Any] = {
        "shape": list(arr.shape),
        "timesteps": n_steps,
        "nodes": int(latest.shape[0]),
        "stats": stats,
    }

    if points and not stats_only:
        dim = coords.shape[1]
        finite_idx = np.flatnonzero(np.isfinite(latest))
        candidate_idx = finite_idx if finite_idx.size > 0 else np.arange(coords.shape[0])
        candidate_coords = coords[candidate_idx]
        probes: list[dict[str, Any]] = []
        for pt in points:
            target = np.asarray(pt, dtype=float)
            if target.shape != (dim,) or not np.isfinite(target).all():
                raise ValueError(f"Each probe must have exactly {dim} finite coordinates.")
            dists = np.linalg.norm(candidate_coords - target, axis=1)
            local_idx = int(np.argmin(dists))
            idx = int(candidate_idx[local_idx])
            entry: dict[str, Any] = {
                "requested": [float(v) for v in pt],
                "nearest_node": idx,
                "nearest_coords": [float(v) for v in coords[idx]],
                "distance": float(dists[local_idx]),
                "value": float(latest[idx]) if np.isfinite(latest[idx]) else None,
            }
            if arr.ndim == 2 and arr.shape[0] > 1:
                entry["time_series"] = [
                    float(v) if np.isfinite(v) else None for v in arr[:, idx]
                ]
            probes.append(entry)
        payload["probes"] = probes

    return payload


def export_field_csv(
    coords: np.ndarray,
    values: np.ndarray,
    output_path: str,
    expr: str,
) -> dict[str, Any]:
    """Export nodal coordinates and latest field values to UTF-8 CSV."""
    latest, _ = flatten_latest_timestep(values)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    dim = coords.shape[1]
    axis_cols = ["x", "y", "z"][:dim]
    header = [*axis_cols, expr]

    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        for idx in range(coords.shape[0]):
            row = [f"{float(coords[idx, d]):.8g}" for d in range(dim)]
            row.append(f"{float(latest[idx]):.8g}")
            writer.writerow(row)

    return {
        "output_path": str(out.resolve()),
        "format": "csv",
        "rows": int(coords.shape[0]),
        "columns": header,
        "sha256": file_sha256(out),
    }


def _choose_colormap(expr: str) -> str:
    """Pick a domain-appropriate matplotlib colormap for the physical field expression."""
    key = expr.strip().lower()
    if key in {"t", "temperature", "ht.t"}:
        return "inferno"
    if any(
        tok in key
        for tok in ("phil", "phis", "il", "is", "itot", "norm", "spf", "fp", "acpr", "v", "es.v")
    ):
        return "turbo"
    return "viridis"


def export_field_png(
    coords: np.ndarray,
    values: np.ndarray,
    output_path: str,
    expr: str,
    unit: str | None = None,
    slice_axis: str | None = None,
    slice_value: float | None = None,
) -> dict[str, Any]:
    """Render a 1D profile or 2D slice contour/scatter PNG from 1D, 2D, or 3D nodal data."""
    latest, _ = flatten_latest_timestep(values)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    dim = coords.shape[1]
    if dim == 1:
        px = coords[:, 0]
        finite_mask = np.isfinite(px) & np.isfinite(latest)
        px = px[finite_mask]
        pz = latest[finite_mask]
        order = np.argsort(px)
        px = px[order]
        pz = pz[order]

        fig, ax = plt.subplots(figsize=(6.4, 4.2), dpi=140)
        try:
            ax.plot(px, pz, linewidth=2.2, color="#0f766e")
            ax.set_xlabel("x [m]")
            ax.set_ylabel(f"{expr} [{unit}]" if unit else expr)
            ax.set_title(f"{expr} 1D profile")
            ax.grid(True, linestyle="--", alpha=0.35)
            fig.tight_layout()
            fig.savefig(out, format="png")
        finally:
            plt.close(fig)

        return {
            "output_path": str(out.resolve()),
            "format": "png",
            "points_plotted": int(px.size),
            "slice_axis": None,
            "slice_value": None,
            "sha256": file_sha256(out),
        }

    axis_map = {"x": 0, "y": 1, "z": 2}
    chosen_axis: str | None = None
    chosen_val: float | None = None

    if dim == 3:
        chosen_axis = (slice_axis or "z").lower()
        if chosen_axis not in axis_map:
            chosen_axis = "z"
        ax_idx = axis_map[chosen_axis]
        axis_vals = coords[:, ax_idx]
        span = float(np.max(axis_vals) - np.min(axis_vals))
        chosen_val = (
            float(slice_value)
            if slice_value is not None
            else float(0.5 * (np.min(axis_vals) + np.max(axis_vals)))
        )
        tol = max(span * 0.08, 1e-6)
        mask = np.abs(axis_vals - chosen_val) <= tol
        if int(np.sum(mask)) < 12:
            order = np.argsort(np.abs(axis_vals - chosen_val))
            keep = min(max(32, coords.shape[0] // 8), coords.shape[0])
            mask = np.zeros(coords.shape[0], dtype=bool)
            mask[order[:keep]] = True

        plane_axes = [i for i in range(3) if i != ax_idx]
        px = coords[mask, plane_axes[0]]
        py = coords[mask, plane_axes[1]]
        pz = latest[mask]
        labels = ["x", "y", "z"]
        xlabel, ylabel = labels[plane_axes[0]], labels[plane_axes[1]]
    else:
        px = coords[:, 0]
        py = coords[:, 1]
        pz = latest
        xlabel, ylabel = "x", "y"

    finite_mask = np.isfinite(px) & np.isfinite(py) & np.isfinite(pz)
    px, py, pz = px[finite_mask], py[finite_mask], pz[finite_mask]

    x_span = float(np.max(px) - np.min(px)) if px.size > 0 else 1.0
    y_span = float(np.max(py) - np.min(py)) if py.size > 0 else 1.0
    aspect_ratio = max(x_span, 1e-12) / max(y_span, 1e-12)
    fig_w = min(7.6, max(6.4, 5.2 * min(max(aspect_ratio, 0.75), 1.45)))
    fig_h = min(5.4, max(4.4, fig_w / min(max(aspect_ratio, 0.9), 1.6)))
    cmap_name = _choose_colormap(expr)

    fig, ax = plt.subplots(figsize=(fig_w, fig_h), dpi=160)
    try:
        tcf: Any
        tri_ok = False
        if px.size >= 4 and len(np.unique(px)) > 1 and len(np.unique(py)) > 1:
            try:
                tcf = ax.tricontourf(px, py, pz, levels=32, cmap=cmap_name)
                tri_ok = True
            except Exception:
                tcf = ax.scatter(px, py, c=pz, cmap=cmap_name, s=18)
        else:
            tcf = ax.scatter(px, py, c=pz, cmap=cmap_name, s=24)

        if tri_ok and pz.size > 0 and float(np.max(pz) - np.min(pz)) > 1e-12:
            try:
                ax.tricontour(
                    px,
                    py,
                    pz,
                    levels=12,
                    colors="#0f172a",
                    linewidths=0.45,
                    alpha=0.35,
                )
            except Exception:
                pass

        cbar = fig.colorbar(tcf, ax=ax, pad=0.04, fraction=0.046)
        cbar_label = f"{expr} [{unit}]" if unit else expr
        cbar.set_label(cbar_label, fontsize=10)
        for spine in cbar.ax.spines.values():
            spine.set_linewidth(0.7)
            spine.set_edgecolor("#475569")
        if pz.size > 0:
            vmax, vmin = float(np.max(pz)), float(np.min(pz))
            cbar.ax.text(
                0.0,
                1.03,
                f"\u25b2 {vmax:.4g}",
                transform=cbar.ax.transAxes,
                ha="left",
                va="bottom",
                fontsize=8.5,
                color="#0f172a",
                fontweight="bold",
            )
            cbar.ax.text(
                0.0,
                -0.045,
                f"\u25bc {vmin:.4g}",
                transform=cbar.ax.transAxes,
                ha="left",
                va="top",
                fontsize=8.5,
                color="#0f172a",
                fontweight="bold",
            )

        ax.set_xlabel(f"{xlabel} [m]", fontsize=10)
        ax.set_ylabel(f"{ylabel} [m]", fontsize=10)
        if chosen_axis is not None and chosen_val is not None:
            ax.set_title(f"{expr} slice at {chosen_axis}={chosen_val:.4g}", fontsize=11.5, pad=10)
        else:
            ax.set_title(f"{expr} field", fontsize=11.5, pad=10)
        for spine in ax.spines.values():
            spine.set_edgecolor("#475569")
            spine.set_linewidth(0.8)
        if 0.35 <= aspect_ratio <= 3.5:
            ax.set_aspect("equal", adjustable="box")
        else:
            ax.set_aspect("auto")
        fig.tight_layout()
        fig.savefig(out, format="png", bbox_inches="tight")
    finally:
        plt.close(fig)

    return {
        "output_path": str(out.resolve()),
        "format": "png",
        "points_plotted": int(px.size),
        "slice_axis": chosen_axis,
        "slice_value": chosen_val,
        "sha256": file_sha256(out),
    }
