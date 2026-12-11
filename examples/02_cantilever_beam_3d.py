"""Benchmark 02: 3D steel cantilever beam under end shear traction.

Usage:
    python examples/02_cantilever_beam_3d.py --backend mock
    python examples/02_cantilever_beam_3d.py --live --output-dir outputs/bench02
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
        model_id = backend.model_create("Bench02_CantileverBeam3D", dim=3)["data"]["model_id"]
        backend.geom_add_primitive(model_id, "Block", "blk1", {"size": ["0.1", "0.02", "0.02"]})
        built = backend.geom_build(model_id)
        boundaries = built["data"]["boundaries"]
        x_min_id = _find_boundary(boundaries, "x_min")
        x_max_id = _find_boundary(boundaries, "x_max")

        backend.material_define(model_id, "mat1", "Steel", {}, preset="steel")
        backend.physics_add(model_id, "solid", "SolidMechanics")
        backend.boundary_add(
            model_id,
            "solid",
            "fix1",
            "Fixed",
            2,
            {},
            selection_mode="entities",
            entities=[x_min_id],
        )
        backend.boundary_add(
            model_id,
            "solid",
            "load1",
            "BoundaryLoad",
            2,
            {"forceReferenceArea": ["0", "0", "-1e5[Pa]"]},
            selection_mode="entities",
            entities=[x_max_id],
        )
        backend.mesh_build(model_id, preset="normal")
        solved = backend.study_solve(model_id, study_tag="std1", study_type="Stationary")
        if not solved["ok"]:
            print("ERROR:", solved["errors"])
            return 1

        ev = backend.field_evaluate(model_id, "solid.disp", unit="m", stats_only=True)
        max_disp = ev["data"]["stats"]["max"]
        # Euler-Bernoulli reference: delta = F*L^3 / (3*E*I), F = 1e5 * 0.02 * 0.02 = 40 N
        eb_ref = (40.0 * (0.1**3)) / (3.0 * 200e9 * (0.02 * (0.02**3) / 12.0))

        print("=== Benchmark 02: 3D Steel Cantilever Beam ===")
        print(f"Backend          : {backend_mode}")
        print(f"Auto boundaries  : fixed(x_min)={x_min_id}, load(x_max)={x_max_id}")
        print(f"Max disp (um)    : {max_disp * 1e6:.3f} (Euler-Bernoulli ref={eb_ref * 1e6:.3f} um)")

        if output_dir is not None:
            output_dir.mkdir(parents=True, exist_ok=True)
            backend.result_export(
                model_id,
                "solid.disp",
                str(output_dir / "displacement_slice.png"),
                fmt="png",
                unit="m",
                slice_axis="y",
                slice_value=0.01,
            )
            (output_dir / "reproduce_cantilever.py").write_text(
                backend.get_model_script(model_id), encoding="utf-8"
            )
            print(f"Artifacts saved  : {output_dir.resolve()}")
        return 0
    finally:
        if model_id is not None:
            backend.model_close(model_id)
        backend.shutdown()


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark 02: 3D cantilever beam")
    parser.add_argument("--backend", choices=["mock", "live"], default="mock")
    parser.add_argument("--live", action="store_true", help="Shortcut for --backend live")
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()
    mode = "live" if args.live else args.backend
    return run_benchmark(mode, args.output_dir)


if __name__ == "__main__":
    raise SystemExit(main())
