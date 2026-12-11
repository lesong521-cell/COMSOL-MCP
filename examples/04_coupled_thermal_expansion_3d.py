"""Benchmark 04: 3D coupled HeatTransfer + SolidMechanics ThermalExpansion.

Validates COMSOL 6.4 coupled thermo-mechanical expansion on a 0.1m Aluminum bar
fixed at x=0 (300 K) and heated to 400 K at x=0.1m against the 1D analytical
reference delta_L = alpha * mean_dT * L = 23e-6 * 50 * 0.1 = 115.0 um.

Usage:
    python examples/04_coupled_thermal_expansion_3d.py --backend mock
    python examples/04_coupled_thermal_expansion_3d.py --live --output-dir outputs/bench04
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
        model_id = backend.model_create("Bench04_ThermalExpansion3D", dim=3)["data"]["model_id"]
        backend.param_set(model_id, {"Lx": "0.1 [m]", "Ly": "0.02 [m]", "Lz": "0.02 [m]"})
        backend.geom_add_primitive(model_id, "Block", "blk1", {"size": ["Lx", "Ly", "Lz"]})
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

        backend.physics_add(model_id, "solid", "SolidMechanics")
        backend.boundary_add(
            model_id,
            "solid",
            "fix_left",
            "Fixed",
            2,
            {},
            selection_mode="entities",
            entities=[x_min_id],
        )
        backend.multiphysics_add(
            model_id,
            "tef1",
            "ThermalExpansion",
            options={"solid_tag": "solid", "Tref": "300 [K]", "temp_expr": "T"},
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

        ev_t = backend.field_evaluate(model_id, "T", unit="K", stats_only=True)
        ev_d = backend.field_evaluate(model_id, "solid.disp", unit="m", stats_only=True)
        t_stats = ev_t["data"]["stats"]
        max_disp = ev_d["data"]["stats"]["max"]
        analytical_1d = 23e-6 * 50.0 * 0.1

        print("=== Benchmark 04: 3D Coupled Thermal Expansion ===")
        print(f"Backend          : {backend_mode}")
        print(f"Auto boundaries  : x_min={x_min_id}, x_max={x_max_id}")
        print(f"Preflight warns  : {len(warnings)}")
        print(f"T min / max (K)  : {t_stats['min']:.3f} / {t_stats['max']:.3f}")
        print(
            f"Max disp (um)    : {max_disp * 1e6:.3f} "
            f"(1D analytical={analytical_1d * 1e6:.3f} um)"
        )

        if output_dir is not None:
            output_dir.mkdir(parents=True, exist_ok=True)
            backend.result_export(
                model_id,
                "T",
                str(output_dir / "coupled_temperature.png"),
                fmt="png",
                unit="K",
                slice_axis="z",
                slice_value=0.01,
            )
            backend.result_export(
                model_id,
                "solid.disp",
                str(output_dir / "coupled_displacement.png"),
                fmt="png",
                unit="m",
                slice_axis="z",
                slice_value=0.01,
            )
            (output_dir / "reproduce_coupled_thermal_expansion.py").write_text(
                backend.get_model_script(model_id), encoding="utf-8"
            )
            print(f"Artifacts saved  : {output_dir.resolve()}")
        return 0
    finally:
        if model_id is not None:
            backend.model_close(model_id)
        backend.shutdown()


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark 04: 3D coupled thermal expansion")
    parser.add_argument("--backend", choices=["mock", "live"], default="mock")
    parser.add_argument("--live", action="store_true", help="Shortcut for --backend live")
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()
    mode = "live" if args.live else args.backend
    return run_benchmark(mode, args.output_dir)


if __name__ == "__main__":
    raise SystemExit(main())
