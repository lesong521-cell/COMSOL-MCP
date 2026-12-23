"""Benchmark 21: COMSOL 6.4 electromagnetics (parallel wires, induction heating, RF cavity, Helmholtz coil).

Demonstrates the 2-step `electromagnetics_build` + `electromagnetics_analyze` workflow and
real-machine COMSOL native PNG export (`format="native_png"`):
  - `parallel_wires_2d`: 2D Ampere / Maxwell stress force between parallel conductors vs analytic.
  - `induction_heating_2daxi`: 2D axisymmetric InductionCurrents + HeatTransfer + ElectromagneticHeating
    with exact `2*pi*r` first-law energy conservation and 3D `Revolve2D` 270-degree cutaway native renders.
  - `induction_no_amperes_law`: Negative control omitting `AmperesLawSolid` (silent FreeSpace trap -> 0 W).
  - `cavity_resonator_3d`: 3D WR-90 RF cavity TE101 eigenfrequency and lossy copper wall Q factor.
  - `official_helmholtz`: Opens a temporary copy of COMSOL's `helmholtz_coil.mph`, solves `std1`,
    and exports a native COMSOL 3D render.

Usage:
    python examples/21_electromagnetics.py --backend mock
    python examples/21_electromagnetics.py --live --mode all --output-dir outputs/em_live
    python examples/21_electromagnetics.py --backend mock --mode parallel_wires_2d --mcp-stdio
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
from comsol_mcp.electromagnetics import analyze_electromagnetics, build_electromagnetics

MODE_CONFIG: dict[str, tuple[str, dict[str, Any], list[float] | None]] = {
    "parallel_wires_2d": (
        "em_parallel_wires_2d",
        {"wire_radius_m": 0.05, "wire_separation_m": 0.30, "wire_current_A": 50.0, "same_direction": True},
        [25.0, 50.0, 100.0],
    ),
    "induction_heating_2daxi": (
        "em_induction_heating_2daxi",
        {"include_solid_amperes_law": True, "frequency_Hz": 10000.0, "coil_current_A": 800.0},
        None,
    ),
    "induction_no_amperes_law": (
        "em_induction_heating_2daxi",
        {"include_solid_amperes_law": False, "frequency_Hz": 10000.0, "coil_current_A": 800.0},
        None,
    ),
    "cavity_resonator_3d": (
        "em_cavity_resonator_3d",
        {"use_impedance_walls": True, "wall_conductivity_S_m": 5.7e7},
        None,
    ),
}


def _decode_mcp_response(response: Any) -> dict[str, Any]:
    result = response.structuredContent
    if result is None and response.content and response.content[0].type == "text":
        result = json.loads(response.content[0].text)
    if response.isError or not isinstance(result, dict):
        raise RuntimeError(f"MCP tool call failed: {response}")
    return result


def _run_official_helmholtz(backend: Any, output_dir: Path | None) -> int:
    hits = glob.glob(
        r"D:\COMSOL\COMSOL64\Multiphysics\applications\**\*helmholtz_coil*.mph",
        recursive=True,
    )
    if not hits:
        print("Official helmholtz_coil.mph not found; skipping.")
        return 0
    work_dir = (output_dir or Path("outputs/em_helmholtz")).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    tmp_mph = work_dir / "helmholtz_coil_copy.mph"
    shutil.copy2(hits[0], tmp_mph)
    try:
        opened = backend.model_open(str(tmp_mph), name="OfficialHelmholtz")
        if not opened.get("ok"):
            print("OPEN ERROR:", opened.get("errors"))
            return 1
        mid = str(opened["data"]["model_id"])
        try:
            # Solve existing study std1 directly via live pymodel
            with backend._lock:
                state = backend._models[mid]
                state.pymodel.java.study("std1").run()
                state.solved = True
            b_center = backend.field_evaluate(
                mid, "mf.normB", unit="mT", points=[[0.0, 0.0, 0.0]], dataset_tag="dset1"
            )
            out_png = work_dir / "em_helmholtz_coil_3d_native.png"
            exp = backend.result_export(
                mid,
                "mf.normB",
                str(out_png),
                fmt="native_png",
                plot_group="pg1",
                dataset_tag="dset1",
                unit="mT",
                colormap="SpectrumLight",
                title="Helmholtz Coil 3D |B| (mT) — Official COMSOL Tutorial",
            )
            b_val = (
                b_center["data"]["probes"][0]["value"]
                if b_center.get("ok") and b_center["data"].get("probes")
                else None
            )
            print(f"[live] official_helmholtz: B(0,0,0)={b_val} mT, export_ok={exp.get('ok')}, err={exp.get('errors')}, png={out_png}")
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
    sweep_values: list[float] | None,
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
            await session.call_tool("electromagnetics_build", {"topology": topology, "params": params})
        )
        if not built.get("ok"):
            print("BUILD ERROR:", built.get("errors"))
            return 1
        mid = str(built["data"]["model_id"])
        try:
            analyzed = _decode_mcp_response(
                await session.call_tool(
                    "electromagnetics_analyze",
                    {
                        "model_id": mid,
                        "sweep_values": sweep_values,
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
    parser = argparse.ArgumentParser(description="COMSOL 6.4 electromagnetics benchmark runner.")
    parser.add_argument("--backend", choices=["mock", "live"], default="mock")
    parser.add_argument("--live", action="store_true", help="Shortcut for --backend live.")
    parser.add_argument("--mcp-stdio", action="store_true", help="Run via FastMCP stdio transport.")
    parser.add_argument(
        "--mode",
        choices=[*MODE_CONFIG.keys(), "official_helmholtz", "all"],
        default="parallel_wires_2d",
    )
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()
    backend_mode = "live" if args.live else args.backend
    modes = [*MODE_CONFIG.keys(), *(["official_helmholtz"] if backend_mode == "live" else [])] if args.mode == "all" else [args.mode]

    if args.mcp_stdio:
        rc = 0
        for mode in modes:
            if mode == "official_helmholtz":
                continue
            topo, params, sweeps = MODE_CONFIG[mode]
            rc |= asyncio.run(_run_via_mcp_stdio(backend_mode, topo, params, sweeps, args.output_dir))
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
            if mode == "official_helmholtz":
                if backend_mode != "live":
                    print("[mock] skipping official_helmholtz (live only)")
                    continue
                rc |= _run_official_helmholtz(backend, args.output_dir)
                continue
            topo, params, sweeps = MODE_CONFIG[mode]
            built = build_electromagnetics(backend, topology=topo, name=f"EM_{mode}", spec=params)
            if not built.get("ok"):
                print(f"[{mode}] BUILD ERROR:", built.get("errors"))
                rc = 1
                continue
            mid = str(built["data"]["model_id"])
            try:
                analyzed = analyze_electromagnetics(
                    backend,
                    model_id=mid,
                    sweep_values=sweeps,
                    output_dir=str(args.output_dir.resolve()) if args.output_dir else None,
                    workspace_dir=cfg.workspace_dir,
                )
                if not analyzed.get("ok"):
                    print(f"[{mode}] ANALYZE ERROR:", analyzed.get("errors"))
                    rc = 1
                    continue
                data = analyzed["data"]
                print(f"[{backend_mode}] {mode}: checks={json.dumps(data['verification_checks'])}")
                print(f"  rows={json.dumps(data['rows'])}")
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
