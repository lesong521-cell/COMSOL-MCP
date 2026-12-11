"""Pydantic schemas and response helpers for comsol-mcp tools."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field


class ToolResponse(BaseModel):
    """Standard structured JSON response returned by all MCP tools."""

    ok: bool
    data: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)


def ok_response(
    data: dict[str, Any] | None = None,
    *,
    warnings: list[str] | None = None,
    next_steps: list[str] | None = None,
) -> dict[str, Any]:
    """Construct a successful serialized ToolResponse dictionary."""
    return ToolResponse(
        ok=True,
        data=data or {},
        warnings=warnings or [],
        errors=[],
        next_steps=next_steps or [],
    ).model_dump()


def err_response(
    error: str | list[str],
    *,
    data: dict[str, Any] | None = None,
    warnings: list[str] | None = None,
    next_steps: list[str] | None = None,
) -> dict[str, Any]:
    """Construct an error serialized ToolResponse dictionary."""
    errors = [error] if isinstance(error, str) else list(error)
    return ToolResponse(
        ok=False,
        data=data or {},
        warnings=warnings or [],
        errors=errors,
        next_steps=next_steps or [],
    ).model_dump()


class SelectionRef(BaseModel):
    """Unified selection reference passed to materials, physics, and boundaries."""

    mode: Literal["all", "named", "entities"] = "all"
    name: str | None = None
    entities: list[int] | None = None


class LocalSizeSpec(BaseModel):
    """Local mesh refinement specification."""

    tag: str
    hmax: str
    selection_name: str | None = None
    entities: list[int] | None = None


@dataclass(slots=True)
class ModelSummary:
    """Lightweight summary metadata for an open COMSOL model."""

    model_id: str
    name: str
    dim: int
    component_tag: str
    geom_tag: str
    solved: bool = False


@dataclass(slots=True)
class JobRecord:
    """In-memory state of an asynchronous study solve job."""

    job_id: str
    model_id: str
    study_tag: str
    status: Literal["queued", "running", "succeeded", "failed"] = "queued"
    started_at: float | None = None
    finished_at: float | None = None
    elapsed_sec: float | None = None
    result: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
