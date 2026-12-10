"""Data schemas and contracts for multi-step DAG execution plans."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.verify import QAReport

PlanStatus = Literal[
    "pending_confirm", "queued", "running", "completed", "failed", "cancelled"
]
VerifyStatus = Literal[
    "none",
    "pending",
    "passed",
    "retried_passed",
    "refined",
    "needs_user_action",
    "skipped",
]


class DAGStep(BaseModel):
    """A single atomic node step in a Directed Acyclic Graph plan."""

    model_config = ConfigDict(extra="forbid")

    step_id: str = Field(description="Unique step identifier within the plan")
    tool_name: str = Field(description="Registered tool name to execute")
    input_params: dict[str, Any] = Field(
        default_factory=dict, description="Input arguments for the tool"
    )
    depends_on: list[str] = Field(
        default_factory=lambda: list[str](),
        description="List of prerequisite step_id strings",
    )
    description: str | None = Field(
        default=None, description="Human readable summary of this step"
    )
    run_id: str | None = Field(
        default=None, description="ToolRun UUID once an async step is dispatched"
    )
    status: Literal[
        "pending",
        "waiting",
        "queued",
        "running",
        "succeeded",
        "failed",
        "cancelled",
        "skipped",
    ] = Field(default="pending", description="Step execution status")
    simulated: bool | None = Field(
        default=None, description="Whether a succeeded step used the mock provider"
    )
    error_message: str | None = Field(
        default=None, description="Failure reason when this step failed"
    )
    error_code: str | None = Field(
        default=None, description="Stable error code when this step failed"
    )
    error_params: dict[str, Any] | None = Field(
        default=None, description="Structured parameters for the failure code"
    )
    started_at: datetime | None = Field(
        default=None, description="Timestamp when the step began executing"
    )
    finished_at: datetime | None = Field(
        default=None, description="Timestamp when the step reached a terminal status"
    )
    duration_ms: int | None = Field(
        default=None, ge=0, description="Step execution duration in milliseconds"
    )


class CreatePlanRequest(BaseModel):
    """Payload to request DAG plan decomposition from a natural language prompt."""

    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(
        min_length=1,
        max_length=1000,
        description="Natural language editing instruction",
    )


class ConfirmPlanRequest(BaseModel):
    """Payload to authorize and proceed with plan execution."""

    model_config = ConfigDict(extra="forbid")

    confirmed: bool = Field(
        default=True, description="Whether to proceed with execution"
    )


class PlanResponse(BaseModel):
    """Structured response containing execution plan status and steps."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID = Field(description="Unique plan UUID")
    session_id: uuid.UUID = Field(description="Parent session UUID")
    base_revision_id: uuid.UUID | None = Field(
        default=None, description="Starting revision UUID"
    )
    started_revision_id: uuid.UUID | None = Field(
        default=None, description="Revision UUID active when plan execution started"
    )
    completed_revision_id: uuid.UUID | None = Field(
        default=None, description="Revision UUID produced when plan execution completed"
    )
    user_prompt: str = Field(description="Original user prompt")
    status: PlanStatus = Field(description="Current plan status")
    verify_status: VerifyStatus = Field(
        default="none", description="Post-execution visual verification status"
    )
    verify_round: int = Field(
        default=0, ge=0, description="Number of verification refinement rounds run"
    )
    qa_enabled: bool = Field(
        default=True,
        description="Whether VLM QA self-check is enabled for this plan",
    )
    qa_retry_count: int = Field(
        default=0,
        ge=0,
        description="Number of automatic QA retries executed",
    )
    qa_report: QAReport | None = Field(
        default=None,
        description="Structured QA evaluation and retry provenance",
    )
    dag_steps: list[DAGStep] = Field(
        default_factory=lambda: list[DAGStep](), description="Ordered DAG step nodes"
    )
    created_at: datetime = Field(description="Plan creation timestamp")
    error_message: str | None = Field(
        default=None, description="Error reason if plan failed"
    )

    @field_validator("verify_status", mode="before")
    @classmethod
    def _default_verify_status(cls, value: object) -> object:
        """Coerce None from unflushed ORM instances to 'none'.

        Args:
            value: Raw verify_status value.

        Returns:
            Verify status value or 'none' when None.
        """
        return "none" if value is None else value

    @field_validator("verify_round", mode="before")
    @classmethod
    def _default_verify_round(cls, value: object) -> object:
        """Coerce None from unflushed ORM instances to 0.

        Args:
            value: Raw verify_round value.

        Returns:
            Verify round value or 0 when None.
        """
        return 0 if value is None else value

    @field_validator("qa_enabled", mode="before")
    @classmethod
    def _default_qa_enabled(cls, value: object) -> object:
        """Coerce None from unflushed ORM instances to True.

        Args:
            value: Raw qa_enabled value.

        Returns:
            QA enabled flag or True when None.
        """
        return True if value is None else value

    @field_validator("qa_retry_count", mode="before")
    @classmethod
    def _default_qa_retry_count(cls, value: object) -> object:
        """Coerce None from unflushed ORM instances to 0.

        Args:
            value: Raw qa_retry_count value.

        Returns:
            QA retry count or 0 when None.
        """
        return 0 if value is None else value
