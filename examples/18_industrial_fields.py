"""Reopen Example 18 outputs with MPh and export nodal data for plotting."""

import argparse
from pathlib import Path

import mph
import numpy as np

FIELDS = {
    "pm_motor_2d_introduction": ["rmm.normB", "Az"],
    "turbine_stator": ["T", "solid.disp"],
    "brake_disc": ["T"],
}


def export(client, folder: Path) -> None:
    expressions = FIELDS[folder.name]
    model = client.load(folder / "solved.mph")
    try:
        java = model.java
        values = np.array(java.sol("sol1").getPVals())
        node = java.result().numerical().create("galleryEval", "Eval")
        node.set("data", "dset1")
        node.set("expr", expressions)
        data = np.array(node.getData())
        points = np.array(node.getCoordinates())
        elements = np.array(node.getElements())
        print(folder, values, data.shape, points.shape, elements.shape, flush=True)
        print(points.min(1), points.max(1), flush=True)
        print(np.nanmin(data, axis=2), np.nanmax(data, axis=2), flush=True)
        if data.shape[2] != points.shape[1] or not np.isfinite(data).all():
            raise ValueError("Incomplete or nonfinite nodal field")
        if folder.name == "brake_disc":
            # Sample the tutorial's radial segment 0.1 mm below the rubbing face.
            line = java.result().numerical().create("lineCheck", "Interp")
            line.set("data", "dset1")
            coords = np.linspace([0.0, 0.0, 0.0129], [-0.047, 0.1316, 0.0129], 1001).T
            line.set("coord", coords.tolist())
            line.set("expr", ["T"])
            temperature = np.array(line.getData())[0]
            if temperature.shape != (len(values), 1001) or not np.isfinite(temperature).all():
                raise ValueError("Incomplete radial line")
            np.savez(folder / "line.npz", d=temperature, p=coords, values=values)
        np.savez(folder / "field.npz", p=points, t=elements, d=data, values=values)
    finally:
        client.remove(model)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="+", type=Path)
    args = parser.parse_args()
    mph.option("session", "client-server")
    session = mph.start(cores=2, version="6.4")
    for directory in args.folders:
        export(session, directory)
