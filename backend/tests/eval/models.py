"""Typed contracts for offline agent behavior evaluation."""

from __future__ import annotations

from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.agent import AgentExecutionMode, ResolvedAgentMode

EvalCategory = Literal[
    "single_action",
    "multi_step",
    "ambiguous_target",
    "unsupported",
    "needs_confirmation",
    "failure_retry",
    "conversational_reply",
    "react_iterative",
    "clarification",
    "guardrail",
    "async_handoff",
]

EvalMode = Literal["plan", "reply", "unsupported", "react", "clarify"]

REQUIRED_CATEGORIES: frozenset[EvalCategory] = frozenset(
    {
        "single_action",
        "multi_step",
        "ambiguous_target",
        "unsupported",
        "needs_confirmation",
        "failure_retry",
    }
)

ParamOperator = Literal["eq", "gt", "gte", "lt", "lte", "in", "present"]


class ParamConstraint(BaseModel):
    """One assertion over a validated step's input parameters."""

    model_config = ConfigDict(extra="forbid")

    step: str = Field(description="Step identifier such as `step_1`")
    field: str = Field(description="Input parameter name")
    op: ParamOperator = Field(description="Comparison operator")
    value: Any = Field(default=None, description="Expected value for comparisons")


class PlanExpectation(BaseModel):
    """One valid tool-plan expectation branch."""

    model_config = ConfigDict(extra="forbid")

    tools: list[str] = Field(
        default_factory=lambda: list[str](),
        description="Expected tool names in plan order",
    )
    ordered: bool = Field(
        default=True, description="Whether tool order must match exactly"
    )
    require_confirmation: bool = Field(
        default=False, description="Whether the plan must pause for confirmation"
    )
    terminal_status: str = Field(
        default="completed", description="Expected plan status after execution"
    )
    fail_step: str | None = Field(
        default=None, description="Step that should fail during simulation"
    )
    param_constraints: list[ParamConstraint] = Field(
        default_factory=lambda: list[ParamConstraint](),
        description="Parameter assertions evaluated after validation",
    )


class ExpectedBehavior(PlanExpectation):
    """Behavior a planner output must exhibit for one case."""

    model_config = ConfigDict(extra="forbid")

    mode: EvalMode = Field(
        default="plan",
        description="Expected planner routing mode",
    )
    resolved_mode: ResolvedAgentMode | None = Field(
        default=None,
        description="Expected mode router outcome when mode routing is asserted",
    )
    max_iterations: int | None = Field(
        default=None,
        ge=1,
        le=6,
        description="Maximum allowed ReAct iterations",
    )
    stop_reason: str | None = Field(
        default=None,
        description="Expected terminal stop reason for ReAct or clarify cases",
    )
    error: str | None = Field(
        default=None,
        description="Expected error marker when the instruction is unsupported",
    )
    alternatives: list[PlanExpectation] = Field(
        default_factory=lambda: list[PlanExpectation](),
        description="Alternative valid tool-plan expectations",
    )

    @model_validator(mode="after")
    def validate_alternatives(self) -> Self:
        """Ensure alternative plan branches appear only on plan expectations.

        Returns:
            Validated expectation.

        Raises:
            ValueError: If non-plan or unsupported expectations declare alternatives.
        """
        if self.alternatives and (self.mode != "plan" or self.error is not None):
            raise ValueError("alternatives are only supported for plan expectations")
        return self


class EvalCase(BaseModel):
    """One instruction with recorded planner output and expected behavior."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1, description="Stable case identifier")
    category: EvalCategory = Field(description="Behavior category under test")
    instruction: str = Field(min_length=1, description="Chinese editing instruction")
    mode: AgentExecutionMode = Field(
        default="auto",
        description="Requested execution mode passed to the mode router",
    )
    canvas_context: str = Field(
        default="canvas 1080x1080; 1 layers; active layer layer_1",
        description="Canvas summary supplied to the planner",
    )
    history: list[dict[str, Any]] = Field(
        default_factory=lambda: list[dict[str, Any]](),
        description="Optional chronological conversation history entries",
    )
    fixture: list[dict[str, Any]] | None = Field(
        default=None,
        description="Recorded planner tool calls, or null when unsupported",
    )
    scripted_responses: list[dict[str, Any]] | None = Field(
        default=None,
        description="Scripted multi-turn ReAct responses (tool calls or final text)",
    )
    reply_fixture: str | None = Field(
        default=None,
        description="Recorded natural language reply when mode is reply or unsupported",
    )
    expected: ExpectedBehavior = Field(description="Expected behavior assertions")


class EvalSet(BaseModel):
    """Versioned evaluation set with required category coverage."""

    model_config = ConfigDict(extra="forbid")

    version: str = Field(min_length=1, description="Evaluation set version")
    cases: list[EvalCase] = Field(
        default_factory=lambda: list[EvalCase](), description="Evaluation cases"
    )

    @model_validator(mode="after")
    def validate_coverage(self) -> Self:
        """Reject a set that misses a required category or repeats an id.

        Returns:
            Validated evaluation set.

        Raises:
            ValueError: If a required category is missing or ids repeat.
        """
        categories = {case.category for case in self.cases}
        missing = REQUIRED_CATEGORIES - categories
        if missing:
            raise ValueError(
                "Evaluation set misses required categories: "
                + ", ".join(sorted(missing))
            )
        seen: set[str] = set()
        for case in self.cases:
            if case.case_id in seen:
                raise ValueError(f"Duplicate evaluation case id: {case.case_id}")
            seen.add(case.case_id)
        return self
