"""Pydantic schemas and response helpers for comsol-mcp tools."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from comsol_mcp.security import TAG_RE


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
    """Omit for all entities, or use mode='named' with a tag or mode='entities' with IDs."""

    model_config = ConfigDict(extra="forbid", strict=True)

    mode: Literal["all", "named", "entities"] = "all"
    name: str | None = Field(default=None, pattern=TAG_RE.pattern)
    # COMSOL entity numbers are one-based and passed to Java as signed JInts.
    entities: list[Annotated[int, Field(gt=0, le=2**31 - 1)]] | None = Field(
        default=None, min_length=1
    )

    @model_validator(mode="after")
    def check_selection(self) -> SelectionRef:
        if self.mode == "all" and (self.name is not None or self.entities is not None):
            raise ValueError("Use mode='named' for a selection name or mode='entities' for IDs.")
        if self.mode == "named" and (self.name is None or self.entities is not None):
            raise ValueError("A named selection requires a name and cannot include entities.")
        if self.mode == "entities" and (self.entities is None or self.name is not None):
            raise ValueError("An entity selection requires IDs and cannot include a name.")
        if self.entities and len(set(self.entities)) != len(self.entities):
            raise ValueError("Entity IDs must be unique.")
        return self

    @classmethod
    def from_parts(cls, mode: str, name: str | None, entities: list[int] | None) -> SelectionRef:
        """Apply the same validation to direct Python backend calls as to MCP input."""
        return cls.model_validate({"mode": mode, "name": name, "entities": entities})


class BoundarySelection(SelectionRef):
    """Explicit scope required even when targeting every entity."""

    mode: Literal["all", "named", "entities"] = Field(...)


class LocalSizeSpec(BaseModel):
    """Local mesh refinement specification."""

    tag: str
    hmax: str
    selection_name: str | None = None
    entities: list[int] | None = None


class StudyStepSpec(BaseModel):
    """Single step in a multi-step COMSOL study sequence."""

    tag: str = "step1"
    type: str = "Stationary"
    params: dict[str, Any] = Field(default_factory=dict)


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
