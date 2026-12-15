"""Solve a local copy of COMSOL 6.4 Thermal Actuator (parameterized) over MCP."""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import math
import shutil
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

from _stdio_case import call
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

VOLTAGES = (0, 2.5, 5)


def check_model(tree: dict[str, Any]) -> None:
    physics = {p["tag"]: p["interface"] for p in tree["physics"]}
    if tree["dim"] != 3 or physics != {
        "solid": "SolidMechanics",
        "ht": "HeatTransfer",
        "ec": "ConductiveMedia",
    }:
        raise ValueError("Expected the 3D parameterized thermal actuator.")
    for kind, bindings in (
        ("ElectromagneticHeating", {"EMHeat_physics": "ec", "Heat_physics": "ht"}),
        ("ThermalExpansion", {"Heat_physics": "ht", "Solid_physics": "solid"}),
    ):
        nodes = [m for m in tree["multiphysics"] if m["coupling"] == kind]
        if len(nodes) != 1:
            raise ValueError(f"Expected one {kind} node.")
        node = nodes[0]
        if (
            node.get("active") is not True
            or node.get("partial")
            or node.get("selected_entities") != 7
            or any(node["options"].get(k) != v for k, v in bindings.items())
        ):
            raise ValueError(f"Check {kind} physics and selection: {node}")


async def solve(session: ClientSession, source: Path) -> list[dict[str, float]]:
    opened = await call(session, "model_manage", action="open", path=str(source))
    mid = opened["model_id"]

    async def tool(name: str, **kwargs: Any) -> dict[str, Any]:
        return await call(session, name, model_id=mid, **kwargs)

    try:
        tree = (await tool("model_manage", action="inspect"))["tree"]
        check_model(tree)
        source.with_suffix(".json").write_text(json.dumps(tree, indent=2), encoding="utf8")

        rows = []
        for voltage in VOLTAGES:
            await tool("param_set", params={"DV": f"{voltage}[V]"})
            await tool("geom_build")
            print((await tool("mesh_build", mesh_tag=tree["mesh"]["mesh_tag"]))["mesh"], flush=True)
            await tool("model_preflight_check")
            await tool("study_solve", study_tag="std1", study_type="Stationary")
            solved = (await tool("model_manage", action="inspect"))["tree"]
            check_model(solved)
            (dataset,) = [
                d["dataset_tag"] for d in solved["solution_datasets"] if d["study_tag"] == "std1"
            ]
            row = {"applied_V": float(voltage)}
            for key, expr, unit in (
                ("potential_V", "V", "V"),
                ("temperature_K", "T", "K"),
                ("displacement_um", "solid.disp", "um"),
                ("stress_MPa", "solid.mises", "MPa"),
                ("joule_W_m3", "ec.Qh", "W/m^3"),
            ):
                data = await tool(
                    "field_evaluate",
                    expr=expr,
                    unit=unit,
                    stats_only=True,
                    dataset_tag=dataset,
                    solution_index=1,
                )
                if (
                    data["solution_index"] != 1
                    or not data["nodes"]
                    or data["stats"]["finite_nodes"] != data["nodes"]
                ):
                    raise ValueError(f"Invalid field {expr} at {voltage} V")
                row[key] = float(data["stats"]["max"])
            print(row, flush=True)
            rows.append(row)
            validate_prefix(rows)
        await tool("model_manage", action="save", path=str(source.with_name("solved.mph")))
        return rows
    finally:
        await tool("model_manage", action="close")


def validate(rows: list[dict[str, float]]) -> None:
    if len(rows) != len(VOLTAGES):
        raise ValueError("Incomplete voltage sweep")
    validate_prefix(rows)


def validate_prefix(rows: list[dict[str, float]]) -> None:
    """Check completed cases without crediting unfinished voltage steps."""
    if not all(math.isfinite(v) for row in rows for v in row.values()):
        raise ValueError("Non-finite result")
    if not rows or tuple(row["applied_V"] for row in rows) != VOLTAGES[: len(rows)]:
        raise ValueError("Incomplete voltage sweep")
    if any(abs(row["potential_V"] - row["applied_V"]) > 1e-3 for row in rows):
        raise ValueError("Potential does not match applied voltage")
    zero = rows[0]
    if (
        abs(zero["temperature_K"] - 293.15) > 0.01
        or abs(zero["displacement_um"]) > 1e-4
        or abs(zero["stress_MPa"]) > 0.01
        or abs(zero["joule_W_m3"]) > 1
    ):
        raise ValueError("Unexpected response without electrical drive")
    for key in ("temperature_K", "displacement_um", "stress_MPa", "joule_W_m3"):
        if any(a[key] >= b[key] for a, b in zip(rows, rows[1:], strict=False)):
            raise ValueError(f"Expected increasing {key}")


async def run(model: Path, folder: Path) -> None:
    if not model.is_file() or model.suffix.lower() != ".mph":
        raise ValueError("Provide the installed COMSOL parameterized actuator .mph file.")
    folder.mkdir(parents=True, exist_ok=False)
    source = folder / "actuator.mph"
    shutil.copyfile(model, source)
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
            "--transport",
            "stdio",
            "--session",
            "client-server",
            "--cores",
            "2",
            "--comsol-version",
            "6.4",
            "--workspace-dir",
            str(folder),
        ],
    )
    async with (
        stdio_client(server) as (reader, writer),
        ClientSession(reader, writer, read_timeout_seconds=timedelta(minutes=15)) as session,
    ):
        await session.initialize()
        info = await call(session, "comsol_doctor", check_live=True)
        if info["backend"] != "live" or not info["live_connected"]:
            raise RuntimeError("A licensed COMSOL session is required.")
        print(info["runtime_version"], flush=True)
        rows = await solve(session, source)
    validate(rows)
    with (folder / "summary.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/actuator"))
    args = parser.parse_args()
    asyncio.run(run(args.model.resolve(), args.output_dir.resolve()))
