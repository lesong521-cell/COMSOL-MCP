"""COMSOL release selection and validation without importing a live JVM."""

from __future__ import annotations

import re
from typing import Any

COMSOL_VERSIONS = ("6.1", "6.2", "6.3", "6.4")


def parse_comsol_version(value: str | None) -> str | None:
    """Return the MPh version selector. None uses MPh's normal automatic discovery."""
    version = (value or "").strip().lower()
    if version in ("", "auto"):
        return None
    if version not in COMSOL_VERSIONS:
        raise ValueError(
            f"Invalid COMSOL version {value!r}. Use auto or one of {', '.join(COMSOL_VERSIONS)}."
        )
    return version


def release_line(value: str) -> str:
    """Read major.minor from an MPh installation name or COMSOL Java version."""
    match = re.search(r"\b(\d+\.\d+)", value)
    if not match:
        raise RuntimeError(f"Cannot determine COMSOL version from {value!r}.")
    return match.group(1)


def verify_runtime(client: Any, expected: str) -> str:
    """Check the actual MPh client and Java runtime before exposing the session."""
    # MPh can reuse the first client in this process even when start(version=...)
    # requests a different installation. client.version describes the local API.
    local = str(client.version)
    runtime = str(client.java.getComsolVersion())
    if not release_line(expected) == release_line(local) == release_line(runtime):
        raise RuntimeError(
            f"COMSOL version mismatch. Selected {expected}, MPh client {local}, "
            f"Java runtime {runtime}. Restart in a fresh process with matching versions."
        )
    return runtime
