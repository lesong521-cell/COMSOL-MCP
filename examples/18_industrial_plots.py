"""Orthographic projection of solved COMSOL fields for the industrial gallery."""

import argparse
import csv
from pathlib import Path

import matplotlib.tri as mtri
import numpy as np
from matplotlib import font_manager
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.figure import Figure
from PIL import Image, ImageDraw, ImageFont

palette = LinearSegmentedColormap.from_list(
    "field", ["#283da3", "#176dff", "#12bef8", "#29e5ce", "#ffdf70", "#ff8039", "#e82344"], 1024
)


def exterior(t):
    faces = np.vstack([np.delete(t, i, axis=1) for i in range(4)])
    f, n = np.unique(np.sort(faces), axis=0, return_counts=True)
    return f[n == 1]


def raster(points, faces, field, azimuth, elevation, size):
    # Orthographic camera. Interpolate nodal values on visible triangles.
    a, e = np.radians([azimuth, elevation])
    x, y, z = points.T
    u = x * np.cos(a) - y * np.sin(a)
    v = x * np.sin(a) + y * np.cos(a)
    q = np.array([u, -np.sin(e) * v - np.cos(e) * z, -np.cos(e) * v + np.sin(e) * z]).T
    q -= 0.5 * (q.max(0) + q.min(0))
    q *= 0.95 * size / max(np.ptp(q[:, :2], axis=0))
    q[:, :2] += size / 2
    tri = q[faces]
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    good = abs(normal[:, 2]) > 1.0e-7
    tri, normal, faces = tri[good], normal[good], faces[good]
    normal /= np.linalg.norm(normal, axis=1)[:, None]
    normal *= np.sign(normal[:, 2, None])
    light = 0.64 + 0.36 * np.clip(normal @ [-0.32, -0.51, 0.8], 0, 1)
    lo = np.floor(tri[:, :, :2].min(1)).astype(int)
    wh = np.ceil(tri[:, :, :2].max(1)).astype(int) - lo + 1
    counts = wh.prod(1)
    depth = np.full(size * size, -np.inf)
    rgba = np.zeros((size * size, 4), np.uint8)
    # Work in bounded batches to avoid allocating a full image per face.
    ends = np.cumsum(counts)
    start = 0
    while start < len(faces):
        end = max(start + 1, np.searchsorted(ends, ends[start] + 220000))
        ids = np.repeat(np.arange(start, end), counts[start:end])
        j = np.arange(len(ids)) - (ends[ids] - counts[ids]) + (ends[start - 1] if start else 0)
        xx = lo[ids, 0] + j % wh[ids, 0]
        yy = lo[ids, 1] + j // wh[ids, 0]
        a, b, c = tri[ids].transpose(1, 2, 0)
        dx, dy = xx - a[0], yy - a[1]
        bx, by, _ = b - a
        cx, cy, _ = c - a
        det = bx * cy - by * cx
        r = (dx * cy - dy * cx) / det
        s = (dy * bx - dx * by) / det
        weights = np.array([1 - r - s, r, s]).T
        inside = (weights >= -1.0e-8).all(1)
        idx = yy[inside] * size + xx[inside]
        w, fi = weights[inside], ids[inside]
        d = (tri[fi, :, 2] * w).sum(1)
        np.maximum.at(depth, idx, d)
        visible = d >= depth[idx]
        fi = fi[visible]
        value = (field[faces[fi]] * w[visible]).sum(1)
        color = palette(value)
        color[:, :3] *= light[fi, None]
        rgba[idx[visible]] = (color * 255).astype(np.uint8)
        start = end
    return Image.fromarray(rgba.reshape(size, size, 4))


def card(dest, tag, title, caption, low, high, picture):
    image = Image.new("RGB", (1600, 1200), "#f0f6ff")
    draw = ImageDraw.Draw(image)
    face = font_manager.findfont(font_manager.FontProperties(family="DejaVu Sans"))
    draw.text(
        (800, 44),
        f"{title}    /    {caption}",
        font=ImageFont.truetype(face, 46),
        anchor="mt",
        fill="#14191f",
    )
    obj = picture.resize((1030, 1030), Image.Resampling.LANCZOS)
    image.paste(obj, (120, 125), obj)
    for i in range(870):
        color = tuple((np.array(palette(1 - i / 869)[:3]) * 255).astype(int))
        draw.line((1270, 212 + i, 1302, 212 + i), fill=color)
    draw.rectangle((1270, 212, 1302, 1081), outline="#273345", width=2)
    start, unit = low.split()
    stop = high.split()[0]
    for fraction in np.linspace(0, 1, 5):
        y = 1081 - 869 * fraction
        value = float(start) + (float(stop) - float(start)) * fraction
        draw.line((1293, y, 1311, y), fill="#18212a", width=2)
        draw.text(
            (1324, y),
            f"{value:g} {unit}",
            font=ImageFont.truetype(face, 37),
            fill="#14191f",
            anchor="lm",
        )
    image.save(dest / f"industrial-{tag}.png")


def load(root, tag):
    with np.load(root / tag / "field.npz") as a:
        return a["p"].T, a["t"].T, a["d"], a["values"]


def make_gallery(root: Path, dest: Path):
    dest.mkdir(parents=True, exist_ok=False)
    rows = []

    def record(case, quantity, unit, axis, values, samples, index):
        if len(values) != len(samples) or not np.isfinite(samples).all():
            raise ValueError(f"Missing field data for {case}")
        for i, (v, field) in enumerate(zip(values, samples, strict=True)):
            rows.append(
                [
                    case,
                    quantity,
                    unit,
                    axis,
                    f"{v:.8g}",
                    len(field),
                    f"{field.min():.10g}",
                    f"{field.max():.10g}",
                    int(i == index),
                ]
            )

    p, t, d, v = load(root, "pm_motor_2d_introduction")
    angles = np.degrees(v)
    np.testing.assert_allclose(angles, np.arange(0, 361, 10), atol=1e-6)
    record("motor", "rmm.normB", "T", "angle_deg", angles, d[0], 20)
    fig = Figure(figsize=(8, 8), dpi=210, facecolor="none")
    canvas = FigureCanvasAgg(fig)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_axis_off()
    tri = mtri.Triangulation(*p.T, triangles=t)
    ax.tripcolor(tri, d[0, 20], cmap=palette, shading="gouraud", vmin=0, vmax=2)
    ax.tricontour(
        tri,
        d[1, 20],
        levels=np.linspace(-0.0046, 0.0046, 27),
        colors="white",
        linewidths=0.8,
        alpha=0.72,
        linestyles="solid",
    )
    ax.set(xlim=(-0.029, 0.029), ylim=(-0.029, 0.029))
    canvas.draw()
    obj = Image.fromarray(np.array(canvas.buffer_rgba()))
    card(dest, "motor", "PM motor", "Flux density   /   200°", "0 T", "2 T", obj)
    p, t, d, v = load(root, "turbine_stator")
    record("stator", "T", "K", "stationary", [0], d[0], None)
    record("stator", "solid.disp", "mm", "stationary", [0], 1000 * d[1], 0)
    obj = raster(p, exterior(t), (1000 * d[1, 0] - 0.5) / 2.2, 42, 23, 1680)
    card(dest, "vane", "Turbine stator", "Displacement   /   steady", "0.5 mm", "2.7 mm", obj)

    p, t, d, v = load(root, "brake_disc")
    (idx,) = np.flatnonzero(np.isclose(v, 3.4))
    # This specific tutorial places the pad above z=13 mm and beyond y=80 mm.
    # Retain the hub. Coincident pad and disc nodes have different temperatures.
    centers = p[t].mean(1)
    pad = (centers[:, 2] > 0.013) & (centers[:, 1] > 0.08)
    if not pad.any() or not (~pad).any():
        raise ValueError("Unexpected brake geometry")
    faces = exterior(t[~pad])
    record("disc_surface", "T", "K", "time_s", v, d[0][:, np.unique(faces)], idx)
    record("pad", "T", "K", "time_s", v, d[0][:, np.unique(t[pad])], None)
    with np.load(root / "brake_disc" / "line.npz") as line:
        np.testing.assert_allclose(v, line["values"])
        record("radial_line", "T", "K", "time_s", v, line["d"], None)
    obj = raster(p, faces, (d[0, idx] - 295) / 115, 40, 54, 1680)
    card(dest, "brake", "Disc brake", "Disc surface   /   3.40 s", "295 K", "410 K", obj)
    with (dest / "industrial.csv").open("w", encoding="utf8", newline="") as fp:
        writer = csv.writer(fp, lineterminator="\n")
        writer.writerow(
            [
                "region",
                "expression",
                "unit",
                "axis",
                "value",
                "samples",
                "minimum",
                "maximum",
                "pictured",
            ]
        )
        writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    make_gallery(args.root, args.dest)
