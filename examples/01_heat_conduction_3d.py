"""Benchmark 01: 3D steady-state aluminum heat conduction (Fourier linear law).

Usage:
    python examples/01_heat_conduction_3d.py --backend mock
    python examples/01_heat_conduction_3d.py --live --output-dir outputs/bench01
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
        model_id = backend.model_create("Bench01_HeatConduction3D", dim=3)["data"]["model_id"]
        backend.param_set(model_id, {"L": "0.1 [m]"})
        backend.geom_add_primitive(model_id, "Block", "blk1", {"size": ["L", "L", "L"]})
        built = backend.geom_build(model_id)
        boundaries = built["data"]["boundaries"]
        x_min_id = _find_boundary(boundaries, "x_min")
        x_max_id = _find_boundary(boundaries, "x_max")

        backend.material_define(model_id, "mat1", "Aluminum", {}, preset="aluminum")
        backend.physics_add(model_id, "ht", "HeatTransfer")
        backend.boundary_add(
            model_id,
            "ht",
            "t_cold",
            "TemperatureBoundary",
            2,
            {"T0": "300 [K]"},
            selection_mode="entities",
            entities=[x_min_id],
        )
        backend.boundary_add(
            model_id,
            "ht",
            "t_hot",
            "TemperatureBoundary",
            2,
            {"T0": "400 [K]"},
            selection_mode="entities",
            entities=[x_max_id],
        )
        backend.mesh_build(model_id, preset="normal")
        solved = backend.study_solve(model_id, study_tag="std1", study_type="Stationary")
        if not solved["ok"]:
            print("ERROR:", solved["errors"])
            return 1

        ev = backend.field_evaluate(model_id, "T", unit="K", points=[[0.05, 0.05, 0.05]])
        stats = ev["data"]["stats"]
        probe = ev["data"]["probes"][0]
        node_x = probe["nearest_coords"][0]
        expected_t = 300.0 + 100.0 * node_x / 0.1
        err_k = abs(probe["value"] - expected_t)

        print("=== Benchmark 01: 3D Heat Conduction ===")
        print(f"Backend          : {backend_mode}")
        print(f"Auto boundaries  : x_min={x_min_id}, x_max={x_max_id}")
        print(f"T min / max (K)  : {stats['min']:.3f} / {stats['max']:.3f}")
        print(f"Probe x (m)      : {node_x:.6f} (nearest node to requested midpoint)")
        print(f"Probe T (K)      : {probe['value']:.6f} (analytical={expected_t:.6f}, |err|={err_k:.3g} K)")

        if output_dir is not None:
            output_dir.mkdir(parents=True, exist_ok=True)
            backend.result_export(
                model_id,
                "T",
                str(output_dir / "temperature_slice.png"),
                fmt="png",
                unit="K",
                slice_axis="z",
                slice_value=0.05,
            )
            script = backend.get_model_script(model_id)
            (output_dir / "reproduce_heat3d.py").write_text(script, encoding="utf-8")
            print(f"Artifacts saved  : {output_dir.resolve()}")
        return 0
    finally:
        if model_id is not None:
            backend.model_close(model_id)
        backend.shutdown()


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark 01: 3D heat conduction")
    parser.add_argument("--backend", choices=["mock", "live"], default="mock")
    parser.add_argument("--live", action="store_true", help="Shortcut for --backend live")
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()
    mode = "live" if args.live else args.backend
    return run_benchmark(mode, args.output_dir)


if __name__ == "__main__":
    raise SystemExit(main())
