"""Benchmark 06: Open an existing model and run a parametric sweep.

Demonstrates loading an existing `.mph` model (or creating, saving, and reopening a
parameterized 3D aluminum heat-conduction baseline), sweeping a parameter across
multiple values, and exporting a summary CSV, comparison curve PNG, and `mph` script.
External models are copied into the output directory. Keep that copy for script replay.
Mock results are synthetic. A Mock baseline is a text placeholder.

Usage:
    python examples/06_parametric_sweep.py --backend mock
    python examples/06_parametric_sweep.py --live --output-dir outputs/bench06_sweep
    python examples/06_parametric_sweep.py --live --model-path model.mph --param T_hot --values 350,400,450,500
    python examples/06_parametric_sweep.py --live --param L --values 0.08,0.1 --unit m --field T --field-unit K
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from comsol_mcp.backends import ComsolBackend, create_backend
from comsol_mcp.config import ComsolMcpConfig


def _call(method: Callable[..., dict[str, Any]], *args: Any, **kwargs: Any) -> dict[str, Any]:
    result = method(*args, **kwargs)
    if not result["ok"]:
        raise RuntimeError(f"{method.__name__} failed: {result['errors']}")
    data = result.get("data")
    if not isinstance(data, dict):
        raise RuntimeError(f"{method.__name__} returned no data object")
    return data


def _stage_model(model_path: Path, output_dir: Path) -> Path:
    """Copy only the explicit input. The backend remains confined to output_dir."""
    source = model_path.expanduser().resolve(strict=True)
    if source.suffix.lower() != ".mph" or not source.is_file():
        raise ValueError("Expected a regular .mph file for --model-path")
    for name in ("sweep_summary.csv", "sweep_curve.png", "reproduce_sweep.py"):
        artifact = output_dir / name
        if artifact.exists() and artifact.samefile(source):
            raise ValueError(f"{name} points to the input model. Choose a new output directory.")
    if source.is_relative_to(output_dir):
        return source
    with (
        source.open("rb") as stream,
        NamedTemporaryFile(
            dir=output_dir, prefix="sweep_source_", suffix=".mph", delete=False
        ) as copy,
    ):
        shutil.copyfileobj(stream, copy)
        return Path(copy.name)


def _build_and_save_baseline(backend: ComsolBackend, baseline_path: Path) -> Path:
    created = _call(backend.model_create, "Bench06_HeatSweepBaseline", dim=3)
    model_id = created["model_id"]
    try:
        _call(
            backend.param_set,
            model_id,
            {"L": "0.1 [m]", "T_cold": "300 [K]", "T_hot": "400 [K]"},
        )
        _call(backend.geom_add_primitive, model_id, "Block", "blk1", {"size": ["L", "L", "L"]})
        faces = _call(backend.geom_build, model_id)["boundaries"]
        _call(backend.material_define, model_id, "mat1", "Aluminum", {}, preset="aluminum")
        _call(backend.physics_add, model_id, "ht", "HeatTransfer")
        for side, tag, temp in [("x_min", "t_cold", "T_cold"), ("x_max", "t_hot", "T_hot")]:
            entities = [f["id"] for f in faces if side in f["labels"]]
            if len(entities) != 1:
                raise ValueError(f"Expected one {side} face, found {entities}")
            _call(
                backend.boundary_add,
                model_id,
                "ht",
                tag,
                "TemperatureBoundary",
                2,
                {"T0": temp},
                selection_mode="entities",
                entities=entities,
            )
        _call(backend.mesh_build, model_id, preset="normal")
        saved = _call(backend.model_save, model_id, str(baseline_path))
        return Path(saved["saved_path"])
    finally:
        _call(backend.model_close, model_id)


def _plot_sweep(
    rows: list[dict[str, float]],
    param_name: str,
    field: str,
    unit: str,
    field_unit: str,
    backend_mode: str,
    out_png: Path,
) -> None:
    xs = [row["param_value"] for row in rows]
    max_vals = [row["field_max"] for row in rows]
    mean_vals = [row["field_mean"] for row in rows]

    fig, ax = plt.subplots(figsize=(7.2, 4.4), dpi=140)
    ax.plot(xs, max_vals, marker="o", linewidth=2.2, color="#d97706", label=f"max({field})")
    ax.plot(xs, mean_vals, marker="s", linewidth=2.0, color="#0f766e", label=f"mean({field})")
    ax.set_xlabel(f"{param_name} [{unit}]" if unit else param_name)
    ax.set_ylabel(f"{field} [{field_unit}]" if field_unit else f"{field} (native unit)")
    title = "Mock demo" if backend_mode == "mock" else "COMSOL sweep"
    ax.set_title(f"{title}: {field} vs. {param_name}")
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
    field_unit: str | None = None,
) -> int:
    if backend_mode not in {"live", "mock"}:
        raise ValueError("Expected a live or mock backend")
    if not values or not all(math.isfinite(val) for val in values):
        raise ValueError("--values requires one or more finite numbers")
    param_name, field, unit = param_name.strip(), field.strip(), unit.strip()
    if not param_name or not field:
        raise ValueError("--param and --field must be nonempty")
    if field_unit is None:
        field_unit = "K" if field == "T" else ""
    field_unit = field_unit.strip()
    output_dir = output_dir.expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    cfg = ComsolMcpConfig(
        backend="live" if backend_mode == "live" else "mock",
        cores=2,
        workspace_dir=output_dir,
        comsol_version=os.getenv("COMSOL_MCP_COMSOL_VERSION"),
    )
    backend = create_backend(cfg)
    model_id: str | None = None
    try:
        if model_path is not None:
            source = _stage_model(model_path, output_dir)
        else:
            source = _build_and_save_baseline(backend, output_dir / "baseline_heat3d.mph")
        opened = _call(backend.model_open, str(source))
        model_id = opened["model_id"]
        geom_tag = opened.get("geom_tag", "geom1")
        mesh_tag = backend.get_model_tree(model_id)["mesh"].get("mesh_tag", "mesh1")

        rows: list[dict[str, float]] = []
        for val in values:
            param_expr = f"{val} [{unit}]" if unit else str(val)
            _call(backend.param_set, model_id, {param_name: param_expr})
            _call(backend.geom_build, model_id, geom_tag=geom_tag)
            _call(backend.mesh_build, model_id, mesh_tag=mesh_tag, preset="normal")
            _call(backend.study_solve, model_id, study_tag="std1", study_type="Stationary")
            ev = _call(
                backend.field_evaluate, model_id, field, unit=field_unit or None, stats_only=True
            )
            stats = ev["stats"]
            if not stats["finite_nodes"] or not all(
                math.isfinite(stats[key]) for key in ("min", "max", "mean")
            ):
                raise ValueError(f"Invalid field statistics at {param_name}={param_expr}")
            rows.append(
                {
                    "param_value": val,
                    "field_min": float(stats["min"]),
                    "field_max": float(stats["max"]),
                    "field_mean": float(stats["mean"]),
                }
            )

        csv_path = output_dir / "sweep_summary.csv"
        metadata = {
            "backend": backend_mode,
            "status": "MOCK_ONLY" if backend_mode == "mock" else "SOLVED",
            "param_name": param_name,
            "param_unit": unit,
            "field": field,
            "field_unit": field_unit or "native",
        }
        with csv_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=[*metadata, *rows[0]])
            writer.writeheader()
            for row in rows:
                writer.writerow({**metadata, **row})

        curve_path = output_dir / "sweep_curve.png"
        _plot_sweep(rows, param_name, field, unit, field_unit, backend_mode, curve_path)

        script_path = output_dir / "reproduce_sweep.py"
        script = backend.get_model_script(model_id)
        if backend_mode == "mock":
            script = "# MOCK_ONLY demo. Live replay requires a real .mph input.\n" + script
        script_path.write_text(script, encoding="utf-8")

        print("=== Benchmark 06: Parametric Sweep ===")
        print(f"Backend          : {backend_mode} ({metadata['status']})")
        print(f"Model source     : {source}")
        print(f"Swept parameter  : {param_name} [{unit}] -> {values}")
        print(f"Evaluated field  : {field} [{metadata['field_unit']}]")
        for row in rows:
            print(
                f"  {param_name}={row['param_value']} -> "
                f"min={row['field_min']:.3f}, max={row['field_max']:.3f}, "
                f"mean={row['field_mean']:.3f}"
            )
        print(f"Summary CSV      : {csv_path.resolve()}")
        print(f"Sweep plot       : {curve_path.resolve()}")
        print(f"Python script    : {script_path.resolve()}")
        return 0
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"ERROR: {exc}")
        return 1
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
        help="Existing .mph to sweep. External inputs are copied into the output directory.",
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
        "--field-unit", help="Result unit. Defaults to K for T and native units otherwise."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("outputs/bench06_sweep"),
        help="Directory for sweep CSV, curve PNG, and mph script",
    )
    args = parser.parse_args()
    try:
        values = [float(item) for item in args.values.split(",")]
    except ValueError:
        parser.error("--values requires comma-separated numbers without empty entries")
    mode = "live" if args.live else args.backend
    try:
        return run_sweep(
            backend_mode=mode,
            model_path=args.model_path,
            param_name=args.param,
            values=values,
            unit=args.unit,
            field=args.field,
            output_dir=args.output_dir,
            field_unit=args.field_unit,
        )
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
