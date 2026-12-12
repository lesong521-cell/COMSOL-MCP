"""Benchmark 07: 3D Silicon chip with Through-Silicon Via (TSV) thermal model.

The die and cylindrical partition both use silicon. This homogeneous
conduction control checks split end faces. It omits copper and contact resistance.

Usage:
    python examples/07_chip_tsv_thermal.py --backend mock
    python examples/07_chip_tsv_thermal.py --live --output-dir outputs/bench07_chip_tsv
"""

from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np

from comsol_mcp.backends import create_backend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.guardrails.preflight import run_preflight


def _checked(response: dict[str, Any]) -> dict[str, Any]:
    if not response["ok"]:
        raise RuntimeError(response["errors"])
    return response["data"]


def _end_faces(boundaries: list[dict[str, Any]], label: str, live: bool) -> list[int]:
    faces = [face for face in boundaries if label in face["labels"]]
    if not faces:
        raise ValueError(f"No {label} faces")
    if live:
        area = math.fsum(face["measure"] for face in faces)
        if not math.isclose(area, (60e-6) ** 2, rel_tol=1e-5):
            raise ValueError(f"Incomplete {label} coverage: {area} m^2")
    return [face["id"] for face in faces]


def _check_profile(path: Path, nodes: int) -> float:
    """Check the exported temperature at each exported z coordinate in SI units."""
    with path.open(encoding="utf-8", newline="") as stream:
        if next(csv.reader(stream), None) != ["x", "y", "z", "T"]:
            raise ValueError("Unexpected temperature export header")
        data = np.loadtxt(stream, delimiter=",", comments=None, ndmin=2)
    if not nodes or data.shape != (nodes, 4) or not np.isfinite(data).all():
        raise ValueError("Invalid temperature profile or node count")
    z = data[:, 2]
    if not np.allclose([z.min(), z.max()], [0, 5e-6], rtol=0, atol=1e-12):
        raise ValueError("Expected the complete 5 um thickness")
    error = float(np.max(np.abs(data[:, 3] - (300 + 1e6 * z / 130))))
    if error > 0.001:
        raise ValueError(f"Expected all nodes within 0.001 K, observed max error {error} K")
    return error


def run_benchmark(backend_mode: str, output_dir: Path | None) -> int:
    cfg = ComsolMcpConfig(backend="live" if backend_mode == "live" else "mock", cores=2)
    backend = create_backend(cfg)
    model_id: str | None = None
    try:
        live = backend_mode == "live"
        model_id = _checked(backend.model_create("Bench07_ChipTSVThermal", dim=3))["model_id"]
        _checked(
            backend.param_set(
                model_id,
                {
                    "W_chip": "60e-6 [m]",
                    "H_chip": "5e-6 [m]",
                    "R_tsv": "2.5e-6 [m]",
                    "T_amb": "300 [K]",
                    "Q_flux": "1e6 [W/m^2]",
                },
            )
        )
        _checked(
            backend.geom_add_primitive(
                model_id,
                "Block",
                "blk1",
                {"size": ["W_chip", "W_chip", "H_chip"]},
            )
        )
        _checked(
            backend.geom_add_primitive(
                model_id,
                "Cylinder",
                "cyl1",
                {"r": "R_tsv", "h": "H_chip", "pos": ["30e-6", "30e-6", "0"]},
            )
        )
        _checked(backend.geom_operation(model_id, "Union", "uni1", inputs=["blk1", "cyl1"]))
        built = _checked(backend.geom_build(model_id))
        if live and built["entities"]["domains"] != 2:
            raise ValueError("Expected the die and cylindrical partition to form two domains.")
        bottom = _end_faces(built["boundaries"], "z_min", live)
        top = _end_faces(built["boundaries"], "z_max", live)

        _checked(backend.material_define(model_id, "mat_si", "Silicon", {}, preset="silicon"))
        _checked(backend.physics_add(model_id, "ht", "HeatTransfer"))
        _checked(
            backend.boundary_add(
                model_id,
                "ht",
                "t_bot",
                "TemperatureBoundary",
                2,
                {"T0": "T_amb"},
                selection_mode="entities",
                entities=bottom,
            )
        )
        _checked(
            backend.boundary_add(
                model_id,
                "ht",
                "q_top",
                "BoundaryHeatSource",
                2,
                {"Qb": "Q_flux"},
                selection_mode="entities",
                entities=top,
            )
        )

        _checked(backend.mesh_build(model_id, preset="normal"))
        blocking, warnings = run_preflight(backend.get_model_tree(model_id))
        if blocking:
            print("PREFLIGHT BLOCKED:", blocking)
            return 1

        solved = backend.study_solve(model_id, study_tag="std1", study_type="Stationary")
        if not solved["ok"]:
            print("ERROR:", solved["errors"])
            return 1

        ev = backend.field_evaluate(
            model_id,
            "T",
            unit="K",
            points=[[30e-6, 30e-6, 5e-6]],
        )
        field = _checked(ev)
        stats = field["stats"]
        probe = field["probes"][0]

        print("=== Benchmark 07: 3D Chip TSV Thermal ===")
        print(f"Backend           : {backend_mode}")
        print(f"Auto boundaries   : z_min={bottom}, z_max={top}")
        print(f"Preflight warns   : {len(warnings)}")
        print(f"T min / max (K)   : {stats['min']:.3f} / {stats['max']:.3f}")
        print(f"Top probe T (K)   : {probe['value']:.6f} (nearest node)")
        print(f"Model fingerprint : {ev['data']['model_fingerprint'][:16]}...")
        if not live:
            print("MOCK_ONLY: synthetic field, no numerical comparison.")

        with TemporaryDirectory() as temp:
            csv_path = (output_dir or Path(temp)) / "chip_tsv_nodes.csv"
            exported = _checked(backend.result_export(model_id, "T", str(csv_path), "csv", "K"))
            if live:
                if exported["rows"] != field["nodes"]:
                    raise ValueError("Node counts differ between evaluation and export")
                err = _check_profile(csv_path, field["nodes"])
                print(f"Max residual (K)  : {err:.8g} across {field['nodes']} nodes")

        if output_dir is not None:
            output_dir.mkdir(parents=True, exist_ok=True)
            png_res = backend.result_export(
                model_id,
                "T",
                str(output_dir / "chip_tsv_temperature.png"),
                fmt="png",
                unit="K",
                slice_axis="z",
                slice_value=2.5e-6,
            )
            (output_dir / "reproduce_chip_tsv.py").write_text(
                backend.get_model_script(model_id),
                encoding="utf-8",
            )
            print(f"PNG SHA-256       : {_checked(png_res)['sha256'][:16]}...")
            print(f"CSV SHA-256       : {exported['sha256'][:16]}...")
            print(f"Artifacts saved   : {output_dir.resolve()}")
        return 0
    finally:
        if model_id is not None:
            backend.model_close(model_id)
        backend.shutdown()


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark 07: 3D chip TSV thermal simulation")
    parser.add_argument("--backend", choices=["mock", "live"], default="mock")
    parser.add_argument("--live", action="store_true", help="Shortcut for --backend live")
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()
    mode = "live" if args.live else args.backend
    return run_benchmark(mode, args.output_dir)


if __name__ == "__main__":
    raise SystemExit(main())
