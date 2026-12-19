"""Benchmark 20: COMSOL 6.4 electrostatic force, Moving Mesh electromechanics & MEMS pull-in.

Demonstrates the 2-step `electrostatic_force_build` + `electrostatic_force_analyze` workflow
covering three verified topologies:
  - `es_parallel_plate_3d`: 4-way force agreement (analytical vs ForceCalculation vs es.dnTz vs
    solid.RFz) plus `es.unTz=0` silent-trap detection and SiO2 dielectric scaling.
  - `es_cantilever_3d`: 3D half-symmetry electrostatically actuated cantilever matching COMSOL 6.4
    official `electrostatically_actuated_cantilever.mph`, plus `include_moving_mesh=False` negative control.
  - `es_pull_in_2d`: 2D doubly-clamped MEMS resonator pull-in voltage fold-bifurcation tracking via
    `GlobalEquations`, cross-checked against official `biased_resonator_2d_pull_in.mph`.

Usage:
    python examples/20_electrostatic_force.py --backend mock
    python examples/20_electrostatic_force.py --backend mock --mode pull_in_2d --mcp-stdio
    python examples/20_electrostatic_force.py --live --mode parallel_plate_4way --output-dir outputs/es_pp
    python examples/20_electrostatic_force.py --live --mode cantilever_3d --output-dir outputs/es_cant
    python examples/20_electrostatic_force.py --live --mode pull_in_2d --output-dir outputs/es_pull
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from comsol_mcp.backends import create_backend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.electrostatic_force import analyze_electrostatic_force, build_electrostatic_force

# (topology, spec_params, default_sweep_values)
MODE_CONFIG: dict[str, tuple[str, dict[str, Any], list[float]]] = {
    "parallel_plate_4way": (
        "es_parallel_plate_3d",
        {"plate_length_m": 100e-6, "plate_width_m": 100e-6, "plate_thickness_m": 5e-6, "air_gap_m": 10e-6, "sweep_layers": 3},
        [2.0, 5.0, 10.0, 20.0, 50.0],
    ),
    "parallel_plate_dielectric": (
        "es_parallel_plate_3d",
        {
            "plate_length_m": 100e-6,
            "plate_width_m": 100e-6,
            "plate_thickness_m": 5e-6,
            "air_gap_m": 10e-6,
            "dielectric_relative_permittivity": 3.9,
            "sweep_layers": 3,
        },
        [2.0, 5.0, 10.0, 20.0, 50.0],
    ),
    "cantilever_3d": (
        "es_cantilever_3d",
        {"include_moving_mesh": True, "mesh_preset": "normal"},
        [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 6.05, 6.1],
    ),
    "cantilever_no_moving_mesh": (
        "es_cantilever_3d",
        {"include_moving_mesh": False, "mesh_preset": "normal"},
        [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 6.05, 6.1],
    ),
    "pull_in_2d": (
        "es_pull_in_2d",
        {"pull_in_mode": "displacement_controlled", "include_moving_mesh": True, "mesh_preset": "normal"},
        [-0.05, -0.10, -0.15, -0.20, -0.25, -0.30, -0.32, -0.34, -0.35, -0.36, -0.37, -0.38, -0.40, -0.42, -0.45],
    ),
    "pull_in_2d_voltage_sweep": (
        "es_pull_in_2d",
        {"pull_in_mode": "voltage_sweep", "include_moving_mesh": True, "mesh_preset": "normal"},
        [10.0, 20.0, 35.0, 50.0, 60.0, 63.0],
    ),
}


def _decode_mcp_response(response: Any) -> dict[str, Any]:
    result = response.structuredContent
    if result is None and response.content and response.content[0].type == "text":
        result = json.loads(response.content[0].text)
    if response.isError or not isinstance(result, dict):
        raise RuntimeError(f"MCP tool call failed: {response}")
    return result


async def _run_via_mcp_stdio(
    backend_mode: str,
    topology: str,
    params: dict[str, Any],
    sweep_values: list[float],
    output_dir: Path | None,
) -> int:
    args = [
        "-X",
        "utf8",
        "-m",
        "comsol_mcp.cli",
        "serve",
        "--backend",
        backend_mode,
        "--transport",
        "stdio",
        "--session",
        "client-server",
        "--cores",
        "4",
    ]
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
            await session.call_tool("electrostatic_force_build", {"topology": topology, "params": params})
        )
        if not built.get("ok"):
            print("BUILD ERROR:", built.get("errors"))
            return 1
        model_id = str(built["data"]["model_id"])
        try:
            analyzed = _decode_mcp_response(
                await session.call_tool(
                    "electrostatic_force_analyze",
                    {
                        "model_id": model_id,
                        "sweep_values": sweep_values,
                        "output_dir": str(output_dir.resolve()) if output_dir else None,
                    },
                )
            )
            if not analyzed.get("ok"):
                print("ANALYZE ERROR:", analyzed.get("errors"))
                return 1
            return _print_summary(backend_mode, topology, analyzed["data"], built.get("warnings", []), True)
        finally:
            await session.call_tool("model_manage", {"action": "close", "model_id": model_id})


def _run_direct(
    backend_mode: str,
    topology: str,
    params: dict[str, Any],
    sweep_values: list[float],
    output_dir: Path | None,
) -> int:
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
    cfg = ComsolMcpConfig(
        backend="live" if backend_mode == "live" else "mock",
        cores=4,
        workspace_dir=output_dir.resolve() if output_dir is not None else None,
    )
    backend = create_backend(cfg)
    model_id: str | None = None
    try:
        built = build_electrostatic_force(backend, topology=topology, spec=params)
        if not built.get("ok"):
            print("BUILD ERROR:", built.get("errors"))
            return 1
        model_id = str(built["data"]["model_id"])
        analyzed = analyze_electrostatic_force(
            backend,
            model_id=model_id,
            sweep_values=sweep_values,
            output_dir=str(output_dir.resolve()) if output_dir is not None else None,
            workspace_dir=cfg.workspace_dir,
        )
        if not analyzed.get("ok"):
            print("ANALYZE ERROR:", analyzed.get("errors"))
            return 1
        return _print_summary(backend_mode, topology, analyzed["data"], built.get("warnings", []), False)
    finally:
        if model_id is not None:
            backend.model_close(model_id)
        backend.shutdown()


def _print_summary(
    backend_mode: str,
    topology: str,
    data: dict[str, Any],
    warnings: list[str],
    via_stdio: bool,
) -> int:
    print(f"=== Benchmark 20: Electrostatic Force ({topology}) ===")
    print(f"Backend        : {backend_mode} (mcp_stdio={via_stdio})")
    print(f"Solutions      : {data['num_solutions']}")
    print(f"Checks         : {json.dumps(data['verification_checks'])}")
    if warnings:
        print(f"Warnings       : {warnings}")
    if data.get("artifacts"):
        print(f"Artifacts      : {data['artifacts'].get('csv_path')}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark 20: Electrostatic force & MEMS pull-in")
    parser.add_argument("--backend", choices=["mock", "live"], default="mock")
    parser.add_argument("--live", action="store_true", help="Shortcut for --backend live")
    parser.add_argument("--mcp-stdio", action="store_true", help="Run via MCP stdio subprocess")
    parser.add_argument(
        "--mode",
        choices=[*MODE_CONFIG.keys(), "all"],
        default="parallel_plate_4way",
    )
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()

    mode_backend = "live" if args.live else args.backend
    selected = list(MODE_CONFIG.keys()) if args.mode == "all" else [args.mode]
    rc = 0
    for m in selected:
        topo, params, sweep = MODE_CONFIG[m]
        out = (args.output_dir / m) if (args.output_dir and len(selected) > 1) else args.output_dir
        if args.mcp_stdio:
            rc |= asyncio.run(_run_via_mcp_stdio(mode_backend, topo, params, sweep, out))
        else:
            rc |= _run_direct(mode_backend, topo, params, sweep, out)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
