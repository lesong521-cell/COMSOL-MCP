"""Shared MCP stdio runner for 3D validation examples."""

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


async def call(session: ClientSession, tool: str, **args: Any) -> dict[str, Any]:
    response = await session.call_tool(tool, args)
    result = response.structuredContent
    if result is None and response.content and response.content[0].type == "text":
        result = json.loads(response.content[0].text)
    if response.isError or not result or not result.get("ok"):
        raise RuntimeError(f"{tool} failed: {result or response.content}")
    return dict(result["data"])


class Block:
    def __init__(self, session: ClientSession, model_id: str, folder: Path, live: bool):
        self.session, self.model_id = session, model_id
        self.folder, self.live = folder, live

    async def tool(self, tool: str, **args: Any) -> dict[str, Any]:
        return await call(self.session, tool, model_id=self.model_id, **args)

    async def build(self, length: float, width: float) -> None:
        self.size = [length, width, width]
        await self.tool(
            "geom_add_primitive",
            shape="Block",
            tag="blk1",
            properties={"size": [f"{d} [m]" for d in self.size]},
        )
        await self.tool("geom_build")
        self.inspection = await self.tool("boundary_inspect")
        self.faces = self.inspection["boundaries"]

    async def end(self, physics: str, side: str, kind: str, **props: Any) -> None:
        ids = [b["id"] for b in self.faces if side in b["labels"]]
        if len(ids) != 1:
            raise ValueError(f"Expected one {side} face, found {ids}")
        await self.tool(
            "boundary_add",
            physics_tag=physics,
            feature_tag=f"{physics}_{side}",
            feature_type=kind,
            dim=2,
            properties=props,
            inspection_id=self.inspection["inspection_id"],
            selection={"mode": "entities", "entities": ids},
        )

    async def mesh(self) -> int:
        mesh = (await self.tool("mesh_build", preset="normal"))["mesh"]
        await self.tool("model_preflight_check")
        return mesh["num_elements"]

    async def field(self, name: str, expr: str, unit: str, index: int = 1) -> np.ndarray:
        path = self.folder / f"{name}.csv"
        info = await self.tool(
            "result_export",
            expr=expr,
            unit=unit,
            format="csv",
            output_path=str(path),
            solution_index=index,
        )
        with path.open(encoding="utf-8", newline="") as stream:
            if next(csv.reader(stream), None) != ["x", "y", "z", expr]:
                raise ValueError(f"Unexpected columns in {path.name}")
            data = np.loadtxt(stream, delimiter=",", ndmin=2)
        if (
            info["solution_index"] != index
            or data.shape != (info["rows"], 4)
            or not data.size
            or not np.isfinite(data).all()
        ):
            raise ValueError(f"Invalid field or solution in {path.name}")
        if self.live:
            xyz = data[:, :3]
            if (
                not np.allclose(xyz.min(axis=0), 0, atol=1e-10, rtol=0)
                or not np.allclose(xyz.max(axis=0), self.size, atol=1e-10, rtol=0)
                or not ((xyz[:, 0] > self.size[0] / 4) & (xyz[:, 0] < 3 * self.size[0] / 4)).any()
            ):
                raise ValueError(f"Unexpected extent or missing interior in {path.name}")
        return data


async def run(name: str, solve: Any, folder: Path, live: bool, version: str) -> int:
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
            "--cores",
            "2",
            "--comsol-version",
            version,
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
            version = doctor.get("runtime_version") or doctor["comsol_version"]
            print(f"Backend {backend}, COMSOL {version}", flush=True)
            model_id = (await call(session, "model_create", name=name, dim=3))["model_id"]
            block = Block(session, model_id, folder, live)
            try:
                table = None
                async for result in solve(block):
                    row = {"backend": backend, "comsol_version": version, **result}
                    if table is None:
                        table = csv.DictWriter(summary, fieldnames=list(row))
                        table.writeheader()
                    table.writerow(row)
                    summary.flush()
                    print(result, flush=True)
                    failed |= result["status"] == "FAIL"
                if table is None:
                    raise ValueError("No cases were run")
                script = (await block.tool("model_manage", action="export_script"))["script"]
                (folder / f"{name}.py").write_text(script, encoding="utf-8")
                if live:
                    await block.tool(
                        "model_manage", action="save", path=str(folder / f"{name}.mph")
                    )
            finally:
                await block.tool("model_manage", action="close")
    return int(failed)


def main(name: str, solve: Any, description: str | None) -> int:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--live", action="store_true", help="Use a licensed COMSOL installation")
    parser.add_argument(
        "--comsol-version",
        choices=("auto", *COMSOL_VERSIONS),
        default=os.getenv("COMSOL_MCP_COMSOL_VERSION", "auto"),
    )
    parser.add_argument("--output-dir", type=Path, required=True, help="New evidence directory")
    args = parser.parse_args()
    folder = args.output_dir.resolve()
    if folder.exists():
        parser.error(f"Output directory already exists: {folder}")
    folder.mkdir(parents=True)
    return asyncio.run(
        run(name, solve, folder, args.live, parse_comsol_version(args.comsol_version) or "auto")
    )
