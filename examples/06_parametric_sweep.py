"""Benchmark 06: Open an existing model and run a parametric sweep.

Demonstrates loading an existing `.mph` model (or creating, saving, and reopening a
parameterized 3D aluminum heat-conduction baseline), sweeping a parameter across
multiple values, and exporting a summary CSV, comparison curve PNG, and `mph` script.

Usage:
    python examples/06_parametric_sweep.py --backend mock
    python examples/06_parametric_sweep.py --live --output-dir outputs/bench06_sweep
    python examples/06_parametric_sweep.py --live --model-path model.mph --param T_hot --values 350,400,450,500
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from comsol_mcp.backends import create_backend
from comsol_mcp.config import ComsolMcpConfig


def _find_boundary(boundaries: list[dict[str, Any]], label: str) -> int:
    for item in boundaries:
        if label in item.get("labels", []):
            return int(item["id"])
    raise RuntimeError(f"Could not find boundary with label '{label}'")


def _build_and_save_baseline(backend: Any, baseline_path: Path) -> str:
    created = backend.model_create("Bench06_HeatSweepBaseline", dim=3)
    if not created["ok"]:
        raise RuntimeError(f"model_create failed: {created['errors']}")
    model_id = str(created["data"]["model_id"])

    backend.param_set(
        model_id,
        {"L": "0.1 [m]", "T_cold": "300 [K]", "T_hot": "400 [K]"},
    )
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
        {"T0": "T_cold"},
        selection_mode="entities",
        entities=[x_min_id],
    )
    backend.boundary_add(
        model_id,
        "ht",
        "t_hot",
        "TemperatureBoundary",
        2,
        {"T0": "T_hot"},
        selection_mode="entities",
        entities=[x_max_id],
    )
    backend.mesh_build(model_id, preset="normal")

    saved = backend.model_save(model_id, str(baseline_path))
    if not saved["ok"]:
        raise RuntimeError(f"model_save failed: {saved['errors']}")
    backend.model_close(model_id)

    reopened = backend.model_open(str(baseline_path))
    if not reopened["ok"]:
        raise RuntimeError(f"model_open failed: {reopened['errors']}")
    return str(reopened["data"]["model_id"])


def _plot_sweep(
    rows: list[dict[str, float]],
    param_name: str,
    field: str,
    unit: str,
    out_png: Path,
) -> None:
    xs = [row["param_value"] for row in rows]
    max_vals = [row["field_max"] for row in rows]
    mean_vals = [row["field_mean"] for row in rows]

    fig, ax = plt.subplots(figsize=(7.2, 4.4), dpi=140)
    ax.plot(xs, max_vals, marker="o", linewidth=2.2, color="#d97706", label=f"max({field})")
    ax.plot(xs, mean_vals, marker="s", linewidth=2.0, color="#0f766e", label=f"mean({field})")
    ax.set_xlabel(f"{param_name} [{unit}]" if unit else param_name)
    ax.set_ylabel(f"{field} [{unit}]" if unit else field)
    ax.set_title(f"Parametric Sweep: {field} vs. {param_name}")
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.legend(frameon=False)
    fig.tight_layout()
    fig.savefig(out_png)
    plt.close(fig)


def run_sweep(
    backend_mode: str,
    model_path: Path | None,
    param_name: str,
    values: list[float],
    unit: str,
    field: str,
    output_dir: Path,
) -> int:
    output_dir.mkdir(parents=True, exist_ok=True)
    cfg = ComsolMcpConfig(
        backend="live" if backend_mode == "live" else "mock",
        cores=2,
        workspace_dir=output_dir.resolve(),
    )
    backend = create_backend(cfg)
    model_id: str | None = None
    try:
        if model_path is not None:
            opened = backend.model_open(str(model_path))
            if not opened["ok"]:
                print("ERROR:", opened["errors"])
                return 1
            model_id = str(opened["data"]["model_id"])
            source_desc = str(model_path)
        else:
            baseline_path = output_dir / "baseline_heat3d.mph"
            model_id = _build_and_save_baseline(backend, baseline_path)
            source_desc = str(baseline_path)

        rows: list[dict[str, float]] = []
        for val in values:
            param_expr = f"{val:g} [{unit}]" if unit else f"{val:g}"
            pset = backend.param_set(model_id, {param_name: param_expr})
            if not pset["ok"]:
                print("ERROR:", pset["errors"])
                return 1

            built = backend.geom_build(model_id)
            if not built["ok"]:
                print("ERROR:", built["errors"])
                return 1

            meshed = backend.mesh_build(model_id, preset="normal")
            if not meshed["ok"]:
                print("ERROR:", meshed["errors"])
                return 1

            solved = backend.study_solve(model_id, study_tag="std1", study_type="Stationary")
            if not solved["ok"]:
                print("ERROR:", solved["errors"])
                return 1

            ev = backend.field_evaluate(model_id, field, unit=unit or None, stats_only=True)
            if not ev["ok"]:
                print("ERROR:", ev["errors"])
                return 1

            stats = ev["data"]["stats"]
            rows.append(
                {
                    "param_value": val,
                    "field_min": float(stats["min"]),
                    "field_max": float(stats["max"]),
                    "field_mean": float(stats["mean"]),
                }
            )

        csv_path = output_dir / "sweep_summary.csv"
        with csv_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(
                fh,
                fieldnames=["param_name", "param_value", "field_min", "field_max", "field_mean"],
            )
            writer.writeheader()
            for row in rows:
                writer.writerow({"param_name": param_name, **row})

        curve_path = output_dir / "sweep_curve.png"
        _plot_sweep(rows, param_name, field, unit, curve_path)

        script_path = output_dir / "reproduce_sweep.py"
        script_path.write_text(backend.get_model_script(model_id), encoding="utf-8")

        print("=== Benchmark 06: Parametric Sweep ===")
        print(f"Backend          : {backend_mode}")
        print(f"Model source     : {source_desc}")
        print(f"Swept parameter  : {param_name} -> {values}")
        for row in rows:
            print(
                f"  {param_name}={row['param_value']:g} -> "
                f"min={row['field_min']:.3f}, max={row['field_max']:.3f}, "
                f"mean={row['field_mean']:.3f}"
            )
        print(f"Summary CSV      : {csv_path.resolve()}")
        print(f"Sweep plot       : {curve_path.resolve()}")
        print(f"Python script    : {script_path.resolve()}")
        return 0
    finally:
        if model_id is not None:
            backend.model_close(model_id)
        backend.shutdown()


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark 06: Parametric sweep on a model")
    parser.add_argument("--backend", choices=["mock", "live"], default="mock")
    parser.add_argument("--live", action="store_true", help="Shortcut for --backend live")
    parser.add_argument(
        "--model-path",
        type=Path,
        default=None,
        help="Optional path to an existing .mph model to open and sweep",
    )
    parser.add_argument("--param", default="T_hot", help="Parameter name to sweep")
    parser.add_argument(
        "--values",
        default="350,400,450,500",
        help="Comma-separated numeric parameter values",
    )
    parser.add_argument("--unit", default="K", help="Unit string appended to swept values")
    parser.add_argument("--field", default="T", help="Field expression to evaluate")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("outputs/bench06_sweep"),
        help="Directory for sweep CSV, curve PNG, and mph script",
    )
    args = parser.parse_args()
    values = [float(item.strip()) for item in args.values.split(",") if item.strip()]
    mode = "live" if args.live else args.backend
    return run_sweep(
        backend_mode=mode,
        model_path=args.model_path,
        param_name=args.param,
        values=values,
        unit=args.unit,
        field=args.field,
        output_dir=args.output_dir,
    )


if __name__ == "__main__":
    raise SystemExit(main())
