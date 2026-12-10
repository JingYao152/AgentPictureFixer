"""Pydantic schemas for multi-turn agent conversation threads."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, cast
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.plan import PlanResponse

AgentMessageRole = Literal["user", "assistant", "verify"]
AgentExecutionMode = Literal["auto", "react", "plan"]
ResolvedAgentMode = Literal["react", "plan", "clarify"]
AgentStopReason = Literal[
    "completed",
    "max_iterations",
    "repeated_action",
    "async_handoff",
    "validation_failed",
    "locked_layer",
    "revision_conflict",
    "tool_failed",
    "model_unavailable",
    "invalid_model_output",
    "clarification",
    "pending_confirm",
    "running",
    "failed",
    "unsupported",
]
ReactTraceStatus = Literal["succeeded", "failed", "blocked", "handoff"]

MAX_REACT_ITERATIONS = 6
MAX_OBSERVATION_CHARS = 300
_MAX_PARAM_STR_CHARS = 120
_MAX_PARAM_KEYS = 12
_EXCLUDED_PARAM_KEYS = frozenset(
    {"document", "layers", "image_bytes", "thumbnail_b64", "bytes", "raw_bytes"}
)


def bound_observation(text: object) -> str:
    """Normalize and bound an observation summary to at most 300 characters.

    Args:
        text: Raw observation text or object.

    Returns:
        Single-line bounded observation string.
    """
    if text is None:
        return ""
    normalized = " ".join(str(text).split())
    if len(normalized) <= MAX_OBSERVATION_CHARS:
        return normalized
    return normalized[: MAX_OBSERVATION_CHARS - 3].rstrip() + "..."


def _summarize_param_value(value: object) -> object:
    """Convert one parameter value into a compact JSON-safe summary.

    Args:
        value: Raw parameter value.

    Returns:
        Bounded JSON-compatible summary value.
    """
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, bytes | bytearray):
        return f"<{len(value)} bytes>"
    if isinstance(value, str):
        if len(value) <= _MAX_PARAM_STR_CHARS:
            return value
        return value[: _MAX_PARAM_STR_CHARS - 3] + "..."
    if isinstance(value, list):
        items = cast("list[object]", value)
        return [_summarize_param_value(item) for item in items[:5]]
    if isinstance(value, dict):
        mapping = cast("dict[object, object]", value)
        return {
            str(k): _summarize_param_value(v)
            for k, v in list(mapping.items())[:6]
            if str(k) not in _EXCLUDED_PARAM_KEYS
        }
    text = str(value)
    if len(text) <= _MAX_PARAM_STR_CHARS:
        return text
    return text[: _MAX_PARAM_STR_CHARS - 3] + "..."


def summarize_params(params: object) -> dict[str, Any]:
    """Produce a bounded, document-free summary of tool input parameters.

    Args:
        params: Raw tool parameter mapping.

    Returns:
        Bounded dictionary safe for persistence and SSE streaming.
    """
    if not isinstance(params, dict):
        return {}
    mapping = cast("dict[object, object]", params)
    summary: dict[str, Any] = {}
    for key, value in mapping.items():
        key_str = str(key)
        if key_str in _EXCLUDED_PARAM_KEYS:
            continue
        summary[key_str] = _summarize_param_value(value)
        if len(summary) >= _MAX_PARAM_KEYS:
            break
    return summary


class ReactTraceEntry(BaseModel):
    """Bounded trace record for a single ReAct iteration."""

    model_config = ConfigDict(extra="forbid")

    iteration: int = Field(
        ge=1,
        le=MAX_REACT_ITERATIONS,
        description="1-based ReAct iteration index",
    )
    tool: str = Field(
        min_length=1,
        max_length=64,
        description="Selected tool name",
    )
    params_summary: dict[str, Any] = Field(
        default_factory=dict,
        description="Bounded summary of tool parameters",
    )
    status: ReactTraceStatus = Field(description="Iteration execution outcome")
    revision_id: uuid.UUID | None = Field(
        default=None,
        description="Committed revision UUID when the iteration mutated the canvas",
    )
    revision_number: int | None = Field(
        default=None,
        ge=0,
        description="Committed revision number when the iteration mutated the canvas",
    )
    observation: str = Field(
        default="",
        max_length=MAX_OBSERVATION_CHARS,
        description="Bounded observation summary",
    )

    @field_validator("params_summary", mode="before")
    @classmethod
    def _bound_params_summary(cls, value: object) -> dict[str, Any]:
        """Bound parameter summaries before validation.

        Args:
            value: Raw parameter summary dictionary.

        Returns:
            Bounded parameter summary dictionary.
        """
        return summarize_params(value)

    @field_validator("observation", mode="before")
    @classmethod
    def _bound_observation_text(cls, value: object) -> str:
        """Bound observation text to 300 characters before validation.

        Args:
            value: Raw observation text.

        Returns:
            Bounded observation string.
        """
        return bound_observation(value)


class ReactTurnTrace(BaseModel):
    """Bounded ReAct execution metadata persisted on assistant messages."""

    model_config = ConfigDict(extra="forbid")

    agent_mode: AgentExecutionMode = Field(
        default="auto", description="Requested execution mode"
    )
    resolved_mode: ResolvedAgentMode = Field(
        default="react", description="Resolved execution mode"
    )
    iterations: int = Field(
        default=0,
        ge=0,
        le=MAX_REACT_ITERATIONS,
        description="Executed ReAct iterations",
    )
    stop_reason: AgentStopReason | None = Field(
        default=None, description="Reason the ReAct loop stopped"
    )
    react_trace: list[ReactTraceEntry] = Field(
        default_factory=list,
        max_length=MAX_REACT_ITERATIONS,
        description="Bounded ReAct step trace",
    )


class AgentStepEvent(BaseModel):
    """Real-time SSE payload emitted after each ReAct iteration."""

    model_config = ConfigDict(extra="forbid")

    event_type: Literal["agent_step"] = Field(
        default="agent_step", description="SSE event discriminator"
    )
    session_id: uuid.UUID = Field(description="Parent editing session UUID")
    turn_id: uuid.UUID = Field(description="Turn / assistant message UUID")
    message_id: uuid.UUID = Field(description="Assistant message UUID")
    iteration: int = Field(
        ge=1,
        le=MAX_REACT_ITERATIONS,
        description="1-based ReAct iteration index",
    )
    tool: str = Field(min_length=1, max_length=64, description="Selected tool name")
    status: ReactTraceStatus = Field(description="Iteration execution outcome")
    revision_id: uuid.UUID | None = Field(
        default=None, description="Committed revision UUID when mutated"
    )
    revision_number: int | None = Field(
        default=None, ge=0, description="Committed revision number when mutated"
    )
    observation: str = Field(
        default="",
        max_length=MAX_OBSERVATION_CHARS,
        description="Bounded observation summary",
    )


class AgentMessageResponse(BaseModel):
    """Serialized conversational message with optional linked execution plan."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID = Field(description="Unique message UUID")
    session_id: uuid.UUID = Field(description="Parent editing session UUID")
    role: AgentMessageRole = Field(description="Message author role")
    content: str = Field(description="Message text content")
    plan_id: uuid.UUID | None = Field(
        default=None, description="Linked execution plan UUID, if any"
    )
    revision_id: uuid.UUID | None = Field(
        default=None, description="Linked canvas revision UUID, if any"
    )
    meta: dict[str, Any] = Field(
        default_factory=dict, description="Structured message metadata"
    )
    created_at: datetime = Field(description="Message creation timestamp")
    plan: PlanResponse | None = Field(
        default=None, description="Embedded execution plan summary when linked"
    )


class CreateAgentTurnRequest(BaseModel):
    """Payload to submit a new conversational turn to the editing agent."""

    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(
        min_length=1,
        max_length=1000,
        description="User message or editing instruction",
    )
    include_selection: bool = Field(
        default=True,
        description="Whether to include active selection state in planner context",
    )
    mode: AgentExecutionMode = Field(
        default="auto",
        description="Requested agent execution mode (auto, react, or plan)",
    )


class AgentTurnResponse(BaseModel):
    """Atomic turn result with user message, assistant reply, and optional plan."""

    model_config = ConfigDict(extra="forbid")

    user_message: AgentMessageResponse = Field(description="Persisted user message")
    assistant_message: AgentMessageResponse = Field(
        description="Persisted assistant reply"
    )
    plan: PlanResponse | None = Field(
        default=None, description="Generated execution plan when tools were planned"
    )
    resolved_mode: ResolvedAgentMode = Field(
        default="plan",
        description="Execution mode resolved for this turn",
    )
    iterations: int = Field(
        default=0,
        ge=0,
        description="Number of ReAct iterations executed",
    )
    stop_reason: AgentStopReason | None = Field(
        default=None,
        description="Terminal stop reason for the turn",
    )
