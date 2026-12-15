"""Solve a local copy of COMSOL 6.4 industrial tutorial over MCP."""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
from datetime import timedelta
from pathlib import Path

from _stdio_case import call
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

CASES = {
    "pm_motor_2d_introduction": "Stationary",
    "turbine_stator": "Stationary",
    "brake_disc": "Transient",
}


async def run(model: Path, folder: Path) -> None:
    if model.stem not in CASES or not model.is_file() or model.suffix.lower() != ".mph":
        raise ValueError("Provide the installed COMSOL industrial tutorial .mph file.")
    folder.mkdir(parents=True, exist_ok=False)
    source = folder / model.name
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
        ClientSession(reader, writer, read_timeout_seconds=timedelta(minutes=45)) as session,
    ):
        await session.initialize()
        info = await call(session, "comsol_doctor", check_live=True)
        if info["backend"] != "live" or not info["live_connected"]:
            raise RuntimeError("A licensed COMSOL session is required.")
        print(info["runtime_version"], flush=True)
        opened = await call(session, "model_manage", action="open", path=str(source))
        mid = opened["model_id"]
        tree = (await call(session, "model_manage", model_id=mid, action="inspect"))["tree"]
        print(tree["mesh"], flush=True)
        if not tree["mesh"].get("built"):
            await call(session, "geom_build", model_id=mid)
            print(
                await call(session, "mesh_build", model_id=mid, mesh_tag=tree["mesh"]["mesh_tag"]),
                flush=True,
            )
        result = await call(
            session, "study_solve", model_id=mid, study_tag="std1", study_type=CASES[model.stem]
        )
        print(result, flush=True)
        await call(
            session, "model_manage", action="save", model_id=mid, path=str(folder / "solved.mph")
        )
        tree = (await call(session, "model_manage", model_id=mid, action="inspect"))["tree"]
        (folder / "tree.json").write_text(json.dumps(tree, indent=2), encoding="utf8")
        await call(session, "model_manage", action="close", model_id=mid)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(run(args.model.resolve(), args.output_dir.resolve()))
