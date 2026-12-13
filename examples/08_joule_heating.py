"""Exercise steady Joule heating via MCP stdio. Mock runs only demonstrate the workflow.

    python examples/08_joule_heating.py --output-dir outputs/joule-mock
    python examples/08_joule_heating.py --live --comsol-version 6.4 --output-dir outputs/joule-live

Both ends of a homogeneous bar are at 300 K. The four side faces retain the
default electrical and thermal insulation. With constant conductivities,
V = V0 x/L and -k T'' = sigma (V0/L)^2. Only live runs check numerical errors.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

import numpy as np
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from comsol_mcp.versions import COMSOL_VERSIONS, parse_comsol_version

VOLTAGES = (0, 1, 2)
LENGTH, WIDTH = 0.1, 0.02  # m
SIGMA, K = 1000, 10  # S/m, W/(m*K)
END_TEMP = 300  # K
V_LIMIT, T_LIMIT = 0.001, 0.05  # V, K


def read_field(path: Path, expr: str, exported_rows: int) -> np.ndarray:
    """Require the coordinate and field columns promised by result_export."""
    with path.open(encoding="utf-8", newline="") as stream:
        if next(csv.reader(stream, strict=True), None) != ["x", "y", "z", expr]:
            raise ValueError(f"Unexpected field header in {path.name}")
        data = np.loadtxt(stream, delimiter=",", comments=None, ndmin=2)
    if data.shape != (exported_rows, 4) or not data.size or not np.isfinite(data).all():
        raise ValueError(f"Invalid field or node count in {path.name}")
    return data


def compare(fields: dict[str, np.ndarray], voltage: int) -> dict[str, Any]:
    """Compare every exported node in its own field's coordinate system."""
    for name, data in fields.items():
        coords = data[:, :3]
        x = coords[:, 0]
        if (
            not np.allclose(coords.min(axis=0), 0, atol=1e-9, rtol=0)
            or not np.allclose(coords.max(axis=0), [LENGTH, WIDTH, WIDTH], atol=1e-9, rtol=0)
            or not ((x > LENGTH / 4) & (x < 3 * LENGTH / 4)).any()
        ):
            raise ValueError(f"Invalid bar extent or missing interior samples in {name}")
    v, t, q = (fields[name] for name in ("V", "T", "ec.Qh"))
    v_ref = voltage * v[:, 0] / LENGTH
    u = t[:, 0] / LENGTH
    t_ref = END_TEMP + SIGMA * voltage**2 / (2 * K) * u * (1 - u)
    v_err = float(np.max(np.abs(v[:, 3] - v_ref)))
    t_err = float(np.max(np.abs(t[:, 3] - t_ref)))

    q_ref = SIGMA * (voltage / LENGTH) ** 2
    q_min, q_max = float(q[:, 3].min()), float(q[:, 3].max())
    q_limit = 0.01 * q_ref if voltage else 1.0  # W/m^3
    # Mean times volume is appropriate only for this uniform source. Check
    # the extrema as well, since opposite local errors could cancel out.
    volume = LENGTH * WIDTH**2
    power = float(q[:, 3].mean()) * volume
    power_ref = SIGMA * WIDTH**2 / LENGTH * voltage**2
    passed = (
        v_err <= V_LIMIT
        and t_err <= T_LIMIT
        and max(abs(q_min - q_ref), abs(q_max - q_ref)) <= q_limit
        and abs(power - power_ref) <= q_limit * volume
    )
    return {
        "status": "PASS" if passed else "FAIL",
        "max_abs_V_error_V": v_err,
        "max_abs_T_error_K": t_err,
        "T_max_K": float(t[:, 3].max()),
        "Qh_min_W_m3": q_min,
        "Qh_max_W_m3": q_max,
        "Qh_ref_W_m3": q_ref,
        "Qh_limit_W_m3": q_limit,
        "uniform_power_W": power,
        "power_ref_W": power_ref,
    }


async def call(session: ClientSession, tool_name: str, **args: Any) -> dict[str, Any]:
    response = await session.call_tool(tool_name, args)
    result = response.structuredContent
    if result is None and response.content and response.content[0].type == "text":
        result = json.loads(response.content[0].text)
    if response.isError or not result or not result.get("ok"):
        raise RuntimeError(f"{tool_name} failed: {result or response.content}")
    return dict(result["data"])


async def solve_case(
    session: ClientSession, folder: Path, voltage: int, live: bool, export_java: bool
) -> dict[str, Any]:
    case = f"joule_{voltage}V"
    model_id = (await call(session, "model_create", name=case, dim=3))["model_id"]

    async def tool(name: str, **args: Any) -> dict[str, Any]:
        return await call(session, name, model_id=model_id, **args)

    async def boundary(tag: str, side: str, kind: str, **properties: str) -> None:
        faces = [b["id"] for b in geometry["boundaries"] if side in b["labels"]]
        if len(faces) != 1:
            raise ValueError(f"Expected one {side} face, found {faces}")
        await tool(
            "boundary_add",
            physics_tag=tag,
            feature_tag=f"{tag}_{side}",
            feature_type=kind,
            dim=2,
            inspection_id=geometry["inspection_id"],
            selection={"mode": "entities", "entities": faces},
            properties=properties,
        )

    try:
        await tool(
            "geom_add_primitive",
            shape="Block",
            tag="blk1",
            properties={"size": [f"{d} [m]" for d in (LENGTH, WIDTH, WIDTH)]},
        )
        await tool("geom_build")
        geometry = await tool("boundary_inspect")
        await tool(
            "material_define",
            tag="mat1",
            label="Uniform conductor",
            properties={
                "electricconductivity": f"{SIGMA} [S/m]",
                "thermalconductivity": f"{K} [W/(m*K)]",
                "density": "1000 [kg/m^3]",
                "heatcapacity": "1000 [J/(kg*K)]",
                "relativepermittivity": "1",
            },
        )
        await tool("physics_add", tag="ec", interface="ElectricCurrents")
        await boundary("ec", "x_min", "Ground")
        await boundary("ec", "x_max", "ElectricPotential", V0=f"{voltage} [V]")
        await tool("physics_add", tag="ht", interface="HeatTransfer")
        for side in ("x_min", "x_max"):
            await boundary("ht", side, "TemperatureBoundary", T0=f"{END_TEMP} [K]")
        await tool(
            "multiphysics_add",
            tag="emh",
            coupling="JouleHeating",
            options={"ec_tag": "ec", "heat_tag": "ht"},
        )
        mesh = (await tool("mesh_build", preset="normal"))["mesh"]
        await tool("model_preflight_check")
        # The default solver tolerance left a 0.0548 K residual even at zero bias.
        await tool(
            "study_solve", study_type="Stationary", step_params={"usestol": "on", "stol": "1e-6"}
        )
        script = (await tool("model_manage", action="export_script"))["script"]
        (folder / f"{case}.py").write_text(script, encoding="utf-8")
        if live and voltage == VOLTAGES[-1]:
            await tool("model_manage", action="save", path=str(folder / f"{case}.mph"))
            if export_java:
                await tool("model_manage", action="export_java", path=str(folder / "Bar2V.java"))

        row = {"voltage_V": voltage, "elements": mesh["num_elements"]}
        fields = {}
        for expr, unit in (("V", "V"), ("T", "K"), ("ec.Qh", "W/m^3")):
            path = folder / f"{case}_{expr}.csv"
            exported = await tool(
                "result_export", expr=expr, unit=unit, format="csv", output_path=str(path)
            )
            data = read_field(path, expr, exported["rows"])
            fields[expr] = data
            row[f"{expr}_nodes"] = len(data)
        row.update(compare(fields, voltage) if live else {"status": "MOCK_ONLY"})
        return row
    finally:
        await tool("model_manage", action="close")


async def run(folder: Path, live: bool, version: str, export_java: bool) -> int:
    backend = "live" if live else "mock"
    server = StdioServerParameters(
        command=sys.executable,
        args=[
            "-X",
            "utf8",
            "-m",
            "comsol_mcp.cli",
            "serve",
            "--backend",
            backend,
            "--transport",
            "stdio",
            "--session",
            "client-server",
            "--comsol-version",
            version,
            "--cores",
            "2",
            "--workspace-dir",
            str(folder),
        ],
    )
    failed = False
    with (
        (folder / "server.log").open("w", encoding="utf-8") as log,
        (folder / "summary.csv").open("w", encoding="utf-8", newline="") as summary,
    ):
        async with (
            stdio_client(server, errlog=log) as (reader, writer),
            ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=180)) as session,
        ):
            await session.initialize()
            doctor = await call(session, "comsol_doctor", check_live=live)
            if doctor["backend"] != backend or (live and not doctor["live_connected"]):
                raise RuntimeError(f"Unexpected server status: {doctor}")
            runtime = doctor.get("runtime_version") or doctor["comsol_version"]
            print(f"Backend {backend}, COMSOL {runtime}", flush=True)
            table = None
            for voltage in VOLTAGES:
                result = await solve_case(session, folder, voltage, live, export_java)
                row = {"backend": backend, "comsol_version": runtime, **result}
                if table is None:
                    table = csv.DictWriter(summary, fieldnames=list(row))
                    table.writeheader()
                table.writerow(row)
                summary.flush()
                print(f"{voltage} V: {row['status']}", flush=True)
                failed |= row["status"] == "FAIL"
    return int(failed)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run the licensed COMSOL solver")
    parser.add_argument(
        "--comsol-version",
        choices=("auto", *COMSOL_VERSIONS),
        default=os.getenv("COMSOL_MCP_COMSOL_VERSION", "auto"),
    )
    parser.add_argument("--output-dir", type=Path, required=True, help="New evidence directory")
    parser.add_argument(
        "--export-java", action="store_true", help="Export the live 2 V model as Java"
    )
    args = parser.parse_args()
    if args.export_java and not args.live:
        parser.error("--export-java requires --live")
    version = parse_comsol_version(args.comsol_version) or "auto"
    folder = args.output_dir.resolve()
    if folder.exists():
        parser.error(f"Output directory already exists: {folder}")
    folder.mkdir(parents=True)
    return asyncio.run(run(folder, args.live, version, args.export_java))


if __name__ == "__main__":
    raise SystemExit(main())
