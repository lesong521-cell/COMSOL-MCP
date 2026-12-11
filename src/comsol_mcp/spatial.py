"""Spatial boundary classification helpers eliminating blind entity-ID guessing."""

from __future__ import annotations

from typing import Any


def classify_boundaries(
    global_bbox: list[float],
    raw_boundaries: list[dict[str, Any]],
    dim: int,
) -> list[dict[str, Any]]:
    """Enrich per-boundary bounding boxes with centroids and semantic orientation labels."""
    axes = ["x", "y", "z"][:dim]
    spans: list[float] = []
    for idx in range(dim):
        g_min = float(global_bbox[2 * idx])
        g_max = float(global_bbox[2 * idx + 1])
        spans.append(max(abs(g_max - g_min), 1e-9))

    enriched: list[dict[str, Any]] = []
    for item in raw_boundaries:
        bbox = [float(v) for v in item["bbox"]]
        centroid: list[float] = []
        labels: list[str] = []
        for idx, axis in enumerate(axes):
            b_min = bbox[2 * idx]
            b_max = bbox[2 * idx + 1]
            g_min = float(global_bbox[2 * idx])
            g_max = float(global_bbox[2 * idx + 1])
            centroid.append(round(0.5 * (b_min + b_max), 8))

            tol = max(spans[idx] * 1e-4, 1e-9)
            if abs(b_max - b_min) <= tol:
                labels.append(f"planar_{axis}")
                if abs(b_min - g_min) <= tol:
                    labels.append(f"{axis}_min")
                elif abs(b_max - g_max) <= tol:
                    labels.append(f"{axis}_max")

        if not labels:
            labels.append("curved_or_oblique")

        enriched.append(
            {
                "id": int(item["id"]),
                "bbox": [round(v, 8) for v in bbox],
                "centroid": centroid,
                "measure": round(float(item["measure"]), 8),
                "labels": labels,
            }
        )
    return enriched


def synthesize_mock_boundaries(bounds: list[float], dim: int) -> list[dict[str, Any]]:
    """Build deterministic boundary catalog matching COMSOL face numbering."""
    if dim == 2:
        x0, x1, y0, y1 = [float(v) for v in bounds[:4]]
        lx, ly = abs(x1 - x0), abs(y1 - y0)
        raw = [
            {"id": 1, "bbox": [x0, x0, y0, y1], "measure": ly},
            {"id": 2, "bbox": [x0, x1, y0, y0], "measure": lx},
            {"id": 3, "bbox": [x0, x1, y1, y1], "measure": lx},
            {"id": 4, "bbox": [x1, x1, y0, y1], "measure": ly},
        ]
        return classify_boundaries([x0, x1, y0, y1], raw, dim=2)

    x0, x1, y0, y1, z0, z1 = [float(v) for v in bounds[:6]]
    lx, ly, lz = abs(x1 - x0), abs(y1 - y0), abs(z1 - z0)
    raw = [
        {"id": 1, "bbox": [x0, x0, y0, y1, z0, z1], "measure": ly * lz},
        {"id": 2, "bbox": [x0, x1, y0, y0, z0, z1], "measure": lx * lz},
        {"id": 3, "bbox": [x0, x1, y0, y1, z0, z0], "measure": lx * ly},
        {"id": 4, "bbox": [x0, x1, y0, y1, z1, z1], "measure": lx * ly},
        {"id": 5, "bbox": [x0, x1, y1, y1, z0, z1], "measure": lx * lz},
        {"id": 6, "bbox": [x1, x1, y0, y1, z0, z1], "measure": ly * lz},
    ]
    return classify_boundaries([x0, x1, y0, y1, z0, z1], raw, dim=3)
