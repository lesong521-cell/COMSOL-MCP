"""Command-line interface for comsol-mcp."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from comsol_mcp import __version__
from comsol_mcp.backends import create_backend
from comsol_mcp.config import ComsolMcpConfig, render_hpc_toml_template
from comsol_mcp.hpc import (
    render_slurm_batch_script,
    render_slurm_mcp_http_script,
    render_slurm_mphserver_script,
)
from comsol_mcp.java_codegen import render_standalone_java
from comsol_mcp.mph_inspector import inspect_mph_file
from comsol_mcp.security import validate_http_security
from comsol_mcp.server import create_server
from comsol_mcp.versions import COMSOL_VERSIONS


def _add_comsol_and_hpc_flags(parser: argparse.ArgumentParser, *, include_backend: bool = True) -> None:
    parser.add_argument(
        "--config",
        default=None,
        help="Path to TOML config profile (or set COMSOL_MCP_CONFIG)",
    )
    if include_backend:
        parser.add_argument(
            "--backend",
            choices=["live", "mock", "batch"],
            default=None,
            help="Backend implementation (default: COMSOL_MCP_BACKEND or live)",
        )
    parser.add_argument(
        "--session",
        choices=["client-server", "stand-alone"],
        default=None,
        help="COMSOL mph session mode (default: client-server)",
    )
    parser.add_argument("--cores", type=int, default=None, help="CPU cores for COMSOL")
    parser.add_argument(
        "--comsol-host",
        default=None,
        help="Host of an existing COMSOL Multiphysics Server to attach to (default: localhost)",
    )
    parser.add_argument(
        "--comsol-port",
        type=int,
        default=None,
        help="Port of a running COMSOL Server for live COMSOL Desktop GUI sharing (e.g., 2036)",
    )
    parser.add_argument(
        "--comsol-portfile",
        default=None,
        help="Path to a COMSOL mphserver -portfile file",
    )
    parser.add_argument("--comsol-user", default=None, help="Optional COMSOL Server username")
    parser.add_argument(
        "--comsol-password",
        default=None,
        help="Optional COMSOL Server password (prefer COMSOL_MCP_COMSOL_PASSWORD env var)",
    )
    parser.add_argument(
        "--workspace-dir",
        default=None,
        help="Restrict local file open/save/import/export operations inside this directory",
    )
    parser.add_argument(
        "--comsol-version",
        choices=("auto", *COMSOL_VERSIONS),
        help="Select a COMSOL installation (default: COMSOL_MCP_COMSOL_VERSION or auto)",
    )
    # Batch & Remote Linux HPC / Slurm options
    parser.add_argument(
        "--batch-transport",
        choices=["local", "ssh"],
        default=None,
        help="Batch execution transport: local or ssh (default: local)",
    )
    parser.add_argument(
        "--java-exec-mode",
        choices=["batch", "client-server"],
        default=None,
        help="Java execution mode in batch backend: batch (comsol batch) or client-server (ModelUtil.connect)",
    )
    parser.add_argument("--local-comsol-bin", default=None, help="Local COMSOL bin directory or executable")
    parser.add_argument("--local-comsol-prefsdir", default=None, help="Local COMSOL prefsdir for client-server Java")
    parser.add_argument("--batch-workdir", default=None, help="Local staging directory for batch jobs")
    parser.add_argument("--ssh-target", default=None, help="Remote Linux SSH target (e.g. user@hpc-login)")
    parser.add_argument("--ssh-port", type=int, default=None, help="SSH port")
    parser.add_argument("--ssh-identity", default=None, help="Path to SSH private key (-i)")
    parser.add_argument(
        "--ssh-option",
        action="append",
        default=None,
        help="Additional ssh -o option (repeatable, e.g. ProxyJump=bastion)",
    )
    parser.add_argument("--remote-workdir", default=None, help="Remote Linux working directory")
    parser.add_argument("--remote-comsol-bin", default=None, help="Remote comsol executable path")
    parser.add_argument("--remote-java-bin", default=None, help="Remote OpenJDK java executable path")
    parser.add_argument(
        "--remote-setup-cmd",
        default=None,
        help="Remote shell setup snippet (e.g. 'module load comsol/6.4')",
    )
    parser.add_argument("--remote-portfile", default=None, help="Remote mphserver -portfile path")
    parser.add_argument("--remote-nodefile", default=None, help="Remote mphserver hostname file path")
    parser.add_argument(
        "--remote-comsol-prefsdir",
        default=None,
        help="Remote COMSOL prefsdir passed as -Dcs.prefsdir in client-server Java mode",
    )
    parser.add_argument(
        "--ssh-multiplex",
        action="store_true",
        default=None,
        help="Enable POSIX OpenSSH ControlMaster connection multiplexing",
    )
    parser.add_argument(
        "--scheduler",
        choices=["none", "slurm"],
        default=None,
        help="Remote job scheduler: none or slurm (default: none)",
    )
    parser.add_argument(
        "--slurm-mode",
        choices=["sbatch", "srun"],
        default=None,
        help="Slurm dispatch mode: sbatch (submit+poll) or srun (default: sbatch)",
    )
    parser.add_argument("--slurm-partition", default=None, help="Slurm --partition")
    parser.add_argument("--slurm-account", default=None, help="Slurm --account")
    parser.add_argument("--slurm-time", default=None, help="Slurm --time (default: 01:00:00)")
    parser.add_argument("--slurm-mem", default=None, help="Slurm --mem (e.g. 16G)")
    parser.add_argument("--slurm-nodes", type=int, default=None, help="Slurm --nodes (default: 1)")
    parser.add_argument("--slurm-ntasks", type=int, default=None, help="Slurm --ntasks (default: 1)")
    parser.add_argument(
        "--slurm-cpus-per-task",
        type=int,
        default=None,
        help="Slurm --cpus-per-task (also passed to COMSOL -np)",
    )
    parser.add_argument(
        "--slurm-poll-interval",
        type=float,
        default=None,
        help="Initial seconds between squeue polls (default: 2.0)",
    )
    parser.add_argument("--slurm-timeout", type=float, default=None, help="Job timeout in seconds")
    parser.add_argument(
        "--slurm-extra-arg",
        action="append",
        default=None,
        help="Additional Slurm flag (repeatable, e.g. --qos=normal)",
    )
    parser.add_argument(
        "--slurm-srun-steps",
        action="store_true",
        default=None,
        help="Prefix compile/batch inside sbatch scripts with srun (disabled by default)",
    )
    parser.add_argument(
        "--keep-remote-jobs",
        action="store_true",
        default=None,
        help="Retain temporary batch job directories on local/remote scratch",
    )


def _apply_common_overrides(cfg: ComsolMcpConfig, args: argparse.Namespace) -> None:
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
    if getattr(args, "comsol_portfile", None):
        cfg.comsol_portfile = Path(args.comsol_portfile).expanduser().resolve()
    if getattr(args, "comsol_user", None):
        cfg.comsol_user = args.comsol_user
    if getattr(args, "comsol_password", None):
        cfg.comsol_password = args.comsol_password
    if getattr(args, "workspace_dir", None):
        cfg.workspace_dir = Path(args.workspace_dir).expanduser().resolve()
    if getattr(args, "batch_transport", None):
        cfg.batch_transport = args.batch_transport
    if getattr(args, "java_exec_mode", None):
        cfg.java_exec_mode = args.java_exec_mode
    if getattr(args, "local_comsol_bin", None):
        cfg.local_comsol_bin = Path(args.local_comsol_bin).expanduser().resolve()
    if getattr(args, "local_comsol_prefsdir", None):
        cfg.local_comsol_prefsdir = Path(args.local_comsol_prefsdir).expanduser().resolve()
    if getattr(args, "batch_workdir", None):
        cfg.batch_workdir = Path(args.batch_workdir).expanduser().resolve()
    if getattr(args, "ssh_target", None):
        cfg.ssh_target = args.ssh_target
    if getattr(args, "ssh_port", None) is not None:
        cfg.ssh_port = args.ssh_port
    if getattr(args, "ssh_identity", None):
        cfg.ssh_identity = Path(args.ssh_identity).expanduser().resolve()
    if getattr(args, "ssh_option", None):
        cfg.ssh_options.extend(args.ssh_option)
    if getattr(args, "remote_workdir", None):
        cfg.remote_workdir = args.remote_workdir
    if getattr(args, "remote_comsol_bin", None):
        cfg.remote_comsol_bin = args.remote_comsol_bin
    if getattr(args, "remote_java_bin", None):
        cfg.remote_java_bin = args.remote_java_bin
    if getattr(args, "remote_setup_cmd", None):
        cfg.remote_setup_cmd = args.remote_setup_cmd
    if getattr(args, "remote_portfile", None):
        cfg.remote_portfile = args.remote_portfile
    if getattr(args, "remote_nodefile", None):
        cfg.remote_nodefile = args.remote_nodefile
    if getattr(args, "remote_comsol_prefsdir", None):
        cfg.remote_comsol_prefsdir = args.remote_comsol_prefsdir
    if getattr(args, "ssh_multiplex", None) is True:
        cfg.ssh_multiplex = True
    if getattr(args, "scheduler", None):
        cfg.scheduler = args.scheduler
    if getattr(args, "slurm_mode", None):
        cfg.slurm_mode = args.slurm_mode
    if getattr(args, "slurm_partition", None):
        cfg.slurm_partition = args.slurm_partition
    if getattr(args, "slurm_account", None):
        cfg.slurm_account = args.slurm_account
    if getattr(args, "slurm_time", None):
        cfg.slurm_time = args.slurm_time
    if getattr(args, "slurm_mem", None):
        cfg.slurm_mem = args.slurm_mem
    if getattr(args, "slurm_nodes", None) is not None:
        cfg.slurm_nodes = args.slurm_nodes
    if getattr(args, "slurm_ntasks", None) is not None:
        cfg.slurm_ntasks = args.slurm_ntasks
    if getattr(args, "slurm_cpus_per_task", None) is not None:
        cfg.slurm_cpus_per_task = args.slurm_cpus_per_task
    if getattr(args, "slurm_poll_interval", None) is not None:
        cfg.slurm_poll_interval = args.slurm_poll_interval
    if getattr(args, "slurm_timeout", None) is not None:
        cfg.slurm_timeout = args.slurm_timeout
    if getattr(args, "slurm_extra_arg", None):
        cfg.slurm_extra_args.extend(args.slurm_extra_arg)
    if getattr(args, "slurm_srun_steps", None) is True:
        cfg.slurm_use_srun_in_batch = True
    if getattr(args, "keep_remote_jobs", None) is True:
        cfg.keep_remote_jobs = True
    if getattr(args, "batch_transport", None) is None and cfg.ssh_target:
        cfg.batch_transport = "ssh"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="comsol-mcp",
        description="COMSOL Multiphysics 6.4-verified MCP Server (Live / Mock / Remote Linux Slurm Batch)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"comsol-mcp {__version__}",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    serve_p = sub.add_parser("serve", help="Run the MCP server")
    _add_comsol_and_hpc_flags(serve_p, include_backend=True)
    serve_p.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default=None,
        help="MCP transport protocol (default: stdio)",
    )
    serve_p.add_argument("--host", default=None, help="HTTP host (default: 127.0.0.1)")
    serve_p.add_argument("--port", type=int, default=None, help="HTTP port (default: 8000)")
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

    doc_p = sub.add_parser("doctor", help="Inspect COMSOL, Python, and remote SSH/Slurm environment")
    _add_comsol_and_hpc_flags(doc_p, include_backend=True)
    doc_p.add_argument(
        "--check-live",
        action="store_true",
        help="Probe COMSOL runtime, licensed modules, or remote SSH/Slurm cluster",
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

    hpc_p = sub.add_parser("hpc", help="Remote Linux HPC / Slurm diagnostic and script utilities")
    hpc_sub = hpc_p.add_subparsers(dest="hpc_action", required=True)

    hpc_doc = hpc_sub.add_parser("doctor", help="Probe remote Linux SSH + Slurm + COMSOL availability")
    _add_comsol_and_hpc_flags(hpc_doc, include_backend=False)

    hpc_sl = hpc_sub.add_parser("slurm-script", help="Print a ready-to-submit Slurm sbatch script")
    _add_comsol_and_hpc_flags(hpc_sl, include_backend=False)
    hpc_sl.add_argument(
        "--mode",
        choices=["batch", "mphserver", "mcp-http"],
        default="batch",
        help="Script mode: batch, headless mphserver, or mcp-http (default: batch)",
    )
    hpc_sl.add_argument("--class-name", default="ComsolJob", help="Java class name for batch mode")
    hpc_sl.add_argument("--java-file", default="ComsolJob.java", help="Java source file for batch mode")
    hpc_sl.add_argument("--mcp-port", type=int, default=8000, help="HTTP port for mcp-http mode")
    hpc_sl.add_argument("--output", default=None, help="Optional output file path")

    hpc_pj = hpc_sub.add_parser(
        "probe-java",
        help="Print standalone OpenJDK ModelUtil.connect() probe source for verifying Slurm mphserver",
    )
    hpc_pj.add_argument("--class-name", default="ComsolConnectProbe", help="Java class name")
    hpc_pj.add_argument("--loaded-from", default=None, help="Optional .mph path to load, edit, and save")
    hpc_pj.add_argument("--output-mph", default=None, help="Optional output .mph path for reload test")
    hpc_pj.add_argument("--output", default=None, help="Optional output .java file path")

    hpc_init = hpc_sub.add_parser(
        "init",
        help="Generate a reusable TOML profile and print client MCP registration commands",
    )
    _add_comsol_and_hpc_flags(hpc_init, include_backend=False)
    hpc_init.add_argument(
        "--output",
        default="comsol-hpc.toml",
        help="Output TOML profile path, or '-' for stdout (default: comsol-hpc.toml)",
    )
    hpc_init.add_argument(
        "--check",
        action="store_true",
        help="Probe remote SSH / Slurm / COMSOL availability after generating the profile",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `comsol-mcp`."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    cfg_path = Path(args.config).expanduser().resolve() if getattr(args, "config", None) else None
    try:
        cfg = ComsolMcpConfig.from_env(
            comsol_version=getattr(args, "comsol_version", "auto"),
            config_path=cfg_path,
        )
    except (ValueError, FileNotFoundError) as exc:
        parser.error(str(exc))
    _apply_common_overrides(cfg, args)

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

    if args.command == "hpc":
        if args.hpc_action == "doctor":
            cfg.backend = "batch"
            backend = create_backend(cfg)
            try:
                report = backend.doctor(check_live=True)
            finally:
                backend.shutdown()
            sys.stdout.write(json.dumps(report, indent=2, ensure_ascii=True) + "\n")
            return 0 if report.get("ok") else 1

        if args.hpc_action == "slurm-script":
            cpus = cfg.slurm_cpus_per_task or cfg.cores or 4
            cbin = cfg.remote_comsol_bin or "comsol"
            if args.mode == "mphserver":
                text = render_slurm_mphserver_script(
                    nodes=cfg.slurm_nodes,
                    ntasks=cfg.slurm_ntasks,
                    cpus_per_task=cpus,
                    time_limit=cfg.slurm_time,
                    partition=cfg.slurm_partition,
                    account=cfg.slurm_account,
                    mem=cfg.slurm_mem,
                    comsol_bin=cbin,
                    portfile=cfg.remote_portfile or "$PWD/comsol_mphserver.port",
                    nodefile=cfg.remote_nodefile or "$PWD/comsol_mphserver.node",
                    prefsdir=cfg.remote_comsol_prefsdir or "$PWD/comsol_srv_prefs",
                )
            elif args.mode == "mcp-http":
                text = render_slurm_mcp_http_script(
                    nodes=cfg.slurm_nodes,
                    ntasks=cfg.slurm_ntasks,
                    cpus_per_task=cpus,
                    time_limit=cfg.slurm_time,
                    partition=cfg.slurm_partition,
                    account=cfg.slurm_account,
                    mem=cfg.slurm_mem,
                    comsol_bin=cbin,
                    mcp_port=args.mcp_port,
                    workspace_dir=cfg.remote_workdir or "$PWD",
                )
            else:
                text = render_slurm_batch_script(
                    class_name=args.class_name,
                    java_file=args.java_file,
                    nodes=cfg.slurm_nodes,
                    ntasks=cfg.slurm_ntasks,
                    cpus_per_task=cpus,
                    time_limit=cfg.slurm_time,
                    partition=cfg.slurm_partition,
                    account=cfg.slurm_account,
                    mem=cfg.slurm_mem,
                    comsol_bin=cbin,
                    workdir=cfg.remote_workdir or "$PWD",
                    use_srun=cfg.slurm_use_srun_in_batch,
                )
            if cfg.remote_setup_cmd:
                text = text.replace("umask 077\n", "umask 077\n" + cfg.remote_setup_cmd + "\n", 1)
            if args.output:
                out_p = Path(args.output).expanduser()
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(text, encoding="utf-8", newline="\n")
            else:
                sys.stdout.write(text)
            return 0

        if args.hpc_action == "probe-java":
            ops = [{"op": "param_set", "params": {"probe_ok": "1"}}] if args.loaded_from else []
            text = render_standalone_java(
                args.class_name,
                model_name="ConnectProbe",
                loaded_from=args.loaded_from,
                ops=ops,
                connect_mode="client-server",
                output_mph=args.output_mph,
                verify_reload=bool(args.output_mph),
            )
            if args.output:
                out_p = Path(args.output).expanduser()
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(text, encoding="utf-8", newline="\n")
            else:
                sys.stdout.write(text)
            return 0

        if args.hpc_action == "init":
            cfg.backend = "batch"
            if cfg.ssh_target:
                cfg.batch_transport = "ssh"
            toml_text = render_hpc_toml_template(cfg)
            if args.output == "-":
                sys.stdout.write(toml_text)
                return 0
            out_p = Path(args.output).expanduser().resolve()
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(toml_text, encoding="utf-8")

            probe_ok = True
            probe_msg = ""
            if args.check:
                backend = create_backend(cfg)
                try:
                    report = backend.doctor(check_live=True)
                finally:
                    backend.shutdown()
                probe_ok = bool(report.get("ok"))
                probe_msg = json.dumps(report, indent=2, ensure_ascii=True)

            out_str = str(out_p)
            snippet_json = json.dumps(
                {
                    "mcpServers": {
                        "comsol-hpc": {
                            "command": "comsol-mcp",
                            "args": ["serve", "--config", out_str],
                        }
                    }
                },
                indent=2,
                ensure_ascii=True,
            )
            lines = [
                f"Wrote HPC profile: {out_str}",
                "",
                "Register with Codex CLI:",
                f"  codex mcp add comsol-hpc -- comsol-mcp serve --config \"{out_str}\"",
                "",
                "Register with Claude Code:",
                f"  claude mcp add comsol-hpc -- comsol-mcp serve --config \"{out_str}\"",
                "",
                "Cursor / Claude Desktop mcpServers JSON:",
                snippet_json,
                "",
                "Tip for 2FA/Duo clusters or Windows OpenSSH without ControlMaster:",
                "  For many interactive steps, run a single Slurm mphserver job + SSH tunnel:",
                "    comsol-mcp hpc slurm-script --mode mphserver --output mphserver.sbatch",
            ]
            if args.check:
                lines.extend(["", f"Live probe ({'PASS' if probe_ok else 'FAIL'}):", probe_msg])
            sys.stdout.write("\n".join(lines) + "\n")
            return 0 if probe_ok else 1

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
