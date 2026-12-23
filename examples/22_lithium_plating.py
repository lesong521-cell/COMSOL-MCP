"""Benchmark 22: COMSOL 6.4 lithium plating, dendrite growth, pulse-reverse & Sand's time.

Demonstrates the 2-step `lithium_plating_build` + `lithium_plating_analyze` workflow and
real-machine COMSOL native PNG export (`format="native_png"`):
  - `dendrite_dc`: 2D DC lithium plating on a Gaussian protrusion seed with Deformed Geometry.
  - `dendrite_pulse_reverse`: Dual SecondaryCurrentDistribution pulse-reverse plating suppressing
    protrusion amplification (matching COMSOL's `pulse_reverse_plating.mph` architecture).
  - `dendrite_static_control`: Negative control with `include_deformed_geometry=False` (dy = 0).
  - `dendrite_tertiary`: 2D Nernst-Planck binary LiPF6 concentration polarization + deformed dendrite.
  - `plating_1d_onset`: 1D Li+ depletion vs analytical Sand's equation.
  - `official_pulse_reverse`: Opens a temporary copy of `pulse_reverse_plating.mph`, solves `std1`,
    and exports a native COMSOL 2D render.

Usage:
    python examples/22_lithium_plating.py --backend mock
    python examples/22_lithium_plating.py --live --mode all --output-dir outputs/li_live
    python examples/22_lithium_plating.py --backend mock --mode dendrite_dc --mcp-stdio
"""

from __future__ import annotations

import argparse
import asyncio
import glob
import json
import shutil
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from comsol_mcp.backends import create_backend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.lithium_plating import analyze_lithium_plating, build_lithium_plating

MODE_CONFIG: dict[str, tuple[str, dict[str, Any], float, int]] = {
    "dendrite_dc": (
        "li_dendrite_growth_2d",
        {
            "plating_mode": "dc",
            "include_deformed_geometry": True,
            "avg_current_density_A_m2": 40.0,
            "plating_time_s": 1200.0,
        },
        1200.0,
        10,
    ),
    "dendrite_pulse_reverse": (
        "li_dendrite_growth_2d",
        {
            "plating_mode": "pulse_reverse",
            "include_deformed_geometry": True,
            "avg_current_density_A_m2": 40.0,
            "reverse_current_density_A_m2": -400.0,
            "forward_duty_cycle": 0.90,
            "plating_time_s": 1200.0,
        },
        1200.0,
        10,
    ),
    "dendrite_static_control": (
        "li_dendrite_growth_2d",
        {
            "plating_mode": "dc",
            "include_deformed_geometry": False,
            "avg_current_density_A_m2": 40.0,
            "plating_time_s": 1200.0,
        },
        1200.0,
        5,
    ),
    "dendrite_tertiary": (
        "li_dendrite_tertiary_2d",
        {
            "include_deformed_geometry": True,
            "avg_current_density_A_m2": 40.0,
            "i0_A_m2": 100.0,
            "plating_time_s": 600.0,
        },
        600.0,
        10,
    ),
    "plating_1d_onset": (
        "li_plating_1d_onset",
        {
            "separator_height_m": 100e-6,
            "avg_current_density_A_m2": 80.0,
            "i0_A_m2": 100.0,
            "plating_time_s": 40.0,
        },
        40.0,
        8,
    ),
}


def _decode_mcp_response(response: Any) -> dict[str, Any]:
    result = response.structuredContent
    if result is None and response.content and response.content[0].type == "text":
        result = json.loads(response.content[0].text)
    if response.isError or not isinstance(result, dict):
        raise RuntimeError(f"MCP tool call failed: {response}")
    return result


def _run_official_mph(backend: Any, pattern: str, png_name: str, plot_group: str | None, output_dir: Path | None) -> int:
    hits = glob.glob(
        rf"D:\COMSOL\COMSOL64\Multiphysics\applications\**\*{pattern}*.mph",
        recursive=True,
    )
    if not hits:
        print(f"Official {pattern}.mph not found; skipping.")
        return 0
    work_dir = (output_dir or Path("outputs/li_official")).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    tmp_mph = work_dir / f"{pattern}_copy.mph"
    shutil.copy2(hits[0], tmp_mph)
    try:
        opened = backend.model_open(str(tmp_mph), name=f"Official_{pattern}")
        if not opened.get("ok"):
            print("OPEN ERROR:", opened.get("errors"))
            return 1
        mid = str(opened["data"]["model_id"])
        try:
            with backend._lock:
                state = backend._models[mid]
                state.pymodel.java.study("std1").run()
                state.solved = True
            out_png = work_dir / png_name
            exp = backend.result_export(
                mid,
                "phil",
                str(out_png),
                fmt="native_png",
                plot_group=plot_group,
                dataset_tag="dset1",
                title=f"Official COMSOL {pattern}.mph Native Result",
            )
            print(f"[live] official_{pattern}: export_ok={exp.get('ok')}, err={exp.get('errors')}, png={out_png}")
            return 0 if exp.get("ok") else 1
        finally:
            backend.model_close(mid)
    finally:
        if tmp_mph.exists():
            tmp_mph.unlink(missing_ok=True)


async def _run_via_mcp_stdio(
    backend_mode: str,
    topology: str,
    params: dict[str, Any],
    plating_time_s: float,
    num_steps: int,
    output_dir: Path | None,
) -> int:
    args = ["-X", "utf8", "-m", "comsol_mcp.cli", "serve", "--backend", backend_mode, "--transport", "stdio", "--cores", "4"]
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        args.extend(["--workspace-dir", str(output_dir.resolve())])
    server = StdioServerParameters(command=sys.executable, args=args)
    async with (
        stdio_client(server) as (reader, writer),
        ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=360)) as session,
    ):
        await session.initialize()
        built = _decode_mcp_response(
            await session.call_tool("lithium_plating_build", {"topology": topology, "params": params})
        )
        if not built.get("ok"):
            print("BUILD ERROR:", built.get("errors"))
            return 1
        mid = str(built["data"]["model_id"])
        try:
            analyzed = _decode_mcp_response(
                await session.call_tool(
                    "lithium_plating_analyze",
                    {
                        "model_id": mid,
                        "plating_time_s": plating_time_s,
                        "num_time_steps": num_steps,
                        "output_dir": str(output_dir.resolve()) if output_dir else None,
                    },
                )
            )
            if not analyzed.get("ok"):
                print("ANALYZE ERROR:", analyzed.get("errors"))
                return 1
            data = analyzed["data"]
            print(f"[mcp:{backend_mode}] {topology}: checks={data['verification_checks']}")
            return 0 if data["verification_checks"].get("passed") else 1
        finally:
            await session.call_tool("model_manage", {"action": "close", "model_id": mid})


def main() -> int:
    parser = argparse.ArgumentParser(description="COMSOL 6.4 lithium plating benchmark runner.")
    parser.add_argument("--backend", choices=["mock", "live"], default="mock")
    parser.add_argument("--live", action="store_true", help="Shortcut for --backend live.")
    parser.add_argument("--mcp-stdio", action="store_true", help="Run via FastMCP stdio transport.")
    parser.add_argument(
        "--mode",
        choices=[*MODE_CONFIG.keys(), "official_pulse_reverse", "official_li_plating_deform", "all"],
        default="dendrite_dc",
    )
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()
    backend_mode = "live" if args.live else args.backend
    modes = (
        [*MODE_CONFIG.keys(), *(["official_pulse_reverse"] if backend_mode == "live" else [])]
        if args.mode == "all"
        else [args.mode]
    )

    if args.mcp_stdio:
        rc = 0
        for mode in modes:
            if mode.startswith("official_"):
                continue
            topo, params, t_end, n_steps = MODE_CONFIG[mode]
            rc |= asyncio.run(_run_via_mcp_stdio(backend_mode, topo, params, t_end, n_steps, args.output_dir))
        return rc

    if args.output_dir is not None:
        args.output_dir.mkdir(parents=True, exist_ok=True)
    cfg = ComsolMcpConfig(
        backend=backend_mode,
        cores=4,
        workspace_dir=args.output_dir.resolve() if args.output_dir is not None else None,
    )
    backend = create_backend(cfg)
    rc = 0
    try:
        for mode in modes:
            if mode == "official_pulse_reverse":
                if backend_mode != "live":
                    continue
                rc |= _run_official_mph(
                    backend,
                    "pulse_reverse_plating",
                    "li_official_pulse_reverse_native.png",
                    "pg5",
                    args.output_dir,
                )
                continue
            if mode == "official_li_plating_deform":
                if backend_mode != "live":
                    continue
                rc |= _run_official_mph(
                    backend,
                    "li_plating_with_deformation",
                    "li_official_plating_deform_native.png",
                    None,
                    args.output_dir,
                )
                continue
            topo, params, t_end, n_steps = MODE_CONFIG[mode]
            built = build_lithium_plating(backend, topology=topo, name=f"Li_{mode}", spec=params)
            if not built.get("ok"):
                print(f"[{mode}] BUILD ERROR:", built.get("errors"))
                rc = 1
                continue
            mid = str(built["data"]["model_id"])
            try:
                analyzed = analyze_lithium_plating(
                    backend,
                    model_id=mid,
                    plating_time_s=t_end,
                    num_time_steps=n_steps,
                    output_dir=str(args.output_dir.resolve()) if args.output_dir else None,
                    workspace_dir=cfg.workspace_dir,
                )
                if not analyzed.get("ok"):
                    print(f"[{mode}] ANALYZE ERROR:", analyzed.get("errors"))
                    rc = 1
                    continue
                data = analyzed["data"]
                print(f"[{backend_mode}] {mode}: checks={json.dumps(data['verification_checks'])}")
                print(f"  rows_first={json.dumps(data['rows'][0])}, rows_last={json.dumps(data['rows'][-1])}")
                if data.get("artifacts"):
                    print(f"  artifacts={json.dumps(data['artifacts'])}")
                if not data["verification_checks"].get("passed"):
                    rc = 1
            finally:
                backend.model_close(mid)
    finally:
        backend.shutdown()
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
