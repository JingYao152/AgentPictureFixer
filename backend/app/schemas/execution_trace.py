"""Read-only execution trace contracts shared by run and plan endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field

AttemptOutcome = Literal["succeeded", "timeout", "rate_limited", "failed"]


class ProviderAttemptView(BaseModel):
    """One provider call attempt with timing and outcome."""

    model_config = ConfigDict(extra="forbid")

    task: str = Field(description="Visual task the attempt served")
    provider: str = Field(description="Provider name serving the attempt")
    model: str = Field(description="Model identifier used for the task")
    ordinal: int = Field(ge=1, description="One-based attempt index for this provider")
    outcome: AttemptOutcome = Field(description="Attempt result classification")
    duration_ms: int = Field(ge=0, description="Attempt duration in milliseconds")
    used: bool = Field(description="Whether this attempt produced the saved output")


class StepTraceView(BaseModel):
    """Execution summary for one plan step or asynchronous run."""

    model_config = ConfigDict(extra="forbid")

    step_id: str | None = Field(default=None, description="Plan step identifier")
    tool_name: str = Field(description="Registered tool name")
    tool_run_id: str | None = Field(
        default=None, description="Asynchronous run identifier when dispatched"
    )
    status: str = Field(description="Last observed step or run status")
    started_at: datetime | None = Field(
        default=None, description="Step start timestamp"
    )
    finished_at: datetime | None = Field(
        default=None, description="Step terminal timestamp"
    )
    duration_ms: int | None = Field(
        default=None, ge=0, description="Step duration in milliseconds"
    )
    cost: float = Field(default=0.0, ge=0.0, description="Accumulated provider cost")
    source: str | None = Field(
        default=None, description="Last provider source that served the step"
    )
    sources: list[str] = Field(
        default_factory=lambda: list[str](),
        description="Distinct provider sources observed for this step",
    )
    fallback_reason: str | None = Field(
        default=None, description="Reason the step fell back to mock output"
    )
    attempts: list[ProviderAttemptView] = Field(
        default_factory=lambda: list[ProviderAttemptView](),
        description="Bounded provider attempt records",
    )
    attempts_truncated: bool = Field(
        default=False, description="Whether further attempts were omitted"
    )
    error_message: str | None = Field(
        default=None, description="Failure reason when the step failed"
    )


class ExecutionTraceResponse(BaseModel):
    """Trace payload for one plan or one asynchronous run."""

    model_config = ConfigDict(extra="forbid")

    recorded: bool = Field(
        description="Whether any persisted trace exists for this resource"
    )
    session_id: uuid.UUID = Field(description="Parent session UUID")
    plan_id: uuid.UUID | None = Field(default=None, description="Plan UUID when known")
    status: str | None = Field(default=None, description="Plan or run status")
    duration_ms: int | None = Field(
        default=None, ge=0, description="Total wall-clock duration in milliseconds"
    )
    total_cost: float = Field(
        default=0.0, ge=0.0, description="Accumulated provider cost across steps"
    )
    steps: list[StepTraceView] = Field(
        default_factory=lambda: list[StepTraceView](),
        description="Ordered step traces",
    )
