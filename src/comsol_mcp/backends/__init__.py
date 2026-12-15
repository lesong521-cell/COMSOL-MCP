"""Backend factory for comsol-mcp."""

from __future__ import annotations

from comsol_mcp.backends.batch import BatchBackend
from comsol_mcp.backends.live import LiveBackend
from comsol_mcp.backends.mock import MockBackend
from comsol_mcp.backends.protocol import ComsolBackend
from comsol_mcp.config import ComsolMcpConfig


def create_backend(config: ComsolMcpConfig) -> ComsolBackend:
    """Instantiate MockBackend, BatchBackend, or LiveBackend according to configuration."""
    if config.backend == "mock":
        return MockBackend(config)
    if config.backend == "batch":
        return BatchBackend(config)
    return LiveBackend(config)


__all__ = ["BatchBackend", "ComsolBackend", "LiveBackend", "MockBackend", "create_backend"]
