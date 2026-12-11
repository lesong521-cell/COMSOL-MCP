"""Benchmark 03: 3D parallel-plate capacitor electrostatics (0 V to 10 V).

Usage:
    python examples/03_parallel_plate_capacitor_3d.py --backend mock
    python examples/03_parallel_plate_capacitor_3d.py --live --output-dir outputs/bench03
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from comsol_mcp.backends import create_backend
from comsol_mcp.config import ComsolMcpConfig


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
        model_id = backend.model_create("Bench03_Capacitor3D", dim=3)["data"]["model_id"]
        backend.geom_add_primitive(model_id, "Block", "blk1", {"size": ["0.05", "0.05", "0.05"]})
        built = backend.geom_build(model_id)
        boundaries = built["data"]["boundaries"]
        z_min_id = _find_boundary(boundaries, "z_min")
        z_max_id = _find_boundary(boundaries, "z_max")

        backend.material_define(model_id, "mat1", "Air", {"relativepermittivity": "1"})
        backend.physics_add(model_id, "es", "Electrostatics")
        backend.boundary_add(
            model_id,
            "es",
            "gnd1",
            "Ground",
            2,
            {},
            selection_mode="entities",
            entities=[z_min_id],
        )
        backend.boundary_add(
            model_id,
            "es",
            "ep1",
            "ElectricPotential",
            2,
            {"V0": "10 [V]"},
            selection_mode="entities",
            entities=[z_max_id],
        )
        backend.mesh_build(model_id, preset="normal")
        solved = backend.study_solve(model_id, study_tag="std1", study_type="Stationary")
        if not solved["ok"]:
            print("ERROR:", solved["errors"])
            return 1

        ev = backend.field_evaluate(model_id, "V", unit="V", points=[[0.025, 0.025, 0.025]])
        stats = ev["data"]["stats"]
        probe = ev["data"]["probes"][0]
        node_z = probe["nearest_coords"][2]
        expected_v = 10.0 * node_z / 0.05

        print("=== Benchmark 03: 3D Parallel-Plate Capacitor ===")
        print(f"Backend          : {backend_mode}")
        print(f"Auto boundaries  : ground(z_min)={z_min_id}, V0(z_max)={z_max_id}")
        print(f"V min / max (V)  : {stats['min']:.4f} / {stats['max']:.4f}")
        print(f"Probe z (m)      : {node_z:.6f} (nearest node to requested midpoint)")
        print(f"Probe V (V)      : {probe['value']:.6f} (analytical={expected_v:.6f})")

        if output_dir is not None:
            output_dir.mkdir(parents=True, exist_ok=True)
            backend.result_export(
                model_id,
                "V",
                str(output_dir / "potential_slice.png"),
                fmt="png",
                unit="V",
                slice_axis="y",
                slice_value=0.025,
            )
            (output_dir / "reproduce_capacitor.py").write_text(
                backend.get_model_script(model_id), encoding="utf-8"
            )
            print(f"Artifacts saved  : {output_dir.resolve()}")
        return 0
    finally:
        if model_id is not None:
            backend.model_close(model_id)
        backend.shutdown()


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark 03: 3D capacitor electrostatics")
    parser.add_argument("--backend", choices=["mock", "live"], default="mock")
    parser.add_argument("--live", action="store_true", help="Shortcut for --backend live")
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()
    mode = "live" if args.live else args.backend
    return run_benchmark(mode, args.output_dir)


if __name__ == "__main__":
    raise SystemExit(main())
