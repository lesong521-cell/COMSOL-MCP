"""Backend factory for comsol-mcp."""

from __future__ import annotations

from comsol_mcp.backends.live import LiveBackend
from comsol_mcp.backends.mock import MockBackend
from comsol_mcp.backends.protocol import ComsolBackend
from comsol_mcp.config import ComsolMcpConfig


def create_backend(config: ComsolMcpConfig) -> ComsolBackend:
    """Instantiate either MockBackend or LiveBackend according to configuration."""
    if config.backend == "mock":
        return MockBackend(config)
    return LiveBackend(config)


__all__ = ["ComsolBackend", "LiveBackend", "MockBackend", "create_backend"]
