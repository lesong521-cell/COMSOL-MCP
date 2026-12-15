"""Benchmark 17: Air-battery cathode mass transport (O2 diffusion + concentration-dependent ORR).

Demonstrates the 2-step `air_cathode_build` + `air_cathode_analyze` workflow powered by
COMSOL `DilutedSpecies` + `SecondaryCurrentDistribution` (`ConcentrationDependentKinetics`),
native Stationary `auxiliary_sweep` continuation, analytical limiting-current verification,
under-rib O2 starvation visualization, and Faraday O2 mass conservation checks.

Usage:
    python examples/17_air_battery_cathode.py --backend mock
    python examples/17_air_battery_cathode.py --backend mock --mode air2d --mcp-stdio
    python examples/17_air_battery_cathode.py --live --mode air1d --output-dir outputs/bench17_air1d
    python examples/17_air_battery_cathode.py --live --mode air2d --output-dir outputs/bench17_air2d
    python examples/17_air_battery_cathode.py --live --mode no_coupling --output-dir outputs/bench17_nocouple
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

from comsol_mcp.air_battery import analyze_air_cathode, build_air_cathode
from comsol_mcp.backends import create_backend
from comsol_mcp.config import ComsolMcpConfig

MODE_CONFIG: dict[str, tuple[str, dict[str, Any], list[float]]] = {
    "air1d": (
        "air_cathode_1d",
        {"concentration_coupling": True},
        [1.35, 1.25, 1.15, 1.05, 0.95, 0.85, 0.70, 0.55],
    ),
    "air2d": (
        "air_cathode_2d",
        {"concentration_coupling": True},
        [1.30, 1.15, 1.00, 0.85, 0.70, 0.55],
    ),
    "air3d": (
        "air_cathode_3d",
        {"concentration_coupling": True},
        [1.30, 1.00, 0.70],
    ),
    "no_coupling": (
        "air_cathode_1d",
        {"concentration_coupling": False},
        [1.25, 1.05, 0.85],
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
    voltages: list[float],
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
        "2",
    ]
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        args.extend(["--workspace-dir", str(output_dir.resolve())])

    server = StdioServerParameters(command=sys.executable, args=args)
    async with (
        stdio_client(server) as (reader, writer),
        ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=240)) as session,
    ):
        await session.initialize()
        built = _decode_mcp_response(
            await session.call_tool(
                "air_cathode_build",
                {"topology": topology, "params": params},
            )
        )
        if not built.get("ok"):
            print("BUILD ERROR:", built.get("errors"))
            return 1
        model_id = str(built["data"]["model_id"])
        try:
            analyzed = _decode_mcp_response(
                await session.call_tool(
                    "air_cathode_analyze",
                    {
                        "model_id": model_id,
                        "voltages": voltages,
                        "output_dir": str(output_dir.resolve()) if output_dir else None,
                    },
                )
            )
            if not analyzed.get("ok"):
                print("ANALYZE ERROR:", analyzed.get("errors"))
                return 1
            return _print_summary(
                backend_mode,
                topology,
                analyzed["data"],
                built.get("warnings", []),
                True,
            )
        finally:
            await session.call_tool("model_manage", {"action": "close", "model_id": model_id})


def _run_direct(
    backend_mode: str,
    topology: str,
    params: dict[str, Any],
    voltages: list[float],
    output_dir: Path | None,
) -> int:
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
    cfg = ComsolMcpConfig(
        backend="live" if backend_mode == "live" else "mock",
        cores=2,
        workspace_dir=output_dir.resolve() if output_dir is not None else None,
    )
    backend = create_backend(cfg)
    model_id: str | None = None
    try:
        built = build_air_cathode(backend, topology=topology, spec=params)
        if not built.get("ok"):
            print("BUILD ERROR:", built.get("errors"))
            return 1
        model_id = str(built["data"]["model_id"])
        analyzed = analyze_air_cathode(
            backend,
            model_id=model_id,
            voltages=voltages,
            output_dir=str(output_dir.resolve()) if output_dir is not None else None,
            workspace_dir=cfg.workspace_dir,
        )
        if not analyzed.get("ok"):
            print("ANALYZE ERROR:", analyzed.get("errors"))
            return 1
        return _print_summary(
            backend_mode,
            topology,
            analyzed["data"],
            built.get("warnings", []),
            False,
        )
    finally:
        if model_id is not None:
            backend.model_close(model_id)
        backend.shutdown()


def _print_summary(
    backend_mode: str,
    topology: str,
    data: dict[str, Any],
    warnings: list[str],
    via_mcp: bool,
) -> int:
    transport_tag = "mcp-stdio" if via_mcp else "direct-backend"
    print(f"=== Benchmark 17: Air-Battery Cathode Mass Transport ({topology}, {transport_tag}) ===")
    print(f"Backend          : {backend_mode}")
    print(f"Coupling active  : {data['concentration_coupling']}")
    print(f"Preflight warns  : {len(warnings)}")
    for row in data["points"]:
        extra = ""
        if "charge_balance_rel_error" in row:
            extra += f", dI/I={row['charge_balance_rel_error']:.2e}"
        if "c_o2_min_mol_m3" in row:
            extra += f", c_min={row['c_o2_min_mol_m3']:.3f} mol/m^3"
        if "c_o2_abs_error_mol_m3" in row:
            extra += f", dc_ana={row['c_o2_abs_error_mol_m3']:.2e}"
        print(
            f"  E_cell={row['cell_voltage_V']:.2f} V -> "
            f"j={row['current_density_A_m2']:.2f} A/m^2 "
            f"({row['limiting_current_fraction'] * 100:.1f}% j_lim_1d), "
            f"P={row['power_density_W_cm2']:.4f} W/cm^2, "
            f"c_cat={row['c_o2_cathode_mol_m3']:.3f} mol/m^3, "
            f"dN/N={row['o2_mass_balance_rel_error']:.2e}{extra}"
        )
    checks = data["conservation_checks"]
    print(f"Conservation     : passed={checks['passed']} ({checks})")
    if data.get("artifacts"):
        print(f"Artifacts saved  : {list(data['artifacts'].keys())}")
    return 0 if checks["passed"] else 1


def run_benchmark(
    backend_mode: str,
    mode: str,
    voltages: list[float] | None,
    output_dir: Path | None,
    mcp_stdio: bool = False,
) -> int:
    topology, params, default_vs = MODE_CONFIG[mode]
    sweep_vs = voltages if voltages else default_vs
    if mcp_stdio:
        return asyncio.run(_run_via_mcp_stdio(backend_mode, topology, params, sweep_vs, output_dir))
    return _run_direct(backend_mode, topology, params, sweep_vs, output_dir)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Benchmark 17: Air-battery cathode mass transport via native auxiliary sweep"
    )
    parser.add_argument("--backend", choices=["mock", "live"], default="mock")
    parser.add_argument("--live", action="store_true", help="Shortcut for --backend live")
    parser.add_argument(
        "--mode",
        choices=list(MODE_CONFIG.keys()),
        default="air1d",
        help="Air-cathode preset mode",
    )
    parser.add_argument(
        "--voltages",
        default="",
        help="Optional comma-separated cell voltages in Volts",
    )
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument(
        "--mcp-stdio",
        action="store_true",
        help="Execute over a real MCP stdio server subprocess",
    )
    args = parser.parse_args()
    voltages = [float(item.strip()) for item in args.voltages.split(",") if item.strip()] or None
    backend_mode = "live" if args.live else args.backend
    return run_benchmark(
        backend_mode,
        args.mode,
        voltages,
        args.output_dir,
        mcp_stdio=args.mcp_stdio,
    )


if __name__ == "__main__":
    raise SystemExit(main())
