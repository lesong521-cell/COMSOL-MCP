"""Export the three Example 18 views directly from solved COMSOL 6.4 tutorials."""

import argparse
from pathlib import Path

import mph
import numpy as np
from jpype import JInt

# Input folder, view, expression, unit, title, color table, solution coordinate.
VIEWS = (
    (
        "pm_motor_2d_introduction",
        "motor",
        "rmm.normB",
        "T",
        "200°   /   Magnetic flux density (T)",
        "SpectrumLight",
        np.deg2rad(200),
    ),
    (
        "turbine_stator",
        "vane",
        "solid.disp",
        "mm",
        "Turbine stator   /   Displacement (mm)",
        "SpectrumLight",
        None,
    ),
    # At the contact plane explicitly use the disc side of the temperature jump.
    (
        "brake_disc",
        "brake",
        "if(abs(z-0.013[m])<1e-8[m],side(1,T),T)",
        "K",
        "3.40 s   /   Disc temperature (K)",
        "HeatCameraLight",
        3.4,
    ),
)


def plot(j, root, tag, expr, unit, caption, cmap, coordinate):
    dim = 2 if tag == "motor" else 3
    pg = j.result().create("galleryView", f"PlotGroup{dim}D")
    if tag == "brake":
        j.result().dataset().duplicate("galleryDisc", "dset1")
        selection = j.result().dataset("galleryDisc").selection()
        selection.geom("geom1", 3)
        selection.set(JInt[:]([1, 2]))
        pg.set("data", "galleryDisc")
    else:
        pg.set("data", "dset1")
    if coordinate is not None:
        values = np.array(j.sol("sol1").getPVals())
        (index,) = np.flatnonzero(np.isclose(values, coordinate))
        pg.set("looplevel", JInt[:]([int(index) + 1]))
    surf = pg.create("sf", "Surface")
    surf.set("expr", expr)
    surf.set("resolution", "normal" if tag == "brake" else "norefine")
    surf.set("smooth", "material")
    surf.set("unit", unit)
    surf.set("colortable", cmap)
    if tag == "motor":
        line = pg.create("con", "Contour")
        line.set("expr", "Az")
        line.set("coloring", "uniform")
        line.set("color", "white")
        line.set("number", "25")
        line.set("colorlegend", "off")
    pg.set("titletype", "manual")
    pg.set("title", caption)
    pg.set("showlegendsmaxmin", "on")
    pg.run()
    print(tag, surf.getString("rangeactualminmax"), unit, flush=True)
    image = j.result().export().create("galleryImage", "Image")
    image.set("sourceobject", "galleryView")
    options = dict(
        size="manualweb",
        unit="px",
        lockratio="off",
        width="1880",
        height="1400",
        resolution="140",
        zoomextents="on",
        background="color",
        fontsize="19",
        pngfilename=str(root / f"industrial-{tag}.png"),
    )
    if dim == 3:
        # The thin disc's scientific notation would overlap the color bar.
        options.update(
            options3d="on",
            grid="off" if tag == "brake" else "on",
            axisorientation="on",
            logo3d="off",
            title3d="on",
            legend3d="on",
        )
    else:
        options.update(options2d="on", axes2d="on", logo2d="off", title2d="on", legend2d="on")
    for key, value in options.items():
        image.set(key, value)
    image.set("customcolor", [0.941, 0.967, 1.0])
    image.run()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    args.dest.mkdir(parents=True, exist_ok=False)
    mph.option("session", "client-server")
    client = mph.start(cores=2, version="6.4")
    for folder, *spec in VIEWS:
        model = client.load(args.root / folder / "solved.mph")
        try:
            plot(model.java, args.dest.resolve(), *spec)
        finally:
            client.remove(model)
