"""Exercise the live COMSOL server over stdio and compare with analytical references."""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import math
import os
import sys
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from statistics import mean
from time import monotonic
from typing import Any

import numpy as np
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from comsol_mcp.versions import COMSOL_VERSIONS, parse_comsol_version


@dataclass(frozen=True)
class Case:
    name: str
    family: str
    length_m: float
    input_value: float
    mesh: str = "normal"


CASES = (
    Case("heat_50K", "heat", 0.1, 50),
    Case("heat_100K", "heat", 0.1, 100),
    Case("heat_reverse", "heat", 0.2, -50),
    Case("electric_10V", "electric", 0.05, 10),
    Case("electric_25V", "electric", 0.1, 25),
    Case("electric_reverse", "electric", 0.05, -10),
    Case("beam_coarse", "beam", 0.3, 100_000, "coarse"),
    Case("beam_normal", "beam", 0.3, 100_000),
    Case("beam_fine", "beam", 0.3, 100_000, "fine"),
    Case("beam_finer", "beam", 0.3, 100_000, "finer"),
    Case("beam_half_load", "beam", 0.3, 50_000, "fine"),
    Case("coupled_zero", "coupled", 0.1, 0),
    Case("coupled_50K", "coupled", 0.1, 50),
    Case("coupled_100K", "coupled", 0.1, 100),
    Case("coupled_150K", "coupled", 0.1, 150),
    Case("coupled_reverse", "coupled", 0.1, -50),
)
WIDTH = 0.02
COORD_TOL = 1e-9  # m


def read_field(
    path: Path, expr: str, exported_rows: int, evaluation: dict[str, Any]
) -> list[tuple[float, float]]:
    """Keep axial samples only after checking the full 3D export."""
    with path.open(encoding="utf-8", newline="") as stream:
        if next(csv.reader(stream, strict=True), None) != ["x", "y", "z", expr]:
            raise ValueError(f"Unexpected field header in {path.name}")
        data = np.loadtxt(stream, delimiter=",", comments=None, ndmin=2)
    if not (
        data.size
        and data.shape == (exported_rows, 4)
        and exported_rows == evaluation["nodes"] == evaluation["stats"]["finite_nodes"]
    ):
        raise ValueError(f"Empty field or inconsistent node counts in {path.name}")
    yz = data[:, 1:3]
    if not (
        np.allclose(yz.min(axis=0), 0, atol=COORD_TOL, rtol=0)
        and np.allclose(yz.max(axis=0), WIDTH, atol=COORD_TOL, rtol=0)
    ):
        raise ValueError(f"Invalid cross-section coordinates in {path.name}")
    return list(zip(data[:, 0].tolist(), data[:, 3].tolist(), strict=True))


class RecordedClient:
    def __init__(self, session: ClientSession, trace: Path):
        self.session = session
        self.trace = trace

    async def call(self, tool: str, **arguments: Any) -> dict[str, Any]:
        response = await self.session.call_tool(tool, arguments)
        result = response.structuredContent
        if result is None and response.content and response.content[0].type == "text":
            result = json.loads(response.content[0].text)
        with self.trace.open("a", encoding="utf-8") as log:
            log.write(json.dumps({"tool": tool, "arguments": arguments, "result": result}) + "\n")
        if response.isError or not isinstance(result, dict) or not result.get("ok"):
            raise RuntimeError(f"{tool}: {result}")
        data = result.get("data")
        if not isinstance(data, dict):
            raise TypeError(f"{tool} returned no data object")
        return data


async def solve_case(client: RecordedClient, case: Case, folder: Path) -> dict[str, Any]:
    call = client.call
    model_id = (await call("model_create", name=case.name))["model_id"]

    async def tool(name: str, **kwargs: Any) -> dict[str, Any]:
        return await call(name, model_id=model_id, **kwargs)

    async def boundary(physics: str, tag: str, kind: str, side: str, **props: Any) -> None:
        await tool(
            "boundary_add",
            physics_tag=physics,
            feature_tag=tag,
            feature_type=kind,
            dim=2,
            inspection_id=built["inspection_id"],
            selection={"mode": "entities", "entities": [ends[side]]},
            properties=props,
        )

    try:
        await tool(
            "geom_add_primitive",
            shape="Block",
            tag="blk1",
            properties={
                "size": [f"{case.length_m} [m]", f"{WIDTH} [m]", f"{WIDTH} [m]"],
            },
        )
        await tool("geom_build")
        built = await tool("boundary_inspect")
        ends = {}
        for side in ("x_min", "x_max"):
            faces = [face["id"] for face in built["boundaries"] if side in face["labels"]]
            if len(faces) != 1:
                raise ValueError(f"Expected one {side} face, found {faces}")
            ends[side] = faces[0]
        if case.family == "electric":
            await tool(
                "material_define", tag="mat1", label="Air", properties={"relativepermittivity": "1"}
            )
            await tool("physics_add", tag="es", interface="Electrostatics")
            await boundary("es", "low", "Ground", "x_min")
            await boundary("es", "high", "ElectricPotential", "x_max", V0=f"{case.input_value} [V]")
        else:
            preset = "steel" if case.family == "beam" else "aluminum"
            await tool("material_define", tag="mat1", label=preset, preset=preset)
        if case.family in {"heat", "coupled"}:
            await tool("physics_add", tag="ht", interface="HeatTransfer")
            await boundary("ht", "left", "TemperatureBoundary", "x_min", T0="300 [K]")
            await boundary(
                "ht", "right", "TemperatureBoundary", "x_max", T0=f"{300 + case.input_value} [K]"
            )
        if case.family in {"beam", "coupled"}:
            await tool("physics_add", tag="solid", interface="SolidMechanics")
            await boundary("solid", "fixed", "Fixed", "x_min")
        if case.family == "beam":
            await boundary(
                "solid",
                "load",
                "BoundaryLoad",
                "x_max",
                forceReferenceArea=["0", "0", f"{-case.input_value} [Pa]"],
            )
        if case.family == "coupled":
            await tool(
                "multiphysics_add",
                tag="tef1",
                coupling="ThermalExpansion",
                options={"solid_tag": "solid", "Tref": "300 [K]", "temp_expr": "T"},
            )

        mesh = (await tool("mesh_build", preset=case.mesh))["mesh"]
        await tool("model_preflight_check")
        job = await tool("study_solve", async_mode=True)
        deadline = monotonic() + 180
        while True:
            status = await call("job_status", job_id=job["job_id"])
            if status["status"] == "succeeded":
                break
            if status["status"] == "failed":
                raise RuntimeError(f"Live solve failed: {status}")
            if monotonic() >= deadline:
                raise TimeoutError(f"Solve timed out: {case.name}")
            await asyncio.sleep(0.5)

        expr, unit = {
            "heat": ("T", "K"),
            "electric": ("V", "V"),
            "beam": ("w", "um"),
            "coupled": ("u", "um"),
        }[case.family]
        stats = await tool("field_evaluate", expr=expr, unit=unit, stats_only=True)
        csv_path = folder / f"{case.name}.csv"
        exported = await tool(
            "result_export", expr=expr, unit=unit, format="csv", output_path=str(csv_path)
        )
        field = read_field(csv_path, expr, exported["rows"], stats)
        exit_values = [value for x, value in field if abs(x - case.length_m) <= COORD_TOL]
        if not exit_values:
            raise ValueError(f"Missing free-end samples in {csv_path.name}")
        measured = mean(exit_values)
        reference, error, limit = compare(case, field, measured)
        if case.name in {"heat_100K", "electric_10V", "beam_fine", "coupled_100K"}:
            await tool(
                "result_export",
                expr=expr,
                unit=unit,
                output_path=str(folder / f"{case.name}.png"),
                slice_axis="z",
                slice_value=WIDTH / 2,
            )
            await tool("model_manage", action="save", path=str(folder / f"{case.name}.mph"))
        return {
            "case": case.name,
            "family": case.family,
            "length_m": case.length_m,
            "input_value": case.input_value,
            "mesh": case.mesh,
            "elements": mesh["num_elements"],
            "min_mesh_quality": mesh["min_quality"],
            "nodes": len(field),
            "tip_nodes": len(exit_values),
            "field": expr,
            "unit": unit,
            "tip_reference": reference,
            "tip_measured": measured,
            "absolute_error": error,
            "absolute_limit": limit,
            "relative_error_pct": ""
            if reference == 0
            else 100 * abs(measured - reference) / abs(reference),
            "solve_seconds": status["elapsed_sec"],
            "passed": error <= limit,
        }
    finally:
        await tool("model_manage", action="close")


def compare(
    case: Case, field: list[tuple[float, float]], measured: float
) -> tuple[float, float, float]:
    if not math.isfinite(measured) or not all(
        math.isfinite(x) and math.isfinite(value) for x, value in field
    ):
        raise ValueError(f"Non-finite field or coordinate in {case.name}")
    if (
        not field
        or abs(min(x for x, _ in field)) > COORD_TOL
        or abs(max(x for x, _ in field) - case.length_m) > COORD_TOL
        or not any(case.length_m / 4 < x < 3 * case.length_m / 4 for x, _ in field)
    ):
        raise ValueError(f"Invalid axial extent or missing interior samples in {case.name}")
    if case.family in {"heat", "electric"}:
        offset = 300.0 if case.family == "heat" else 0.0
        gradient = case.input_value / case.length_m
        return (
            offset + case.input_value,
            max(abs(value - offset - gradient * x) for x, value in field),
            0.001,
        )
    if case.family == "beam":
        force = case.input_value * WIDTH**2
        inertia = WIDTH**4 / 12
        expected = -1e6 * force * case.length_m**3 / (3 * 200e9 * inertia)
        return expected, abs(measured - expected), 0.03 * abs(expected)
    expected = 1e6 * 23e-6 * case.input_value * case.length_m / 2
    if case.input_value == 0:
        return 0.0, max(abs(value) for _, value in field), 0.01
    return expected, abs(measured - expected), 0.03 * abs(expected)


@asynccontextmanager
async def streams(server: StdioServerParameters, errlog: Any, endpoint: str | None):
    if endpoint is None:
        async with stdio_client(server, errlog=errlog) as (reader, writer):
            yield reader, writer
    else:
        async with streamable_http_client(endpoint) as (reader, writer, _):
            yield reader, writer


async def run(
    folder: Path, cases: tuple[Case, ...], endpoint: str | None, version: str | None = None
) -> int:
    folder.mkdir(parents=True, exist_ok=False)
    server = StdioServerParameters(
        command=sys.executable,
        args=[
            "-X",
            "utf8",
            "-m",
            "comsol_mcp.cli",
            "serve",
            "--backend",
            "live",
            "--comsol-version",
            version or "auto",
            "--session",
            "client-server",
            "--cores",
            "2",
            "--workspace-dir",
            str(folder),
        ],
    )
    rows = []
    failures = {}
    with (folder / "server.log").open("w", encoding="utf-8") as errlog:
        async with (
            streams(server, errlog, endpoint) as (reader, writer),
            ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=180)) as session,
        ):
            initialized = await session.initialize()
            tools = await session.list_tools()
            (folder / "mcp.json").write_text(
                json.dumps(
                    {
                        "initialize": initialized.model_dump(mode="json"),
                        "transport": "streamable-http" if endpoint else "stdio",
                        "tools": [tool.name for tool in tools.tools],
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            client = RecordedClient(session, folder / "calls.jsonl")
            doctor = await client.call("comsol_doctor", check_live=True)
            if not doctor.get("live_connected") or doctor["backend"] != "live":
                raise RuntimeError("This verification requires a live COMSOL connection.")
            if version and doctor["comsol_version"] != version:
                raise RuntimeError(f"Expected COMSOL {version}, got {doctor['comsol_version']}.")
            print(f"COMSOL {doctor['comsol_version']}, {len(tools.tools)} MCP tools", flush=True)
            for case in cases:
                try:
                    row = await solve_case(client, case, folder)
                except Exception as exc:
                    failures[case.name] = str(exc)
                    (folder / "failures.json").write_text(
                        json.dumps(failures, indent=2), encoding="utf-8"
                    )
                    print(f"{case.name}: ERROR, {exc}", flush=True)
                    continue
                rows.append(row)
                with (folder / "summary.csv").open("w", encoding="utf-8", newline="") as out:
                    table = csv.DictWriter(out, fieldnames=list(row))
                    table.writeheader()
                    table.writerows(rows)
                print(
                    f"{case.name}: {'PASS' if row['passed'] else 'FAIL'}, "
                    f"error={row['absolute_error']:.6g} {row['unit']}",
                    flush=True,
                )
    return 0 if not failures and all(row["passed"] for row in rows) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True, help="New evidence directory")
    parser.add_argument("--case", action="append", choices=[case.name for case in CASES])
    parser.add_argument("--endpoint", help="Optional URL of an already running local MCP server")
    parser.add_argument(
        "--comsol-version",
        choices=("auto", *COMSOL_VERSIONS),
        default=os.getenv("COMSOL_MCP_COMSOL_VERSION", "auto"),
    )
    args = parser.parse_args()
    cases = tuple(case for case in CASES if args.case is None or case.name in args.case)
    version = parse_comsol_version(args.comsol_version)
    return asyncio.run(run(args.output_dir.resolve(), cases, args.endpoint, version))


if __name__ == "__main__":
    raise SystemExit(main())
