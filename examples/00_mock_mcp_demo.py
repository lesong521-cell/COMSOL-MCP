"""Run an offline heat-conduction demo through the installed MCP server."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def run(output_dir: Path) -> None:
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    server = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "comsol_mcp.cli",
            "serve",
            "--backend",
            "mock",
            "--transport",
            "stdio",
            "--workspace-dir",
            str(output_dir),
        ],
    )
    with (output_dir / "server.log").open("w", encoding="utf-8") as log:
        async with (
            stdio_client(server, errlog=log) as (reader, writer),
            ClientSession(reader, writer) as session,
        ):
            await session.initialize()
            tools = await session.list_tools()
            print(f"Connected over MCP stdio | {len(tools.tools)} tools | backend=mock")
            await run_model(session, output_dir)


async def run_model(session: ClientSession, output_dir: Path) -> None:
    async def call(tool: str, **arguments: Any) -> dict[str, Any]:
        result = await session.call_tool(tool, arguments)
        payload = result.structuredContent
        if payload is None and result.content and result.content[0].type == "text":
            payload = json.loads(result.content[0].text)
        if result.isError or not payload or not payload.get("ok"):
            raise RuntimeError(f"{tool} failed: {payload or result.content}")
        return dict(payload["data"])

    model_id = (await call("model_create", name="Heat conduction demo", dim=3))["model_id"]
    await call(
        "geom_add_primitive",
        model_id=model_id,
        shape="Block",
        tag="blk1",
        properties={"size": [0.1, 0.1, 0.1]},
    )
    await call("geom_build", model_id=model_id)
    geometry = await call("boundary_inspect", model_id=model_id)
    await call(
        "material_define", model_id=model_id, tag="mat1", label="Aluminum", preset="aluminum"
    )
    await call("physics_add", model_id=model_id, tag="ht", interface="HeatTransfer")
    for side, temperature in (("x_min", 300), ("x_max", 400)):
        face = next(
            boundary["id"] for boundary in geometry["boundaries"] if side in boundary["labels"]
        )
        await call(
            "boundary_add",
            model_id=model_id,
            physics_tag="ht",
            feature_tag=f"t_{side}",
            feature_type="TemperatureBoundary",
            dim=2,
            properties={"T0": f"{temperature} [K]"},
            inspection_id=geometry["inspection_id"],
            selection={"mode": "entities", "entities": [face]},
        )
        print(f"{side} -> face {face} | {temperature} K")

    mesh = (await call("mesh_build", model_id=model_id, preset="normal"))["mesh"]
    preflight = await call("model_preflight_check", model_id=model_id)
    print(f"Mesh: {mesh['num_elements']} elements | ready_to_solve={preflight['ready_to_solve']}")
    if not preflight["ready_to_solve"]:
        raise RuntimeError(f"Model did not pass preflight: {preflight}")
    await call("study_solve", model_id=model_id, study_tag="std1", study_type="Stationary")
    print("Stationary study completed")

    field = await call(
        "field_evaluate", model_id=model_id, expr="T", unit="K", points=[[0.05, 0.05, 0.05]]
    )
    stats = field["stats"]
    print(
        f"Temperature: {stats['min']:.1f}-{stats['max']:.1f} K | midpoint: {field['probes'][0]['value']:.1f} K"
    )
    for file_name, fmt in (("temperature_slice.png", "png"), ("temperature_nodes.csv", "csv")):
        await call(
            "result_export",
            model_id=model_id,
            expr="T",
            unit="K",
            format=fmt,
            output_path=str(output_dir / file_name),
            slice_axis="z",
            slice_value=0.05,
        )
        print(f"Exported {file_name}")
    script = await call("model_manage", model_id=model_id, action="export_script")
    (output_dir / "reproduce_heat3d.py").write_text(script["script"], encoding="utf-8")
    print("Exported reproduce_heat3d.py")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/mock-demo"))
    arguments = parser.parse_args()
    asyncio.run(run(arguments.output_dir))
