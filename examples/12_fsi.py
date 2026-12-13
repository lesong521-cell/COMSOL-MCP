"""Run the COMSOL 6.4 MEMS fluid-structure interaction tutorial over MCP stdio.

Supply your installed fluid_structure_interaction.mph. Only a local copy is opened.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import math
import shutil
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

from _stdio_case import call
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

TIMES = (0.0, 0.215, 4.0)


def check_model(tree: dict[str, Any]) -> dict[str, Any]:
    nodes = [m for m in tree["multiphysics"] if m["coupling"] == "FluidStructureInteractionBC"]
    if tree["dim"] != 2 or len(nodes) != 1:
        raise ValueError("Expected the 2D MEMS tutorial with one FSI interface.")
    mp = nodes[0]
    opts = mp["options"]
    types = {p["tag"]: p["interface"] for p in tree["physics"]}
    if (
        mp.get("active") is not True
        or mp.get("partial")
        or mp.get("selected_entities") != 4
        or opts.get("CouplingType") != "FullyCoupled"
        or types.get(opts.get("Fluid_physics")) != "LaminarFlow"
        or types.get(opts.get("Structure_physics")) != "SolidMechanics"
    ):
        raise ValueError(f"Check the MEMS coupling, selection and physics: {mp}")
    return mp


def validate(rows: list[dict[str, float]]) -> None:
    if len(rows) != len(TIMES) or any(
        not all(math.isfinite(v) for v in row.values())
        or not math.isclose(row["time_s"], t, abs_tol=1e-9)
        for row, t in zip(rows, TIMES, strict=True)
    ):
        raise ValueError("Invalid samples or unexpected time grid")
    start, early, end = rows
    for field in ("speed_m_s", "displacement_um", "mesh_x_um", "solid_x_um"):
        if abs(start[field]) > 1e-6 or not early[field] > end[field] > abs(start[field]):
            raise ValueError(f"Expected a rise and relaxation of {field}")
    for row in (early, end):
        if not math.isclose(row["mesh_x_um"], row["solid_x_um"], rel_tol=0.05):
            raise ValueError("Check fluid mesh motion against the structure's horizontal motion")


async def solve(session: ClientSession, source: Path) -> list[dict[str, float]]:
    opened = await call(session, "model_manage", action="open", path=str(source))
    mid = opened["model_id"]

    async def tool(name: str, **kwargs: Any) -> dict[str, Any]:
        return await call(session, name, model_id=mid, **kwargs)

    try:
        tree = (await tool("model_manage", action="inspect"))["tree"]
        print(check_model(tree), flush=True)
        if not tree["mesh"]["built"]:
            print((await tool("mesh_build", mesh_tag=tree["mesh"]["mesh_tag"]))["mesh"], flush=True)
        await tool("model_preflight_check")
        await tool(
            "study_solve",
            study_tag="std1",
            study_type="Transient",
            step_params={"tlist": " ".join(map(str, TIMES))},
        )
        solved = (await tool("model_manage", action="inspect"))["tree"]
        check_model(solved)
        (dataset,) = [
            d["dataset_tag"] for d in solved["solution_datasets"] if d["study_tag"] == "std1"
        ]
        saved = await tool("model_manage", action="save", path=str(source.with_name("solved.mph")))
        print(f"Solved copy: {saved['saved_path']}", flush=True)
        rows = []
        for i in range(1, len(TIMES) + 1):
            row = {}
            for key, expr, unit in (
                ("time_s", "t", "s"),
                ("speed_m_s", "spf.U", "m/s"),
                ("displacement_um", "solid.disp", "um"),
                ("solid_x_um", "u_solid", "um"),
                ("mesh_x_um", "if(isdefined(spf.U),x-X,0[m])", "um"),
            ):
                data = await tool(
                    "field_evaluate",
                    expr=expr,
                    unit=unit,
                    stats_only=True,
                    dataset_tag=dataset,
                    solution_index=i,
                )
                if data["solution_index"] != i or not data["stats"]["finite_nodes"]:
                    raise ValueError(f"Invalid field {expr} at sample {i}")
                row[key] = float(data["stats"]["max"])
            print(row, flush=True)
            rows.append(row)
        return rows
    finally:
        await tool("model_manage", action="close")


async def run(model: Path, folder: Path) -> None:
    if not model.is_file() or model.suffix.lower() != ".mph":
        raise ValueError("Provide the installed COMSOL MEMS tutorial .mph file.")
    folder.mkdir(parents=True, exist_ok=False)
    source = folder / "channel.mph"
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
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/fsi"))
    args = parser.parse_args()
    asyncio.run(run(args.model.resolve(), args.output_dir.resolve()))
