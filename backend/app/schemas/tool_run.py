"""Tool-run query and cancellation schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, Field


class ToolRunResponse(BaseModel):
    """Owner-visible state of one asynchronous tool run."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID = Field(description="Tool run UUID")
    session_id: uuid.UUID = Field(description="Session that owns the run")
    plan_id: uuid.UUID | None = Field(
        default=None, description="Parent plan UUID when the run belongs to a plan"
    )
    tool_name: str = Field(description="Registered tool identifier")
    status: str = Field(description="queued, running, or a terminal status")
    progress: int = Field(description="Progress percentage")
    result_data: dict[str, Any] | None = Field(
        default=None, description="Result metadata produced by the run"
    )
    error_message: str | None = Field(
        default=None, description="Human-readable failure message"
    )
    error_code: str | None = Field(
        default=None, description="Stable error code for a failed run"
    )
    error_params: dict[str, Any] | None = Field(
        default=None, description="Structured parameters for the error message"
    )
    created_at: datetime = Field(description="Run creation timestamp")
    started_at: datetime | None = Field(
        default=None, description="Worker claim timestamp"
    )
    finished_at: datetime | None = Field(default=None, description="Terminal timestamp")
