"""Runtime configuration for comsol-mcp."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from comsol_mcp.versions import parse_comsol_version

BackendMode = Literal["live", "mock"]
SessionMode = Literal["client-server", "stand-alone"]
TransportMode = Literal["stdio", "streamable-http"]


def _parse_int(value: str | None) -> int | None:
    if value is None or not value.strip():
        return None
    return int(value.strip())


def _parse_path(value: str | None) -> Path | None:
    if value is None or not value.strip():
        return None
    return Path(value.strip()).expanduser().resolve()


def _parse_bool(value: str | None) -> bool:
    if value is None:
        return False
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(slots=True)
class ComsolMcpConfig:
    """Configuration controlling backend, COMSOL session, security, and MCP transport."""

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
    comsol_version: str | None = None

    def __post_init__(self) -> None:
        self.comsol_version = parse_comsol_version(self.comsol_version)

    @classmethod
    def from_env(cls, *, comsol_version: str | None = None) -> ComsolMcpConfig:
        """Build configuration from COMSOL_MCP_* environment variables."""
        backend_raw = os.getenv("COMSOL_MCP_BACKEND", "live").strip().lower()
        backend: BackendMode = "mock" if backend_raw == "mock" else "live"

        session_raw = os.getenv("COMSOL_MCP_SESSION", "client-server").strip().lower()
        session: SessionMode = "stand-alone" if session_raw == "stand-alone" else "client-server"

        transport_raw = os.getenv("COMSOL_MCP_TRANSPORT", "stdio").strip().lower()
        transport: TransportMode = (
            "streamable-http" if transport_raw in {"streamable-http", "http"} else "stdio"
        )

        cores = _parse_int(os.getenv("COMSOL_MCP_CORES"))
        host = os.getenv("COMSOL_MCP_HOST", "127.0.0.1").strip() or "127.0.0.1"
        port = _parse_int(os.getenv("COMSOL_MCP_PORT")) or 8000
        workspace_dir = _parse_path(os.getenv("COMSOL_MCP_WORKSPACE_DIR"))
        auth_token_raw = os.getenv("COMSOL_MCP_AUTH_TOKEN")
        auth_token = auth_token_raw.strip() if auth_token_raw and auth_token_raw.strip() else None
        unsafe_no_auth = _parse_bool(os.getenv("COMSOL_MCP_UNSAFE_NO_AUTH"))
        comsol_host = os.getenv("COMSOL_MCP_COMSOL_HOST", "localhost").strip() or "localhost"
        comsol_port = _parse_int(os.getenv("COMSOL_MCP_COMSOL_PORT"))
        if comsol_version is None:
            comsol_version = os.getenv("COMSOL_MCP_COMSOL_VERSION")

        return cls(
            backend=backend,
            session=session,
            cores=cores,
            transport=transport,
            host=host,
            port=port,
            workspace_dir=workspace_dir,
            auth_token=auth_token,
            unsafe_no_auth=unsafe_no_auth,
            comsol_host=comsol_host,
            comsol_port=comsol_port,
            comsol_version=comsol_version,
        )
