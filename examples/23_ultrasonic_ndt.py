"""Benchmark 23: COMSOL 6.4 ultrasonic NDT (pulse-echo, PZT-5H, angle-beam, immersion, Lamb SAFE).

Demonstrates the 2-step `ultrasonic_ndt_build` + `ultrasonic_ndt_analyze` workflow and
real-machine COMSOL native PNG export (`format="native_png"`):
  - `pulse_echo_defect`: 2D ElasticWavesTimeExplicit pulse-echo on steel plate with zero-thickness
    horizontal Fracture flaw at 15 mm depth.
  - `pulse_echo_baseline`: Defect-free steel baseline for differential A-scan depth reconstruction.
  - `pulse_echo_pzt5h`: Coupled PZT-5H PiezoelectricEffectTimeExplicit transducer on aluminum.
  - `angle_beam_45deg`: PMMA 28 deg wedge mode conversion into refracted shear wave with vertical crack.
  - `immersion_water_al`: Water (pate) + Aluminum (elte) coupled via AcousticStructureBoundaryTimeExplicit.
  - `immersion_uncoupled_control`: Negative control omitting fluid-solid coupling (solid |v| = 0).
  - `lamb_dispersion_2d`: 2D plate cross-section SAFE ModeAnalysis vs exact Rayleigh-Lamb curves.
  - `official_piezoacoustic`: Opens a temporary copy of `piezoacoustic_transducer.mph`, runs `std1`
    fresh, and exports native 3D acoustic pressure (`pg3`).

Usage:
    python examples/23_ultrasonic_ndt.py --backend mock --mode all
    python examples/23_ultrasonic_ndt.py --live --mode all --output-dir outputs/ut_live
    python examples/23_ultrasonic_ndt.py --backend mock --mode pulse_echo_defect --mcp-stdio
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

import numpy as np
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from comsol_mcp.backends import create_backend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.ultrasonic_ndt import analyze_ultrasonic_ndt, build_ultrasonic_ndt

MODE_CONFIG: dict[str, tuple[str, dict[str, Any]]] = {
    "pulse_echo_defect": (
        "ut_pulse_echo_2d",
        {
            "specimen_material": "carbon_steel",
            "specimen_width_m": 0.06,
            "specimen_height_m": 0.03,
            "center_frequency_Hz": 500e3,
            "num_cycles": 3,
            "excitation_mode": "traction",
            "include_defect": True,
            "defect_depth_m": 0.015,
            "defect_length_m": 0.010,
            "num_time_steps": 70,
            "mesh_preset": "normal",
        },
    ),
    "pulse_echo_baseline": (
        "ut_pulse_echo_2d",
        {
            "specimen_material": "carbon_steel",
            "specimen_width_m": 0.06,
            "specimen_height_m": 0.03,
            "center_frequency_Hz": 500e3,
            "num_cycles": 3,
            "excitation_mode": "traction",
            "include_defect": False,
            "defect_depth_m": 0.015,
            "defect_length_m": 0.010,
            "num_time_steps": 70,
            "mesh_preset": "normal",
        },
    ),
    "pulse_echo_pzt5h": (
        "ut_pulse_echo_2d",
        {
            "specimen_material": "aluminum",
            "specimen_width_m": 0.05,
            "specimen_height_m": 0.025,
            "center_frequency_Hz": 500e3,
            "num_cycles": 3,
            "excitation_mode": "piezo_pzt5h",
            "aperture_width_m": 0.012,
            "piezo_voltage_V": 100.0,
            "piezo_thickness_m": 0.002,
            "include_defect": False,
            "num_time_steps": 60,
            "mesh_preset": "normal",
        },
    ),
    "angle_beam_45deg": (
        "ut_angle_beam_2d",
        {
            "specimen_material": "aluminum",
            "specimen_width_m": 0.07,
            "specimen_height_m": 0.026,
            "center_frequency_Hz": 400e3,
            "num_cycles": 3,
            "wedge_angle_deg": 28.0,
            "wedge_width_m": 0.022,
            "wedge_height_m": 0.014,
            "include_defect": True,
            "crack_height_m": 0.006,
            "crack_x_m": 0.050,
            "num_time_steps": 60,
            "mesh_preset": "normal",
        },
    ),
    "immersion_water_al": (
        "ut_immersion_2d",
        {
            "specimen_material": "aluminum",
            "specimen_width_m": 0.05,
            "specimen_height_m": 0.020,
            "water_depth_m": 0.015,
            "center_frequency_Hz": 400e3,
            "num_cycles": 3,
            "include_fluid_solid_coupling": True,
            "include_defect": False,
            "num_time_steps": 60,
            "mesh_preset": "normal",
        },
    ),
    "immersion_uncoupled_control": (
        "ut_immersion_2d",
        {
            "specimen_material": "aluminum",
            "specimen_width_m": 0.05,
            "specimen_height_m": 0.020,
            "water_depth_m": 0.015,
            "center_frequency_Hz": 400e3,
            "num_cycles": 3,
            "include_fluid_solid_coupling": False,
            "include_defect": False,
            "num_time_steps": 50,
            "mesh_preset": "normal",
        },
    ),
    "lamb_dispersion_2d": (
        "ut_lamb_dispersion_2d",
        {
            "specimen_material": "carbon_steel",
            "plate_thickness_m": 0.004,
            "plate_width_m": 0.006,
            "lamb_frequencies_Hz": [100e3, 200e3, 300e3, 400e3],
            "num_modes": 10,
            "mesh_preset": "normal",
        },
    ),
}


def _decode_mcp_response(response: Any) -> dict[str, Any]:
    result = response.structuredContent
    if result is None and response.content and response.content[0].type == "text":
        result = json.loads(response.content[0].text)
    if response.isError or not isinstance(result, dict):
        raise RuntimeError(f"MCP tool call failed: {response}")
    return result


def _run_official_piezoacoustic(backend: Any, output_dir: Path | None) -> int:
    hits = glob.glob(
        r"D:\COMSOL\COMSOL64\Multiphysics\applications\**\piezoacoustic_transducer.mph",
        recursive=True,
    )
    if not hits:
        print("Official piezoacoustic_transducer.mph not found; skipping.")
        return 0
    work_dir = (output_dir or Path("outputs/ut_official")).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    tmp_mph = work_dir / "piezoacoustic_transducer_copy.mph"
    shutil.copy2(hits[0], tmp_mph)
    try:
        opened = backend.model_open(str(tmp_mph), name="Official_piezoacoustic_transducer")
        if not opened.get("ok"):
            print("OPEN ERROR:", opened.get("errors"))
            return 1
        mid = str(opened["data"]["model_id"])
        try:
            with backend._lock:
                state = backend._models[mid]
                state.pymodel.java.study("std1").run()
                state.solved = True
                pg_tags = sorted(str(t) for t in state.pymodel.java.result().tags())
                dset_tags = sorted(str(t) for t in state.pymodel.java.result().dataset().tags())
            print(f"[live] official_piezoacoustic: plot_groups={pg_tags}, datasets={dset_tags}")
            chosen_pg = "pg3" if "pg3" in pg_tags else (pg_tags[0] if pg_tags else None)
            chosen_ds = "dset1" if "dset1" in dset_tags else (dset_tags[0] if dset_tags else None)
            out_png = work_dir / "ut_official_piezoacoustic_3d_native.png"
            exp = backend.result_export(
                mid,
                "p",
                str(out_png),
                fmt="native_png",
                plot_group=chosen_pg,
                dataset_tag=chosen_ds,
                title="Official COMSOL 6.4 piezoacoustic_transducer.mph Acoustic Pressure (3D)",
            )
            print(f"[live] official_piezoacoustic: export_ok={exp.get('ok')}, err={exp.get('errors')}, png={out_png}")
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
            await session.call_tool("ultrasonic_ndt_build", {"topology": topology, "params": params})
        )
        if not built.get("ok"):
            print("BUILD ERROR:", built.get("errors"))
            return 1
        mid = str(built["data"]["model_id"])
        try:
            analyzed = _decode_mcp_response(
                await session.call_tool(
                    "ultrasonic_ndt_analyze",
                    {
                        "model_id": mid,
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
    parser = argparse.ArgumentParser(description="COMSOL 6.4 ultrasonic NDT benchmark runner.")
    parser.add_argument("--backend", choices=["mock", "live"], default="mock")
    parser.add_argument("--live", action="store_true", help="Shortcut for --backend live.")
    parser.add_argument("--mcp-stdio", action="store_true", help="Run via FastMCP stdio transport.")
    parser.add_argument(
        "--mode",
        choices=[*MODE_CONFIG.keys(), "official_piezoacoustic", "all"],
        default="pulse_echo_defect",
    )
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()
    backend_mode = "live" if args.live else args.backend
    modes = (
        [*MODE_CONFIG.keys(), *(["official_piezoacoustic"] if backend_mode == "live" else [])]
        if args.mode == "all"
        else [args.mode]
    )

    if args.mcp_stdio:
        rc = 0
        for mode in modes:
            if mode.startswith("official_"):
                continue
            topo, params = MODE_CONFIG[mode]
            rc |= asyncio.run(_run_via_mcp_stdio(backend_mode, topo, params, args.output_dir))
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
    saved_ascan: dict[str, list[dict[str, Any]]] = {}
    saved_checks: dict[str, dict[str, Any]] = {}
    try:
        for mode in modes:
            if mode == "official_piezoacoustic":
                if backend_mode != "live":
                    continue
                rc |= _run_official_piezoacoustic(backend, args.output_dir)
                continue
            topo, params = MODE_CONFIG[mode]
            built = build_ultrasonic_ndt(backend, topology=topo, name=f"UT_{mode}", spec=params)
            if not built.get("ok"):
                print(f"[{backend_mode}] {mode} BUILD ERROR:", built.get("errors"))
                rc |= 1
                continue
            mid = str(built["data"]["model_id"])
            try:
                analyzed = analyze_ultrasonic_ndt(
                    backend,
                    model_id=mid,
                    output_dir=str(args.output_dir) if args.output_dir is not None else None,
                    workspace_dir=cfg.workspace_dir,
                )
                if not analyzed.get("ok"):
                    print(f"[{backend_mode}] {mode} ANALYZE ERROR:", analyzed.get("errors"))
                    rc |= 1
                    continue
                data = analyzed["data"]
                saved_ascan[mode] = data["rows"]
                saved_checks[mode] = data["verification_checks"]
                print(
                    f"[{backend_mode}] {mode}: passed={data['verification_checks'].get('passed')} "
                    f"checks={data['verification_checks']} artifacts={list((data.get('artifacts') or {}).keys())}"
                )
                if not data["verification_checks"].get("passed"):
                    rc |= 1
            finally:
                backend.model_close(mid)

        # Differential flaw echo depth reconstruction when both defect & baseline ran
        if "pulse_echo_defect" in saved_ascan and "pulse_echo_baseline" in saved_ascan:
            r_def = saved_ascan["pulse_echo_defect"]
            r_bas = saved_ascan["pulse_echo_baseline"]
            n_cmp = min(len(r_def), len(r_bas))
            t_us = np.array([float(r_def[i]["time_us"]) for i in range(n_cmp)])
            dv = np.abs(
                np.array([float(r_def[i]["top_vel_m_s"]) - float(r_bas[i]["top_vel_m_s"]) for i in range(n_cmp)])
            )
            cp = float(saved_checks["pulse_echo_defect"]["cp_ref_m_s"])
            burst_peak_us = (3.0 / 500e3 * 0.5) * 1e6
            mask = t_us > burst_peak_us + 2.0
            if np.any(mask):
                sub_t = t_us[mask]
                sub_dv = dv[mask]
                idx = int(np.argmax(sub_dv))
                t_echo_us = float(sub_t[idx])
                depth_mm = 0.5 * cp * ((t_echo_us - burst_peak_us) * 1e-6) * 1e3
                print(
                    f"[{backend_mode}] differential_flaw_depth: peak_dv={float(sub_dv[idx]):.4e} m/s "
                    f"at t={t_echo_us:.2f} us -> depth={depth_mm:.2f} mm (true=15.00 mm)"
                )
    finally:
        backend.shutdown()
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
