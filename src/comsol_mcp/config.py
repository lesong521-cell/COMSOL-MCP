"""Runtime configuration for comsol-mcp."""

from __future__ import annotations

import ast
import importlib
import os
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Literal

from comsol_mcp.versions import parse_comsol_version

BackendMode = Literal["live", "mock", "batch"]
SessionMode = Literal["client-server", "stand-alone"]
TransportMode = Literal["stdio", "streamable-http"]
BatchTransportMode = Literal["local", "ssh"]
JavaExecMode = Literal["batch", "client-server"]
SchedulerMode = Literal["none", "slurm"]
SlurmMode = Literal["sbatch", "srun"]


def _parse_int(value: str | None) -> int | None:
    if value is None or not value.strip():
        return None
    return int(value.strip())


def _parse_float(value: str | None) -> float | None:
    if value is None or not value.strip():
        return None
    return float(value.strip())


def _parse_path(value: str | None) -> Path | None:
    if value is None or not value.strip():
        return None
    return Path(value.strip()).expanduser().resolve()


def _parse_str(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _parse_bool(value: str | None) -> bool:
    if value is None:
        return False
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_list(value: str | None) -> list[str]:
    if value is None or not value.strip():
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def _strip_toml_comment(line: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "'" and not in_double:
            in_single = not in_single
        elif ch == "#" and not in_single and not in_double:
            return line[:idx]
    return line


def _fallback_parse_toml(text: str) -> dict[str, Any]:
    """Minimal Python 3.10 fallback parser for flat or [comsol_mcp] TOML profiles."""
    root: dict[str, Any] = {}
    target: dict[str, Any] = root
    for raw_line in text.splitlines():
        line = _strip_toml_comment(raw_line).strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            sec = line[1:-1].strip()
            if not sec:
                raise ValueError("Empty TOML section header.")
            sub = root.setdefault(sec, {})
            if not isinstance(sub, dict):
                raise ValueError(f"Invalid TOML section '{sec}'.")
            target = sub
            continue
        if "=" not in line:
            raise ValueError(f"Invalid TOML line: {raw_line!r}")
        key_raw, val_raw = line.split("=", 1)
        key = key_raw.strip().strip('"').strip("'")
        val_s = val_raw.strip()
        if val_s == "true":
            val: Any = True
        elif val_s == "false":
            val = False
        elif (val_s.startswith('"') and val_s.endswith('"')) or (
            val_s.startswith("'") and val_s.endswith("'")
        ):
            val = ast.literal_eval(val_s)
        elif val_s.startswith("[") and val_s.endswith("]"):
            val = ast.literal_eval(val_s)
        else:
            try:
                val = int(val_s)
            except ValueError:
                try:
                    val = float(val_s)
                except ValueError as exc:
                    raise ValueError(f"Unsupported TOML value for '{key}': {val_s!r}") from exc
        target[key] = val
    return root


def load_config_file(path: Path) -> dict[str, Any]:
    """Load a COMSOL MCP TOML profile (top-level keys or [comsol_mcp] section)."""
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Config file does not exist: {resolved}")
    raw_bytes = resolved.read_bytes()
    try:
        tomllib_mod = importlib.import_module("tomllib")
        parsed = tomllib_mod.loads(raw_bytes.decode("utf-8"))
    except ModuleNotFoundError:
        parsed = _fallback_parse_toml(raw_bytes.decode("utf-8"))

    if not isinstance(parsed, dict):
        raise ValueError(f"Invalid config structure in '{resolved}'.")

    if "comsol_mcp" in parsed:
        section = parsed["comsol_mcp"]
        if not isinstance(section, dict):
            raise ValueError("[comsol_mcp] in config file must be a TOML table.")
        raw_map = dict(section)
    else:
        raw_map = dict(parsed)

    valid_keys = {f.name for f in fields(ComsolMcpConfig)}
    unknown = sorted(k for k in raw_map if k not in valid_keys)
    if unknown:
        valid_str = ", ".join(sorted(valid_keys))
        raise ValueError(
            f"Unknown configuration key(s) in '{resolved}': {', '.join(unknown)}. "
            f"Valid keys: {valid_str}"
        )
    return raw_map


def _toml_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def render_hpc_toml_template(config: ComsolMcpConfig) -> str:
    """Render an ASCII-safe, commented TOML profile for remote Linux HPC / Slurm mode."""
    lines = [
        "# comsol-mcp remote Linux HPC / Slurm profile",
        "# Usage: comsol-mcp serve --config <path/to/this-file.toml>",
        "[comsol_mcp]",
        f"backend = {_toml_quote(config.backend)}",
        f"batch_transport = {_toml_quote(config.batch_transport)}",
        f"java_exec_mode = {_toml_quote(config.java_exec_mode)}",
        f"scheduler = {_toml_quote(config.scheduler)}",
        f"slurm_mode = {_toml_quote(config.slurm_mode)}",
    ]
    if config.ssh_target:
        lines.append(f"ssh_target = {_toml_quote(config.ssh_target)}")
    if config.ssh_port is not None:
        lines.append(f"ssh_port = {config.ssh_port}")
    if config.ssh_identity:
        lines.append(f"ssh_identity = {_toml_quote(str(config.ssh_identity))}")
    if config.ssh_options:
        opts_str = ", ".join(_toml_quote(o) for o in config.ssh_options)
        lines.append(f"ssh_options = [{opts_str}]")
    lines.append(f"ssh_multiplex = {'true' if config.ssh_multiplex else 'false'}  # Linux/macOS/WSL2 only")
    if config.remote_workdir:
        lines.append(f"remote_workdir = {_toml_quote(config.remote_workdir)}")
    if config.remote_comsol_bin:
        lines.append(f"remote_comsol_bin = {_toml_quote(config.remote_comsol_bin)}")
    if config.remote_java_bin:
        lines.append(f"remote_java_bin = {_toml_quote(config.remote_java_bin)}")
    if config.remote_setup_cmd:
        lines.append(f"remote_setup_cmd = {_toml_quote(config.remote_setup_cmd)}")
    if config.remote_portfile:
        lines.append(f"remote_portfile = {_toml_quote(config.remote_portfile)}")
    if config.remote_nodefile:
        lines.append(f"remote_nodefile = {_toml_quote(config.remote_nodefile)}")
    if config.remote_comsol_prefsdir:
        lines.append(f"remote_comsol_prefsdir = {_toml_quote(config.remote_comsol_prefsdir)}")
    if config.workspace_dir:
        lines.append(f"workspace_dir = {_toml_quote(str(config.workspace_dir))}")
    if config.slurm_partition:
        lines.append(f"slurm_partition = {_toml_quote(config.slurm_partition)}")
    if config.slurm_account:
        lines.append(f"slurm_account = {_toml_quote(config.slurm_account)}")
    lines.append(f"slurm_time = {_toml_quote(config.slurm_time)}")
    if config.slurm_mem:
        lines.append(f"slurm_mem = {_toml_quote(config.slurm_mem)}")
    lines.append(f"slurm_nodes = {config.slurm_nodes}")
    lines.append(f"slurm_ntasks = {config.slurm_ntasks}")
    lines.append(f"slurm_cpus_per_task = {config.slurm_cpus_per_task or config.cores or 4}")
    lines.append(f"slurm_poll_interval = {config.slurm_poll_interval}")
    lines.append(f"slurm_timeout = {config.slurm_timeout}")
    lines.append(f"slurm_use_srun_in_batch = {'true' if config.slurm_use_srun_in_batch else 'false'}")
    lines.append(f"keep_remote_jobs = {'true' if config.keep_remote_jobs else 'false'}")
    if config.slurm_extra_args:
        extra_str = ", ".join(_toml_quote(a) for a in config.slurm_extra_args)
        lines.append(f"slurm_extra_args = [{extra_str}]")
    return "\n".join(lines) + "\n"


@dataclass(slots=True)
class ComsolMcpConfig:
    """Configuration controlling backend, COMSOL session, batch/HPC, security, and MCP transport."""

    backend: BackendMode = "live"
    session: SessionMode = "client-server"
    cores: int | None = None
    transport: TransportMode = "stdio"
    host: str = "127.0.0.1"
    port: int = 8000
    workspace_dir: Path | None = None
    auth_token: str | None = None
    unsafe_no_auth: bool = False
    comsol_host: str = "localhost"
    comsol_port: int | None = None
    comsol_portfile: Path | None = None
    comsol_user: str | None = None
    comsol_password: str | None = None
    comsol_version: str | None = None
    # Batch / Remote Linux HPC / Slurm settings
    batch_transport: BatchTransportMode = "local"
    java_exec_mode: JavaExecMode = "batch"
    local_comsol_bin: Path | None = None
    local_comsol_prefsdir: Path | None = None
    batch_workdir: Path | None = None
    ssh_target: str | None = None
    ssh_port: int | None = None
    ssh_identity: Path | None = None
    ssh_options: list[str] = field(default_factory=list)
    ssh_multiplex: bool = False
    remote_workdir: str | None = None
    remote_comsol_bin: str | None = None
    remote_java_bin: str | None = None
    remote_setup_cmd: str | None = None
    remote_portfile: str | None = None
    remote_nodefile: str | None = None
    remote_comsol_prefsdir: str | None = None
    scheduler: SchedulerMode = "none"
    slurm_mode: SlurmMode = "sbatch"
    slurm_partition: str | None = None
    slurm_account: str | None = None
    slurm_time: str = "01:00:00"
    slurm_mem: str | None = None
    slurm_nodes: int = 1
    slurm_ntasks: int = 1
    slurm_cpus_per_task: int | None = None
    slurm_poll_interval: float = 2.0
    slurm_timeout: float = 3600.0
    slurm_extra_args: list[str] = field(default_factory=list)
    slurm_use_srun_in_batch: bool = False
    keep_remote_jobs: bool = False

    def __post_init__(self) -> None:
        self.comsol_version = parse_comsol_version(self.comsol_version)

    @classmethod
    def from_env(
        cls,
        *,
        comsol_version: str | None = None,
        config_path: Path | None = None,
    ) -> ComsolMcpConfig:
        """Build configuration from optional TOML profile and COMSOL_MCP_* environment variables."""
        effective_cfg_path = config_path or _parse_path(os.getenv("COMSOL_MCP_CONFIG"))
        file_vals = load_config_file(effective_cfg_path) if effective_cfg_path is not None else {}

        def _raw_str(key: str, env_name: str, default: str | None = None) -> str | None:
            env_val = os.getenv(env_name)
            if env_val is not None:
                return _parse_str(env_val)
            if key in file_vals and file_vals[key] is not None:
                return _parse_str(str(file_vals[key]))
            return default

        def _raw_path(key: str, env_name: str) -> Path | None:
            env_val = os.getenv(env_name)
            if env_val is not None:
                return _parse_path(env_val)
            if key in file_vals and file_vals[key] is not None:
                return _parse_path(str(file_vals[key]))
            return None

        def _raw_int(key: str, env_name: str, default: int | None = None) -> int | None:
            env_val = os.getenv(env_name)
            if env_val is not None and env_val.strip():
                return int(env_val.strip())
            if key in file_vals and file_vals[key] is not None:
                return int(file_vals[key])
            return default

        def _raw_float(key: str, env_name: str, default: float) -> float:
            env_val = os.getenv(env_name)
            if env_val is not None and env_val.strip():
                return float(env_val.strip())
            if key in file_vals and file_vals[key] is not None:
                return float(file_vals[key])
            return default

        def _raw_bool(key: str, env_name: str, default: bool = False) -> bool:
            env_val = os.getenv(env_name)
            if env_val is not None:
                return _parse_bool(env_val)
            if key in file_vals and file_vals[key] is not None:
                val = file_vals[key]
                return bool(val) if isinstance(val, bool) else _parse_bool(str(val))
            return default

        def _raw_list(key: str, env_name: str) -> list[str]:
            env_val = os.getenv(env_name)
            if env_val is not None:
                return _parse_list(env_val)
            if key in file_vals and file_vals[key] is not None:
                val = file_vals[key]
                if isinstance(val, list):
                    return [str(item).strip() for item in val if str(item).strip()]
                return _parse_list(str(val))
            return []

        backend_raw = (_raw_str("backend", "COMSOL_MCP_BACKEND", "live") or "live").lower()
        backend: BackendMode = (
            "mock" if backend_raw == "mock" else ("batch" if backend_raw == "batch" else "live")
        )

        session_raw = (_raw_str("session", "COMSOL_MCP_SESSION", "client-server") or "client-server").lower()
        session: SessionMode = "stand-alone" if session_raw == "stand-alone" else "client-server"

        transport_raw = (_raw_str("transport", "COMSOL_MCP_TRANSPORT", "stdio") or "stdio").lower()
        transport: TransportMode = (
            "streamable-http" if transport_raw in {"streamable-http", "http"} else "stdio"
        )

        batch_transport_raw = (
            _raw_str("batch_transport", "COMSOL_MCP_BATCH_TRANSPORT", "local") or "local"
        ).lower()
        batch_transport: BatchTransportMode = "ssh" if batch_transport_raw == "ssh" else "local"

        java_exec_raw = (_raw_str("java_exec_mode", "COMSOL_MCP_JAVA_EXEC_MODE", "batch") or "batch").lower()
        java_exec_mode: JavaExecMode = "client-server" if java_exec_raw == "client-server" else "batch"

        scheduler_raw = (_raw_str("scheduler", "COMSOL_MCP_SCHEDULER", "none") or "none").lower()
        scheduler: SchedulerMode = "slurm" if scheduler_raw == "slurm" else "none"

        slurm_mode_raw = (_raw_str("slurm_mode", "COMSOL_MCP_SLURM_MODE", "sbatch") or "sbatch").lower()
        slurm_mode: SlurmMode = "srun" if slurm_mode_raw == "srun" else "sbatch"

        if comsol_version is None:
            comsol_version = _raw_str("comsol_version", "COMSOL_MCP_COMSOL_VERSION")

        return cls(
            backend=backend,
            session=session,
            cores=_raw_int("cores", "COMSOL_MCP_CORES"),
            transport=transport,
            host=_raw_str("host", "COMSOL_MCP_HOST", "127.0.0.1") or "127.0.0.1",
            port=_raw_int("port", "COMSOL_MCP_PORT", 8000) or 8000,
            workspace_dir=_raw_path("workspace_dir", "COMSOL_MCP_WORKSPACE_DIR"),
            auth_token=_raw_str("auth_token", "COMSOL_MCP_AUTH_TOKEN"),
            unsafe_no_auth=_raw_bool("unsafe_no_auth", "COMSOL_MCP_UNSAFE_NO_AUTH"),
            comsol_host=_raw_str("comsol_host", "COMSOL_MCP_COMSOL_HOST", "localhost") or "localhost",
            comsol_port=_raw_int("comsol_port", "COMSOL_MCP_COMSOL_PORT"),
            comsol_portfile=_raw_path("comsol_portfile", "COMSOL_MCP_COMSOL_PORTFILE"),
            comsol_user=_raw_str("comsol_user", "COMSOL_MCP_COMSOL_USER"),
            comsol_password=_raw_str("comsol_password", "COMSOL_MCP_COMSOL_PASSWORD"),
            comsol_version=comsol_version,
            batch_transport=batch_transport,
            java_exec_mode=java_exec_mode,
            local_comsol_bin=_raw_path("local_comsol_bin", "COMSOL_MCP_LOCAL_COMSOL_BIN"),
            local_comsol_prefsdir=_raw_path("local_comsol_prefsdir", "COMSOL_MCP_LOCAL_COMSOL_PREFSDIR"),
            batch_workdir=_raw_path("batch_workdir", "COMSOL_MCP_BATCH_WORKDIR"),
            ssh_target=_raw_str("ssh_target", "COMSOL_MCP_SSH_TARGET"),
            ssh_port=_raw_int("ssh_port", "COMSOL_MCP_SSH_PORT"),
            ssh_identity=_raw_path("ssh_identity", "COMSOL_MCP_SSH_IDENTITY"),
            ssh_options=_raw_list("ssh_options", "COMSOL_MCP_SSH_OPTIONS"),
            ssh_multiplex=_raw_bool("ssh_multiplex", "COMSOL_MCP_SSH_MULTIPLEX"),
            remote_workdir=_raw_str("remote_workdir", "COMSOL_MCP_REMOTE_WORKDIR"),
            remote_comsol_bin=_raw_str("remote_comsol_bin", "COMSOL_MCP_REMOTE_COMSOL_BIN"),
            remote_java_bin=_raw_str("remote_java_bin", "COMSOL_MCP_REMOTE_JAVA_BIN"),
            remote_setup_cmd=_raw_str("remote_setup_cmd", "COMSOL_MCP_REMOTE_SETUP_CMD"),
            remote_portfile=_raw_str("remote_portfile", "COMSOL_MCP_REMOTE_PORTFILE"),
            remote_nodefile=_raw_str("remote_nodefile", "COMSOL_MCP_REMOTE_NODEFILE"),
            remote_comsol_prefsdir=_raw_str(
                "remote_comsol_prefsdir", "COMSOL_MCP_REMOTE_COMSOL_PREFSDIR"
            ),
            scheduler=scheduler,
            slurm_mode=slurm_mode,
            slurm_partition=_raw_str("slurm_partition", "COMSOL_MCP_SLURM_PARTITION"),
            slurm_account=_raw_str("slurm_account", "COMSOL_MCP_SLURM_ACCOUNT"),
            slurm_time=_raw_str("slurm_time", "COMSOL_MCP_SLURM_TIME", "01:00:00") or "01:00:00",
            slurm_mem=_raw_str("slurm_mem", "COMSOL_MCP_SLURM_MEM"),
            slurm_nodes=_raw_int("slurm_nodes", "COMSOL_MCP_SLURM_NODES", 1) or 1,
            slurm_ntasks=_raw_int("slurm_ntasks", "COMSOL_MCP_SLURM_NTASKS", 1) or 1,
            slurm_cpus_per_task=_raw_int("slurm_cpus_per_task", "COMSOL_MCP_SLURM_CPUS_PER_TASK"),
            slurm_poll_interval=_raw_float("slurm_poll_interval", "COMSOL_MCP_SLURM_POLL_INTERVAL", 2.0),
            slurm_timeout=_raw_float("slurm_timeout", "COMSOL_MCP_SLURM_TIMEOUT", 3600.0),
            slurm_extra_args=_raw_list("slurm_extra_args", "COMSOL_MCP_SLURM_EXTRA_ARGS"),
            slurm_use_srun_in_batch=_raw_bool(
                "slurm_use_srun_in_batch", "COMSOL_MCP_SLURM_SRUN_STEPS", False
            ),
            keep_remote_jobs=_raw_bool("keep_remote_jobs", "COMSOL_MCP_KEEP_REMOTE_JOBS", False),
        )
