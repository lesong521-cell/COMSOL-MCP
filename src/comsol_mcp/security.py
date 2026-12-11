"""Security guards: tag validation, safe codegen identifiers, path jail, and HTTP auth."""

from __future__ import annotations

import hmac
import re
from pathlib import Path
from typing import TYPE_CHECKING

from mcp.server.auth.provider import AccessToken

if TYPE_CHECKING:
    from comsol_mcp.config import ComsolMcpConfig

TAG_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_BEARER_TOKEN_RE = re.compile(r"[A-Za-z0-9._~+/\-]+=*")
_NON_IDENT_RE = re.compile(r"[^0-9A-Za-z_]")
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}

CAD_IMPORT_SUFFIXES: set[str] = {
    ".mphbin",
    ".mphtxt",
    ".step",
    ".stp",
    ".iges",
    ".igs",
    ".stl",
    ".dxf",
}


def validate_tag(tag: str, field_name: str = "tag") -> str:
    """Validate that a COMSOL node tag is a safe ASCII identifier."""
    cleaned = tag.strip()
    if not TAG_RE.match(cleaned):
        raise ValueError(
            f"Invalid {field_name} '{tag}': must start with an ASCII letter and contain only "
            "letters, digits, and underscores (max 64 chars)."
        )
    return cleaned


def safe_ident(prefix: str, *parts: str) -> str:
    """Build a guaranteed-valid Python variable name for generated scripts."""
    sanitized = [_NON_IDENT_RE.sub("_", str(p)) or "x" for p in parts]
    raw = "_".join([_NON_IDENT_RE.sub("_", prefix), *sanitized])
    if not raw or raw[0].isdigit():
        return f"v_{raw}"
    return raw


def validate_file_path(
    path: str,
    *,
    workspace_dir: Path | None,
    allowed_suffixes: set[str],
    must_exist: bool = False,
) -> Path:
    """Resolve and validate a file path against allowed extensions and workspace root jail."""
    if not path or not path.strip():
        raise ValueError("File path must not be empty.")

    target = Path(path).expanduser().resolve()
    allowed_lower = {s.lower() for s in allowed_suffixes}
    if target.suffix.lower() not in allowed_lower:
        allowed_str = ", ".join(sorted(allowed_lower))
        raise ValueError(
            f"Disallowed file extension '{target.suffix or '<none>'}' for '{target.name}'. "
            f"Allowed extensions: {allowed_str}."
        )

    if workspace_dir is not None:
        root = workspace_dir.expanduser().resolve()
        if not target.is_relative_to(root):
            raise PermissionError(
                f"Path '{target}' escapes configured workspace directory '{root}'."
            )

    if must_exist and not target.exists():
        raise FileNotFoundError(f"File does not exist: {target}")
    if target.exists() and not target.is_file():
        raise ValueError(f"Expected a regular file: {target}")

    return target


def is_loopback_host(host: str) -> bool:
    """Return True if host refers exclusively to a local loopback interface."""
    return host.strip().lower() in _LOOPBACK_HOSTS


def validate_http_security(config: ComsolMcpConfig) -> list[str]:
    """Validate HTTP transport authentication policy; return warnings or raise ValueError."""
    if config.transport != "streamable-http":
        return []
    if config.auth_token is not None and not _BEARER_TOKEN_RE.fullmatch(config.auth_token):
        raise ValueError("COMSOL MCP HTTP auth token must use the Bearer token character set.")
    if is_loopback_host(config.host):
        return []
    if config.auth_token:
        return []
    if config.unsafe_no_auth:
        return [
            f"WARNING: Running unauthenticated streamable-http on non-loopback host "
            f"'{config.host}' (--unsafe-no-auth)."
        ]
    raise ValueError(
        f"Refusing to bind streamable-http to non-loopback host '{config.host}' without "
        "authentication. Set COMSOL_MCP_AUTH_TOKEN / --auth-token, or pass --unsafe-no-auth "
        "explicitly for trusted isolated LANs."
    )


class StaticBearerTokenVerifier:
    """Constant-time Bearer token verifier for FastMCP streamable-http."""

    def __init__(self, expected_token: str) -> None:
        self._expected = expected_token.encode("utf-8")

    async def verify_token(self, token: str) -> AccessToken | None:
        if token.isascii() and hmac.compare_digest(token.encode("ascii"), self._expected):
            return AccessToken(
                token=token,
                client_id="comsol-mcp-client",
                scopes=[],
            )
        return None
