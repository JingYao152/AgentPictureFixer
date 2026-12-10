"""Pydantic schemas and safety bounds for post-execution visual verification."""

from __future__ import annotations

from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field

SYNC_REFINE_WHITELIST: frozenset[str] = frozenset(
    {
        "adjust_color",
        "move_layer",
        "scale_layer",
        "update_text_layer",
        "set_layer_opacity",
    }
)
MAX_VERIFY_ROUNDS = 1
MAX_AUTO_FIX_STEPS = 2
MAX_SUGGESTED_ACTIONS = 3
MAX_QA_RETRIES = 1

QADefectCategory = Literal[
    "subject_distortion",
    "cutout_halo",
    "text_anomaly",
    "crop_out_of_bounds",
]
QADefectSeverity = Literal["low", "medium", "high"]
QAVerdict = Literal["pass", "auto_retry", "minor_fix", "needs_user_action"]
QARetryOutcome = Literal["retried_passed", "retried_failed", "aborted_conflict"]
QAMode = Literal["vlm", "level1", "mock"]


class QADefect(BaseModel):
    """Single visual quality defect identified by the four-category QA evaluator."""

    model_config = ConfigDict(extra="forbid")

    category: QADefectCategory = Field(description="Four-category QA defect class")
    severity: QADefectSeverity = Field(
        default="medium", description="Severity rating of the detected defect"
    )
    detail: str = Field(description="Human-readable description of the defect")
    layer_id: str | None = Field(
        default=None, description="Affected layer identifier when applicable"
    )
    suggested_param_patch: dict[str, Any] = Field(
        default_factory=dict,
        description="Parameter adjustments suggested for bounded automatic retry",
    )


class QARetryProvenance(BaseModel):
    """Audit record of a single bounded automatic QA retry attempt."""

    model_config = ConfigDict(extra="forbid")

    attempt: int = Field(ge=1, description="1-indexed retry attempt ordinal")
    source_revision_id: uuid.UUID = Field(
        description="Revision UUID inspected before the retry"
    )
    retried_revision_id: uuid.UUID | None = Field(
        default=None, description="Revision UUID committed by the retry, if any"
    )
    tool_run_id: uuid.UUID | None = Field(
        default=None,
        description="Associated ToolRun UUID metering the retry vision call",
    )
    trigger_defects: list[QADefectCategory] = Field(
        default_factory=list,
        description="Defect categories that triggered this automatic retry",
    )
    adjusted_params: dict[str, Any] = Field(
        default_factory=dict,
        description="Parameter overrides applied on the retry attempt",
    )
    outcome: QARetryOutcome = Field(
        description="Outcome of the bounded automatic retry attempt"
    )


class QAReport(BaseModel):
    """Structured four-category QA report and bounded retry provenance."""

    model_config = ConfigDict(extra="forbid")

    verdict: QAVerdict = Field(description="Final QA verdict classification")
    defects: list[QADefect] = Field(
        default_factory=list,
        description="Detected defects across the four QA categories",
    )
    retry_count: int = Field(
        default=0, ge=0, description="Number of automatic QA retries executed"
    )
    max_retries: int = Field(
        default=MAX_QA_RETRIES,
        ge=0,
        le=MAX_QA_RETRIES,
        description="Configured upper bound on automatic QA retries",
    )
    provenance: list[QARetryProvenance] = Field(
        default_factory=list,
        description="Ordered retry provenance records",
    )
    mode: QAMode = Field(
        default="vlm",
        description="Evaluator mode used (`vlm`, `level1`, or `mock`)",
    )


class VerifyAutoFixStep(BaseModel):
    """Single bounded synchronous refinement step proposed by verification."""

    model_config = ConfigDict(extra="forbid")

    tool_name: str = Field(description="Whitelisted synchronous tool name")
    input_params: dict[str, Any] = Field(
        default_factory=dict, description="Validated tool input parameters"
    )
    description: str | None = Field(
        default=None, description="Optional human-readable step summary"
    )


class VerifyVerdict(BaseModel):
    """Structured post-execution visual verification verdict."""

    model_config = ConfigDict(extra="forbid")

    verdict: QAVerdict = Field(description="Verification outcome classification")
    summary: str = Field(
        description="Concise user-facing verification summary without tool names"
    )
    issues: list[str] = Field(
        default_factory=list, description="Detected visual or layout issues"
    )
    defects: list[QADefect] = Field(
        default_factory=list,
        description="Structured four-category visual quality defects",
    )
    auto_fix_steps: list[VerifyAutoFixStep] = Field(
        default_factory=list,
        description="Up to 2 whitelisted synchronous refinement steps for minor_fix",
    )
    suggested_actions: list[str] = Field(
        default_factory=list,
        description="Up to 3 user-facing follow-up prompt suggestions",
    )
