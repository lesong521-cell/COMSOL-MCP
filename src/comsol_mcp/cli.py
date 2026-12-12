"""Command-line interface for comsol-mcp."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from comsol_mcp import __version__
from comsol_mcp.backends import create_backend
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.mph_inspector import inspect_mph_file
from comsol_mcp.security import validate_http_security
from comsol_mcp.server import create_server
from comsol_mcp.versions import COMSOL_VERSIONS


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="comsol-mcp",
        description="COMSOL Multiphysics 6.4-verified MCP Server",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"comsol-mcp {__version__}",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    serve_p = sub.add_parser("serve", help="Run the MCP server")
    serve_p.add_argument(
        "--backend",
        choices=["live", "mock"],
        default=None,
        help="Backend implementation (default: COMSOL_MCP_BACKEND or live)",
    )
    serve_p.add_argument(
        "--session",
        choices=["client-server", "stand-alone"],
        default=None,
        help="COMSOL mph session mode (default: client-server)",
    )
    serve_p.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default=None,
        help="MCP transport protocol (default: stdio)",
    )
    serve_p.add_argument("--host", default=None, help="HTTP host (default: 127.0.0.1)")
    serve_p.add_argument("--port", type=int, default=None, help="HTTP port (default: 8000)")
    serve_p.add_argument("--cores", type=int, default=None, help="CPU cores for COMSOL")
    serve_p.add_argument(
        "--comsol-host",
        default=None,
        help="Host of an existing COMSOL Multiphysics Server to attach to (default: localhost)",
    )
    serve_p.add_argument(
        "--comsol-port",
        type=int,
        default=None,
        help="Port of a running COMSOL Server for live COMSOL Desktop GUI sharing (e.g., 2036)",
    )
    serve_p.add_argument(
        "--workspace-dir",
        default=None,
        help="Restrict all file open/save/import/export operations inside this directory",
    )
    serve_p.add_argument(
        "--auth-token",
        default=None,
        help="Bearer token required for streamable-http requests (or set COMSOL_MCP_AUTH_TOKEN)",
    )
    serve_p.add_argument(
        "--unsafe-no-auth",
        action="store_true",
        help="Explicitly allow unauthenticated streamable-http on non-loopback hosts",
    )

    doc_p = sub.add_parser("doctor", help="Inspect COMSOL and Python environment")
    doc_p.add_argument(
        "--backend",
        choices=["live", "mock"],
        default=None,
        help="Backend implementation (default: live)",
    )
    doc_p.add_argument(
        "--session",
        choices=["client-server", "stand-alone"],
        default=None,
        help="COMSOL mph session mode (default: client-server)",
    )
    doc_p.add_argument(
        "--check-live",
        action="store_true",
        help="Start COMSOL client to verify licensed modules",
    )
    doc_p.add_argument("--cores", type=int, default=None, help="CPU cores for COMSOL")
    doc_p.add_argument(
        "--comsol-host",
        default=None,
        help="Host of an existing COMSOL Multiphysics Server to attach to (default: localhost)",
    )
    doc_p.add_argument(
        "--comsol-port",
        type=int,
        default=None,
        help="Port of a running COMSOL Server for live COMSOL Desktop GUI sharing (e.g., 2036)",
    )
    doc_p.add_argument(
        "--workspace-dir",
        default=None,
        help="Workspace directory to report in diagnostics",
    )

    for command in (serve_p, doc_p):
        command.add_argument(
            "--comsol-version",
            choices=("auto", *COMSOL_VERSIONS),
            help="Select a COMSOL installation (default: COMSOL_MCP_COMSOL_VERSION or auto)",
        )

    insp_p = sub.add_parser(
        "inspect",
        help="Inspect a saved .mph archive offline without launching COMSOL",
    )
    insp_p.add_argument("path", help="Path to a .mph model file")
    insp_p.add_argument(
        "--workspace-dir",
        default=None,
        help="Optional workspace sandbox directory",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `comsol-mcp`."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        cfg = ComsolMcpConfig.from_env(comsol_version=getattr(args, "comsol_version", "auto"))
    except ValueError as exc:
        parser.error(str(exc))
    if getattr(args, "backend", None):
        cfg.backend = args.backend
    if getattr(args, "session", None):
        cfg.session = args.session
    if getattr(args, "cores", None) is not None:
        cfg.cores = args.cores
    if getattr(args, "comsol_host", None):
        cfg.comsol_host = args.comsol_host
    if getattr(args, "comsol_port", None) is not None:
        cfg.comsol_port = args.comsol_port
    if getattr(args, "workspace_dir", None):
        cfg.workspace_dir = Path(args.workspace_dir).expanduser().resolve()

    if args.command == "inspect":
        report = inspect_mph_file(args.path, workspace_dir=cfg.workspace_dir)
        sys.stdout.write(json.dumps(report, indent=2, ensure_ascii=True) + "\n")
        return 0 if report.get("ok") else 1

    if args.command == "doctor":
        backend = create_backend(cfg)
        try:
            report = backend.doctor(check_live=bool(args.check_live))
        finally:
            backend.shutdown()
        sys.stdout.write(json.dumps(report, indent=2, ensure_ascii=True) + "\n")
        return 0 if report.get("ok") else 1

    if args.command == "serve":
        if args.transport:
            cfg.transport = args.transport
        if args.host:
            cfg.host = args.host
        if args.port is not None:
            cfg.port = args.port
        if args.auth_token:
            cfg.auth_token = args.auth_token
        if args.unsafe_no_auth:
            cfg.unsafe_no_auth = True

        try:
            warnings = validate_http_security(cfg)
        except ValueError as exc:
            sys.stderr.write(f"ERROR: {exc}\n")
            return 2

        for warn in warnings:
            sys.stderr.write(f"{warn}\n")

        mcp = create_server(cfg)
        mcp.run(transport=cfg.transport)
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
