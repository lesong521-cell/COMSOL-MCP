"""Benchmark 07: 3D Silicon chip with Through-Silicon Via (TSV) thermal model.

Demonstrates multi-feature geometry (silicon die block + TSV cylinder union),
silicon material preset, preflight verification, stationary HeatTransfer solve,
and SHA-256 verified PNG/CSV/mph script exports.

Usage:
    python examples/07_chip_tsv_thermal.py --backend mock
    python examples/07_chip_tsv_thermal.py --live --output-dir outputs/bench07_chip_tsv
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from comsol_mcp.backends import create_backend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.guardrails.preflight import run_preflight


def _find_boundary(boundaries: list[dict[str, Any]], label: str) -> int:
    for item in boundaries:
        if label in item.get("labels", []):
            return int(item["id"])
    raise RuntimeError(f"Could not find boundary with label '{label}'")


def run_benchmark(backend_mode: str, output_dir: Path | None) -> int:
    cfg = ComsolMcpConfig(backend="live" if backend_mode == "live" else "mock", cores=2)
    backend = create_backend(cfg)
    model_id: str | None = None
    try:
        model_id = backend.model_create("Bench07_ChipTSVThermal", dim=3)["data"]["model_id"]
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
        backend.geom_add_primitive(
            model_id,
            "Block",
            "blk1",
            {"size": ["W_chip", "W_chip", "H_chip"]},
        )
        backend.geom_add_primitive(
            model_id,
            "Cylinder",
            "cyl1",
            {"r": "R_tsv", "h": "H_chip", "pos": ["30e-6", "30e-6", "0"]},
        )
        backend.geom_operation(model_id, "Union", "uni1", inputs=["blk1", "cyl1"])

        built = backend.geom_build(model_id)
        boundaries = built["data"]["boundaries"]
        z_min_id = _find_boundary(boundaries, "z_min")
        z_max_id = _find_boundary(boundaries, "z_max")

        backend.material_define(model_id, "mat_si", "Silicon", {}, preset="silicon")
        backend.physics_add(model_id, "ht", "HeatTransfer")
        backend.boundary_add(
            model_id,
            "ht",
            "t_bot",
            "TemperatureBoundary",
            2,
            {"T0": "T_amb"},
            selection_mode="entities",
            entities=[z_min_id],
        )
        backend.boundary_add(
            model_id,
            "ht",
            "q_top",
            "BoundaryHeatSource",
            2,
            {"Qb": "Q_flux"},
            selection_mode="entities",
            entities=[z_max_id],
        )

        backend.mesh_build(model_id, preset="normal")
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
        stats = ev["data"]["stats"]
        hotspot_t = ev["data"]["probes"][0]["value"]

        print("=== Benchmark 07: 3D Chip TSV Thermal ===")
        print(f"Backend           : {backend_mode}")
        print(f"Auto boundaries   : z_min={z_min_id}, z_max={z_max_id}")
        print(f"Preflight warns   : {len(warnings)}")
        print(f"T min / max (K)   : {stats['min']:.3f} / {stats['max']:.3f}")
        print(f"Top center T (K)  : {hotspot_t:.3f}")
        print(f"Model fingerprint : {ev['data']['model_fingerprint'][:16]}...")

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
            csv_res = backend.result_export(
                model_id,
                "T",
                str(output_dir / "chip_tsv_nodes.csv"),
                fmt="csv",
                unit="K",
            )
            (output_dir / "reproduce_chip_tsv.py").write_text(
                backend.get_model_script(model_id),
                encoding="utf-8",
            )
            print(f"PNG SHA-256       : {png_res['data']['sha256'][:16]}...")
            print(f"CSV SHA-256       : {csv_res['data']['sha256'][:16]}...")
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
