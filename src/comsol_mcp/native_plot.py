"""COMSOL 6.4 native plot-group & image export engine (real-machine raw PNGs)."""

from __future__ import annotations

import uuid
from contextlib import suppress
from pathlib import Path
from typing import Any

import numpy as np

from comsol_mcp.backends.postprocess import file_sha256


def _choose_native_colormap(expr: str) -> str:
    low = expr.strip().lower()
    if low in {"t", "temperature", "ht.t"} or "qsh" in low or "qrh" in low:
        return "HeatCameraLight"
    if low in {"elte.p", "p", "pate.p", "vx", "vy", "vz", "v2x", "v2y", "v2z"}:
        return "Wave"
    if any(tok in low for tok in ("elte.vel", "elte.i2s", "solid.disp")):
        return "SpectrumLight"
    if any(tok in low for tok in ("normb", "bfield", "b_field", "az", "aphi", "norme", "efield")):
        return "SpectrumLight"
    if any(tok in low for tok in ("cli", "conc", "c_", "c_li", "c")):
        return "RainbowLight"
    if any(tok in low for tok in ("phil", "phis", "normil", "cd.", "tcd.")):
        return "SpectrumLight"
    return "SpectrumLight"


def _set_looplevel(pg: Any, j: Any, dataset_tag: str, solution_index: int | None, jpype: Any) -> int | None:
    if solution_index is None:
        return None
    if type(solution_index) is not int or solution_index < 1:
        raise ValueError("solution_index must be a positive integer (1-based).")
    with suppress(Exception):
        dset = j.result().dataset(dataset_tag)
        if str(dset.getType()) == "Solution":
            sol_tag = str(dset.getString("solution"))
            solnums = list(j.sol(sol_tag).getSolutioninfo().getSolnum(1, True))
            if solnums and solution_index > len(solnums):
                raise ValueError(
                    f"solution_index {solution_index} is out of range (1..{len(solnums)})."
                )
    pg.set("looplevel", jpype.JArray(jpype.JInt, 1)([solution_index]))
    return solution_index


def export_native_comsol_png(
    pymodel: Any,
    output_path: Path,
    *,
    expr: str,
    unit: str | None = None,
    dataset_tag: str,
    dim: int,
    axisymmetric: bool = False,
    solution_index: int | None = None,
    plot_group: str | None = None,
    colormap: str | None = None,
    title: str | None = None,
    revolve_2d: bool = False,
    contour_expr: str | None = None,
    streamline_expr: list[str] | None = None,
    deform_expr: list[str] | None = None,
    mesh_overlay: bool = False,
    domain_selection: list[int] | None = None,
    geom_tag: str = "geom1",
    width: int = 1800,
    height: int = 1350,
    resolution: int = 150,
    fontsize: int = 18,
    rev_angle_deg: float = 270.0,
    show_grid: bool = False,
    jpype: Any,
) -> dict[str, Any]:
    """Render a solved COMSOL model using COMSOL's native PlotGroup + Image exporter.

    Temporary plot, dataset, and export nodes are always removed in `finally:`.
    """
    j = pymodel.java
    out = output_path.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    if width < 200 or height < 200 or width > 8000 or height > 8000:
        raise ValueError("Image width and height must be between 200 and 8000 pixels.")

    res = j.result()
    token = uuid.uuid4().hex[:8]
    tmp_pg_tag: str | None = None
    tmp_ds_tags: list[str] = []
    tmp_exp_tag = f"mcpimg{token}"
    used_plot_tag: str
    effective_dim = dim
    range_minmax: str | None = None
    orig_title: str | None = None

    try:
        if plot_group:
            pg_tags = {str(t) for t in res.tags()}
            if plot_group not in pg_tags:
                raise ValueError(
                    f"Unknown plot_group '{plot_group}'. Available: {sorted(pg_tags)}."
                )
            pg = j.result(plot_group)
            used_plot_tag = plot_group
            ptype = str(pg.getType())
            if ptype == "PlotGroup1D":
                effective_dim = 1
            elif ptype == "PlotGroup2D":
                effective_dim = 2
            else:
                effective_dim = 3
            if title:
                with suppress(Exception):
                    orig_title = str(pg.getString("title"))
                with suppress(Exception):
                    pg.set("titletype", "manual")
                    pg.set("title", title)
            if solution_index is not None:
                with suppress(Exception):
                    _set_looplevel(pg, j, dataset_tag, solution_index, jpype)
            pg.run()
        else:
            active_dset = dataset_tag
            if domain_selection:
                sub_tag = f"mcpsub{token}"
                res.dataset().duplicate(sub_tag, active_dset)
                tmp_ds_tags.append(sub_tag)
                sub_ds = res.dataset(sub_tag)
                sub_ds.selection().geom(geom_tag, dim)
                sub_ds.selection().set(
                    jpype.JArray(jpype.JInt, 1)([int(x) for x in domain_selection])
                )
                active_dset = sub_tag

            if revolve_2d and dim == 2 and axisymmetric:
                rev_tag = f"mcprev{token}"
                rev_ds = res.dataset().create(rev_tag, "Revolve2D")
                tmp_ds_tags.append(rev_tag)
                rev_ds.set("data", active_dset)
                with suppress(Exception):
                    rev_ds.set("startangle", "0")
                    rev_ds.set("revangle", f"{float(rev_angle_deg):g}")
                active_dset = rev_tag
                effective_dim = 3

            tmp_pg_tag = f"mcppg{token}"
            used_plot_tag = tmp_pg_tag
            pg = res.create(tmp_pg_tag, f"PlotGroup{effective_dim}D")
            pg.set("data", active_dset)
            _set_looplevel(pg, j, dataset_tag, solution_index, jpype)
            cmap = colormap or _choose_native_colormap(expr)

            if effective_dim == 1:
                lg = pg.create("lg1", "LineGraph")
                lg.selection().all()
                lg.set("expr", expr)
                if unit:
                    lg.set("unit", unit)
                with suppress(Exception):
                    lg.set("linecolor", "blue")
                    lg.set("linewidth", 2)
                with suppress(Exception):
                    pg.set("xlabelactive", "on")
                    pg.set("xlabel", "x (m)")
                    pg.set("ylabelactive", "on")
                    pg.set("ylabel", f"{expr} ({unit})" if unit else expr)
            else:
                surf = pg.create("sf1", "Surface")
                surf.set("expr", expr)
                if unit:
                    surf.set("unit", unit)
                with suppress(Exception):
                    surf.set("colortable", cmap)
                with suppress(Exception):
                    surf.set("smooth", "material")
                with suppress(Exception):
                    surf.set("resolution", "normal")
                if deform_expr and len(deform_expr) in (2, 3):
                    with suppress(Exception):
                        df = surf.create("def1", "Deform")
                        df.set("expr", jpype.JArray(jpype.JString, 1)([str(e) for e in deform_expr]))
                        df.set("scaleactive", "on")
                        df.set("scale", "1")
                if contour_expr:
                    con = pg.create("con1", "Contour")
                    con.set("expr", contour_expr)
                    with suppress(Exception):
                        con.set("coloring", "uniform")
                        con.set("color", "white" if cmap in {"SpectrumLight", "HeatCameraLight"} else "black")
                        con.set("number", "20")
                        con.set("colorlegend", "off")
                if streamline_expr and len(streamline_expr) >= 2:
                    strl = pg.create("str1", "Streamline")
                    strl.set("expr", jpype.JArray(jpype.JString, 1)([str(e) for e in streamline_expr]))
                    with suppress(Exception):
                        strl.selection().all()
                    with suppress(Exception):
                        strl.set("color", "black")
                        strl.set("colorlegend", "off")
                    with suppress(Exception):
                        strl.set("posmethod", "uniform")
                        strl.set("udist", "0.08")
                    with suppress(Exception):
                        strl.set("linetype", "line")
                        strl.set("pointtype", "arrow")
                        strl.set("arrowtype", "arrowhead")
                        strl.set("arrowcount", "3")
                if mesh_overlay:
                    with suppress(Exception):
                        msh = pg.create("msh1", "Mesh")
                        msh.set("elemcolor", "none")
                        msh.set("wireframecolor", "gray")
                        msh.set("wireframe", "on")

            pg.set("titletype", "manual")
            caption = title or (f"{expr} ({unit})" if unit else expr)
            pg.set("title", caption)
            with suppress(Exception):
                pg.set("showlegendsmaxmin", "on")
            with suppress(Exception):
                pg.set("showlegendsunit", "on")
            pg.run()
            if effective_dim >= 2:
                with suppress(Exception):
                    range_minmax = str(pg.feature("sf1").getString("rangeactualminmax"))

        exp = res.export().create(tmp_exp_tag, "Image")
        exp.set("sourceobject", used_plot_tag)
        opts: dict[str, Any] = {
            "size": "manualweb",
            "unit": "px",
            "lockratio": "off",
            "width": str(int(width)),
            "height": str(int(height)),
            "resolution": str(int(resolution)),
            "zoomextents": "on",
            "background": "color",
            "fontsize": str(int(fontsize)),
            "pngfilename": str(out),
        }
        if effective_dim == 3:
            opts.update(
                options3d="on",
                grid="on" if show_grid else "off",
                axisorientation="on",
                logo3d="off",
                title3d="on",
                legend3d="on",
            )
        elif effective_dim == 2:
            opts.update(
                options2d="on",
                axes2d="on",
                logo2d="off",
                title2d="on",
                legend2d="on",
            )
        else:
            opts.update(
                options1d="on",
                logo1d="off",
                title1d="on",
                legend1d="on",
            )
        for k, v in opts.items():
            with suppress(Exception):
                exp.set(k, v)
        with suppress(Exception):
            exp.set("customcolor", jpype.JArray(jpype.JDouble, 1)([1.0, 1.0, 1.0]))
        exp.run()

        if not out.is_file() or out.stat().st_size == 0:
            raise RuntimeError("COMSOL native Image export produced an empty or missing PNG file.")

        return {
            "output_path": str(out),
            "format": "native_png",
            "plot_group": plot_group or "dynamic",
            "effective_dim": effective_dim,
            "revolve_2d": bool(revolve_2d and dim == 2 and axisymmetric),
            "range_minmax": range_minmax,
            "width": int(width),
            "height": int(height),
            "size_bytes": int(out.stat().st_size),
            "sha256": file_sha256(out),
        }
    finally:
        with suppress(Exception):
            res.export().remove(tmp_exp_tag)
        if tmp_pg_tag is not None:
            with suppress(Exception):
                res.remove(tmp_pg_tag)
        elif orig_title is not None and plot_group is not None:
            with suppress(Exception):
                j.result(plot_group).set("title", orig_title)
        for dtag in reversed(tmp_ds_tags):
            with suppress(Exception):
                res.dataset().remove(dtag)


def inspect_sol_param_values(pymodel: Any, solution_tag: str) -> list[float]:
    """Return stored parameter/time coordinate values for a COMSOL solution node."""
    with suppress(Exception):
        arr = np.asarray(pymodel.java.sol(solution_tag).getPVals(), dtype=float)
        return [float(v) for v in arr.ravel()]
    return []
