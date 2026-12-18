"""Benchmark 19: PV module mechanical load simulation (IEC 61215 wind/snow + modal analysis).

Demonstrates the 2-step `pv_module_build` + `pv_module_analyze` workflow powered by
COMSOL `SolidMechanics`, structured `FreeQuad` + `Sweep` hexahedral meshing, native
Stationary `auxiliary_sweep` with `geometricNonlinearity=True` continuation, static
reaction-force equilibrium (`solid.RFz`), per-layer peak principal stress (`solid.sp1`
in glass and silicon cells; `solid.mises` in Al 6063 frame), and `Eigenfrequency` modal checks.

Usage:
    python examples/19_pv_module_load.py --backend mock
    python examples/19_pv_module_load.py --backend mock --mode framed_clamp --mcp-stdio
    python examples/19_pv_module_load.py --live --mode navier_glass --output-dir outputs/pv_navier
    python examples/19_pv_module_load.py --live --mode laminate_5400 --output-dir outputs/pv_lam5400
    python examples/19_pv_module_load.py --live --mode framed_clamp --output-dir outputs/pv_framed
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
from comsol_mcp.pv_module import analyze_pv_module, build_pv_module

# (topology, spec_params, default_pressures_Pa, include_eigenfrequency)
MODE_CONFIG: dict[str, tuple[str, dict[str, Any], list[float], bool]] = {
    "navier_glass": (
        "pv_glass_plate_3d",
        {
            "length_m": 1.0,
            "width_m": 1.0,
            "support_mode": "simply_supported",
            "geometric_nonlinearity": False,
            "pressure_Pa": 50.0,
            "in_plane_hmax_m": 0.05,
            "sweep_layers": 2,
        },
        [50.0],
        True,
    ),
    "laminate_linear": (
        "pv_laminate_3d",
        {
            "length_m": 2.0,
            "width_m": 1.0,
            "module_type": "glass_backsheet",
            "encapsulant": "eva",
            "support_mode": "fixed_edges",
            "geometric_nonlinearity": False,
            "pressure_Pa": 5400.0,
            "in_plane_hmax_m": 0.08,
        },
        [5400.0],
        False,
    ),
    "laminate_5400": (
        "pv_laminate_3d",
        {
            "length_m": 2.0,
            "width_m": 1.0,
            "module_type": "glass_backsheet",
            "encapsulant": "eva",
            "support_mode": "fixed_edges",
            "geometric_nonlinearity": True,
            "pressure_Pa": 5400.0,
            "in_plane_hmax_m": 0.08,
        },
        [600.0, 1200.0, 2400.0, 3600.0, 5400.0],
        True,
    ),
    "dual_glass": (
        "pv_laminate_3d",
        {
            "length_m": 2.0,
            "width_m": 1.0,
            "module_type": "dual_glass",
            "encapsulant": "poe",
            "support_mode": "fixed_edges",
            "geometric_nonlinearity": True,
            "pressure_Pa": 5400.0,
            "in_plane_hmax_m": 0.08,
        },
        [600.0, 1200.0, 2400.0, 3600.0, 5400.0],
        True,
    ),
    "framed_clamp": (
        "pv_framed_3d",
        {
            "length_m": 2.0,
            "width_m": 1.0,
            "module_type": "glass_backsheet",
            "encapsulant": "eva",
            "support_mode": "four_clamp",
            "include_gravity": True,
            "geometric_nonlinearity": True,
            "pressure_Pa": 5400.0,
            "in_plane_hmax_m": 0.08,
        },
        [-2400.0, -1200.0, 0.0, 1200.0, 2400.0, 3600.0, 5400.0],
        True,
    ),
    "cold_snow": (
        "pv_framed_3d",
        {
            "length_m": 2.0,
            "width_m": 1.0,
            "module_type": "glass_backsheet",
            "encapsulant": "eva",
            "support_mode": "four_clamp",
            "operating_temperature_C": -40.0,
            "reference_temperature_C": 25.0,
            "include_gravity": True,
            "include_thermal": True,
            "geometric_nonlinearity": True,
            "pressure_Pa": 5400.0,
            "in_plane_hmax_m": 0.08,
        },
        [1200.0, 2400.0, 5400.0],
        False,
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
    pressures: list[float],
    include_eigenfrequency: bool,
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
            await session.call_tool(
                "pv_module_build",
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
                    "pv_module_analyze",
                    {
                        "model_id": model_id,
                        "pressures_Pa": pressures,
                        "include_eigenfrequency": include_eigenfrequency,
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
    pressures: list[float],
    include_eigenfrequency: bool,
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
        built = build_pv_module(backend, topology=topology, spec=params)
        if not built.get("ok"):
            print("BUILD ERROR:", built.get("errors"))
            return 1
        model_id = str(built["data"]["model_id"])
        analyzed = analyze_pv_module(
            backend,
            model_id=model_id,
            pressures_Pa=pressures,
            include_eigenfrequency=include_eigenfrequency,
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
    print(f"=== Benchmark 19: PV Module Mechanical Load ({topology}, {transport_tag}) ===")
    print(f"Backend          : {backend_mode}")
    print(f"Geom nonlinear   : {data['summary']['geometric_nonlinearity']}")
    print(f"Preflight warns  : {len(warnings)}")
    for row in data["rows"]:
        extra = ""
        if row.get("silicon_sp1_MPa", 0.0) > 0.0:
            extra += f", Si_sp1={row['silicon_sp1_MPa']:.2f} MPa (SF={row['silicon_safety_factor']:.2f})"
        if row.get("frame_mises_MPa", 0.0) > 0.0:
            extra += f", Frame_vM={row['frame_mises_MPa']:.2f} MPa (SF={row['frame_safety_factor']:.2f})"
        if row.get("navier_rel_error") is not None:
            extra += f", Navier_err={row['navier_rel_error'] * 100:.3f}%"
        print(
            f"  P={row['pressure_Pa']:+7.1f} Pa -> "
            f"|w|={row['max_deflection_mm']:6.2f} mm (L/{row['span_deflection_ratio']:.0f}), "
            f"Glass_sp1={row['glass_sp1_MPa']:6.2f} MPa (SF={row['glass_safety_factor']:.2f}), "
            f"dF/F={row['force_balance_rel_error']:.2e}{extra}"
        )
    if data.get("modal_frequencies_Hz"):
        f_txt = ", ".join(f"{f:.2f} Hz" for f in data["modal_frequencies_Hz"])
        print(f"Eigenfrequencies : [{f_txt}]")
    checks = data["verification_checks"]
    print(f"Verification     : passed={checks['passed']} ({checks})")
    if data.get("artifacts"):
        print(f"Artifacts saved  : {list(data['artifacts'].keys())}")
    return 0 if checks["passed"] else 1


def run_benchmark(
    backend_mode: str,
    mode: str,
    pressures: list[float] | None,
    include_eigenfrequency: bool | None,
    output_dir: Path | None,
    mcp_stdio: bool = False,
) -> int:
    topology, params, default_ps, default_eig = MODE_CONFIG[mode]
    sweep_ps = pressures if pressures else default_ps
    run_eig = default_eig if include_eigenfrequency is None else include_eigenfrequency
    if mcp_stdio:
        return asyncio.run(
            _run_via_mcp_stdio(backend_mode, topology, params, sweep_ps, run_eig, output_dir)
        )
    return _run_direct(backend_mode, topology, params, sweep_ps, run_eig, output_dir)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Benchmark 19: PV module mechanical load simulation via swept 3D FEA"
    )
    parser.add_argument("--backend", choices=["mock", "live"], default="mock")
    parser.add_argument("--live", action="store_true", help="Shortcut for --backend live")
    parser.add_argument(
        "--mode",
        choices=list(MODE_CONFIG.keys()),
        default="framed_clamp",
        help="PV module benchmark preset mode",
    )
    parser.add_argument(
        "--pressures",
        default="",
        help="Optional comma-separated surface pressures in Pa (e.g. -2400,0,2400,5400)",
    )
    parser.add_argument(
        "--no-eigenfrequency",
        action="store_true",
        help="Skip optional Eigenfrequency modal analysis",
    )
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument(
        "--mcp-stdio",
        action="store_true",
        help="Execute over a real MCP stdio server subprocess",
    )
    args = parser.parse_args()
    backend_mode = "live" if args.live else args.backend
    pressures = (
        [float(item.strip()) for item in args.pressures.split(",") if item.strip()]
        if args.pressures.strip()
        else None
    )
    include_eig = False if args.no_eigenfrequency else None
    return run_benchmark(
        backend_mode,
        args.mode,
        pressures,
        include_eig,
        args.output_dir,
        mcp_stdio=args.mcp_stdio,
    )


if __name__ == "__main__":
    raise SystemExit(main())
