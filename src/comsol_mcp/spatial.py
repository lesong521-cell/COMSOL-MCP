"""Spatial domain and boundary classification helpers eliminating blind entity-ID guessing."""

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
            centroid.append(0.5 * (b_min + b_max))

            tol = max(spans[idx] * 1e-4, 1e-9)
            if dim == 1:
                if abs(b_min - g_min) <= tol:
                    labels.append(f"{axis}_min")
                elif abs(b_max - g_max) <= tol:
                    labels.append(f"{axis}_max")
                else:
                    labels.append("interior_point")
            elif abs(b_max - b_min) <= tol:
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
                "bbox": bbox,
                "centroid": centroid,
                "measure": float(item.get("measure", 0.0)),
                "labels": labels,
            }
        )
    return enriched


def classify_domains(
    global_bbox: list[float],
    raw_domains: list[dict[str, Any]],
    dim: int,
) -> list[dict[str, Any]]:
    """Enrich per-domain bounding boxes with centroids, measures, and semantic labels."""
    axes = ["x", "y", "z"][:dim]
    spans: list[float] = []
    for idx in range(dim):
        g_min = float(global_bbox[2 * idx])
        g_max = float(global_bbox[2 * idx + 1])
        spans.append(max(abs(g_max - g_min), 1e-9))

    enriched: list[dict[str, Any]] = []
    for item in raw_domains:
        bbox = [float(v) for v in item["bbox"]]
        centroid: list[float] = []
        labels: list[str] = []
        for idx, axis in enumerate(axes):
            d_min = bbox[2 * idx]
            d_max = bbox[2 * idx + 1]
            g_min = float(global_bbox[2 * idx])
            g_max = float(global_bbox[2 * idx + 1])
            centroid.append(0.5 * (d_min + d_max))

            tol = max(spans[idx] * 1e-4, 1e-9)
            touches_min = abs(d_min - g_min) <= tol
            touches_max = abs(d_max - g_max) <= tol
            if touches_min and not touches_max:
                labels.append(f"{axis}_min_domain")
            elif touches_max and not touches_min:
                labels.append(f"{axis}_max_domain")
            elif not touches_min and not touches_max:
                labels.append(f"{axis}_interior_domain")

        if not labels:
            labels.append("full_span_domain" if len(raw_domains) == 1 else "interior_domain")

        enriched.append(
            {
                "id": int(item["id"]),
                "bbox": bbox,
                "centroid": centroid,
                "measure": float(item.get("measure", 0.0)),
                "labels": labels,
            }
        )
    return enriched


def _collect_layer_boundaries_and_domains(
    bounds: list[float],
    dim: int,
    layer_boxes: list[list[float]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Synthesize COMSOL-style x-sorted multi-layer domains and deduplicated boundaries."""
    raw_domains: list[dict[str, Any]] = []
    seen_bnds: list[tuple[tuple[float, ...], float]] = []

    def _add_bnd(bbox: list[float], measure: float) -> None:
        key = tuple(round(v, 9) for v in bbox)
        if not any(existing_key == key for existing_key, _ in seen_bnds):
            seen_bnds.append((key, measure))

    if dim == 2:
        for idx, box in enumerate(layer_boxes, start=1):
            bx0, bx1, by0, by1 = [float(v) for v in box[:4]]
            lx, ly = abs(bx1 - bx0), abs(by1 - by0)
            raw_domains.append({"id": idx, "bbox": [bx0, bx1, by0, by1], "measure": lx * ly})
            _add_bnd([bx0, bx0, by0, by1], ly)
            _add_bnd([bx0, bx1, by0, by0], lx)
            _add_bnd([bx0, bx1, by1, by1], lx)
            _add_bnd([bx1, bx1, by0, by1], ly)
    else:
        for idx, box in enumerate(layer_boxes, start=1):
            bx0, bx1, by0, by1, bz0, bz1 = [float(v) for v in box[:6]]
            lx, ly, lz = abs(bx1 - bx0), abs(by1 - by0), abs(bz1 - bz0)
            raw_domains.append(
                {"id": idx, "bbox": [bx0, bx1, by0, by1, bz0, bz1], "measure": lx * ly * lz}
            )
            _add_bnd([bx0, bx0, by0, by1, bz0, bz1], ly * lz)
            _add_bnd([bx0, bx1, by0, by0, bz0, bz1], lx * lz)
            _add_bnd([bx0, bx1, by0, by1, bz0, bz0], lx * ly)
            _add_bnd([bx0, bx1, by0, by1, bz1, bz1], lx * ly)
            _add_bnd([bx0, bx1, by1, by1, bz0, bz1], lx * lz)
            _add_bnd([bx1, bx1, by0, by1, bz0, bz1], ly * lz)

    seen_bnds.sort(key=lambda item: item[0])
    raw_bnds = [
        {"id": idx, "bbox": list(key), "measure": meas}
        for idx, (key, meas) in enumerate(seen_bnds, start=1)
    ]
    return (
        classify_boundaries(bounds, raw_bnds, dim=dim),
        classify_domains(bounds, raw_domains, dim=dim),
    )


def synthesize_mock_boundaries(
    bounds: list[float],
    dim: int,
    *,
    coords_1d: list[float] | None = None,
    layer_boxes: list[list[float]] | None = None,
) -> list[dict[str, Any]]:
    """Build deterministic boundary catalog matching COMSOL face/point numbering."""
    if dim == 1:
        pts = sorted(coords_1d) if coords_1d and len(coords_1d) >= 2 else [float(bounds[0]), float(bounds[1])]
        g_bounds = [pts[0], pts[-1]]
        raw = [{"id": idx, "bbox": [p, p], "measure": 0.0} for idx, p in enumerate(pts, start=1)]
        return classify_boundaries(g_bounds, raw, dim=1)

    if layer_boxes and len(layer_boxes) > 1:
        bnds, _ = _collect_layer_boundaries_and_domains(bounds, dim, layer_boxes)
        return bnds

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


def synthesize_mock_domains(
    bounds: list[float],
    dim: int,
    *,
    coords_1d: list[float] | None = None,
    layer_boxes: list[list[float]] | None = None,
) -> list[dict[str, Any]]:
    """Build deterministic domain catalog for 1D, 2D, and 3D mock geometries."""
    if dim == 1:
        pts = sorted(coords_1d) if coords_1d and len(coords_1d) >= 2 else [float(bounds[0]), float(bounds[1])]
        g_bounds = [pts[0], pts[-1]]
        raw_1d = [
            {"id": idx, "bbox": [pts[idx - 1], pts[idx]], "measure": abs(pts[idx] - pts[idx - 1])}
            for idx in range(1, len(pts))
        ]
        return classify_domains(g_bounds, raw_1d, dim=1)

    if layer_boxes and len(layer_boxes) > 1:
        _, doms = _collect_layer_boundaries_and_domains(bounds, dim, layer_boxes)
        return doms

    if dim == 2:
        x0, x1, y0, y1 = [float(v) for v in bounds[:4]]
        raw_2d = [{"id": 1, "bbox": [x0, x1, y0, y1], "measure": abs(x1 - x0) * abs(y1 - y0)}]
        return classify_domains([x0, x1, y0, y1], raw_2d, dim=2)

    x0, x1, y0, y1, z0, z1 = [float(v) for v in bounds[:6]]
    raw_3d = [
        {
            "id": 1,
            "bbox": [x0, x1, y0, y1, z0, z1],
            "measure": abs(x1 - x0) * abs(y1 - y0) * abs(z1 - z0),
        }
    ]
    return classify_domains([x0, x1, y0, y1, z0, z1], raw_3d, dim=3)
