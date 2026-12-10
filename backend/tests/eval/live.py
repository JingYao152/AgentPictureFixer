"""Live planning-model execution for the agent behavior evaluation."""

from __future__ import annotations

import asyncio
import os
import time
from typing import TYPE_CHECKING, Any

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableLambda
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.agent.mode_router import clarify_instruction
from app.agent.planner import build_tool_schemas, plan_with_llm
from app.core.config import settings

if TYPE_CHECKING:
    from collections.abc import Callable

    from langchain_core.language_models import LanguageModelInput
    from langchain_core.runnables import Runnable

    from tests.eval.models import EvalCase

DEFAULT_MAX_INVOCATIONS = 120
DEFAULT_TIMEOUT_SECONDS = 60.0


class BudgetExceeded(BaseException):
    """Raised when a live run exceeds its model invocation budget.

    Inherits `BaseException` so the production planning and clarification
    paths, which catch `Exception` to degrade gracefully, cannot swallow it.
    """


class LiveOutcome(BaseModel):
    """Structured result of running one case against a real model."""

    model_config = ConfigDict(extra="forbid")

    mode: str = Field(description="plan, reply, unsupported, unavailable, or clarify")
    steps: list[dict[str, Any]] = Field(
        default_factory=list, description="Tool calls when the mode is plan"
    )
    reply_text: str = Field(default="", description="Model reply text")
    suggestions: list[str] = Field(
        default_factory=list, description="Clarification options when applicable"
    )
    used_fallback: bool = Field(
        default=False, description="Whether the deterministic fallback replied"
    )
    invocations: int = Field(default=0, ge=0, description="Model invocations used")
    latencies_ms: list[float] = Field(
        default_factory=list, description="Per-invocation latency samples"
    )


class InvocationCounter:
    """Count model invocations and record their latency."""

    def __init__(self, max_invocations: int) -> None:
        """Initialize the counter.

        Args:
            max_invocations: Hard limit before `BudgetExceeded` is raised.
        """
        self.max_invocations = max_invocations
        self.invocations = 0
        self.latencies_ms: list[float] = []

    def charge(self, elapsed_ms: float) -> None:
        """Record one completed invocation.

        Args:
            elapsed_ms: Wall-clock duration of the invocation.

        Raises:
            BudgetExceeded: When the hard limit is already reached.
        """
        if self.invocations >= self.max_invocations:
            raise BudgetExceeded(
                f"Live invocation budget exceeded: attempted "
                f"{self.invocations + 1} > {self.max_invocations}"
            )
        self.invocations += 1
        self.latencies_ms.append(elapsed_ms)


def _counted(
    model: Runnable[LanguageModelInput, AIMessage],
    counter: InvocationCounter,
) -> RunnableLambda[Any, AIMessage]:
    """Wrap a model so each invocation is budgeted and timed.

    Args:
        model: Bound chat model returning `AIMessage`.
        counter: Shared invocation counter.

    Returns:
        Runnable that charges the counter around each invocation.
    """

    def _invoke(messages: object) -> AIMessage:
        if counter.invocations >= counter.max_invocations:
            raise BudgetExceeded(
                f"Live invocation budget exceeded: attempted "
                f"{counter.invocations + 1} > {counter.max_invocations}"
            )
        started = time.monotonic()
        try:
            return model.invoke(messages)  # type: ignore[arg-type]
        finally:
            counter.charge((time.monotonic() - started) * 1000)

    return RunnableLambda(_invoke)


def _model_config() -> dict[str, Any]:
    """Return the live chat model settings shared by plan and clarify models.

    Returns:
        Keyword arguments for `ChatOpenAI`.
    """
    try:
        timeout = float(os.getenv("EVAL_TIMEOUT_SECONDS", str(DEFAULT_TIMEOUT_SECONDS)))
    except ValueError:
        timeout = DEFAULT_TIMEOUT_SECONDS
    return {
        "model": settings.planner_model,
        "base_url": settings.openai_base_url,
        "api_key": SecretStr(settings.openai_api_key or "local"),
        "temperature": 0,
        "max_retries": 0,
        "timeout": timeout,
    }


def build_live_plan_model(
    counter: InvocationCounter,
) -> Runnable[LanguageModelInput, AIMessage]:
    """Build the tool-bound plan model with no SDK retries and a timeout.

    Args:
        counter: Shared invocation counter.

    Returns:
        Counted, tool-bound chat model.
    """
    model = ChatOpenAI(**_model_config()).bind_tools(build_tool_schemas())
    return _counted(model, counter)


def build_live_clarify_model(
    counter: InvocationCounter,
) -> Runnable[LanguageModelInput, AIMessage]:
    """Build the clarification model without tool bindings.

    Args:
        counter: Shared invocation counter.

    Returns:
        Counted, unbound chat model.
    """
    return _counted(ChatOpenAI(**_model_config()), counter)


def clear_model_caches() -> None:
    """Drop cached planner and clarification models before a mode switch."""
    from app.agent.mode_router import get_clarification_model
    from app.agent.planner import get_planner

    get_planner.cache_clear()
    get_clarification_model.cache_clear()


def max_invocations_from_env() -> int:
    """Return the configured invocation budget.

    Returns:
        Budget from `EVAL_MAX_INVOCATIONS`, or the default.
    """
    raw = os.getenv("EVAL_MAX_INVOCATIONS")
    if not raw:
        return DEFAULT_MAX_INVOCATIONS
    try:
        return max(1, int(raw))
    except ValueError:
        return DEFAULT_MAX_INVOCATIONS


def run_live_case(
    case: EvalCase,
    counter: InvocationCounter,
    *,
    plan_model: Runnable[LanguageModelInput, AIMessage] | None = None,
    clarify_model: Runnable[LanguageModelInput, AIMessage] | None = None,
) -> LiveOutcome:
    """Execute one case against the configured live models.

    Args:
        case: Case definition.
        counter: Invocation counter shared by the whole run.
        plan_model: Optional injected plan model for tests.
        clarify_model: Optional injected clarification model for tests.

    Returns:
        Structured live outcome.

    Raises:
        BudgetExceeded: When the invocation budget is exhausted.
    """
    plan = plan_model if plan_model is not None else build_live_plan_model(counter)
    clarify = (
        clarify_model
        if clarify_model is not None
        else build_live_clarify_model(counter)
    )
    start_invocations = counter.invocations
    start_latencies = len(counter.latencies_ms)

    if case.expected.mode == "clarify":
        try:
            result = asyncio.run(
                clarify_instruction(
                    case.instruction,
                    case.canvas_context,
                    history=case.history,
                    model=clarify,
                )
            )
        except BudgetExceeded:
            raise
        return LiveOutcome(
            mode="clarify",
            reply_text=result.reply_text,
            suggestions=list(result.suggestions),
            used_fallback=result.used_fallback,
            invocations=counter.invocations - start_invocations,
            latencies_ms=counter.latencies_ms[start_latencies:],
        )

    outcome = asyncio.run(
        plan_with_llm(
            case.instruction,
            case.canvas_context,
            history=case.history or None,
            model=plan,
        )
    )
    return LiveOutcome(
        mode=outcome.mode,
        steps=[dict(step) for step in outcome.steps],
        reply_text=outcome.reply_text or "",
        invocations=counter.invocations - start_invocations,
        latencies_ms=counter.latencies_ms[start_latencies:],
    )


def probe_endpoint(
    counter: InvocationCounter,
    model: Runnable[LanguageModelInput, AIMessage] | None = None,
) -> tuple[bool, str]:
    """Check that the live model answers with one minimal invocation.

    Args:
        counter: Invocation counter charged by the probe.
        model: Optional injected model for tests.

    Returns:
        Whether the endpoint answered, plus a human-readable reason.

    Raises:
        BudgetExceeded: When the invocation budget is exhausted.
    """
    active = model if model is not None else build_live_clarify_model(counter)
    try:
        active.invoke([HumanMessage(content="ping")])
    except BudgetExceeded:
        raise
    except Exception as exc:
        return False, f"planning endpoint probe failed: {type(exc).__name__}"
    return True, "ok"


def make_planner(
    model: Runnable[LanguageModelInput, AIMessage],
) -> Callable[[str, str], list[dict[str, Any]] | None]:
    """Adapt a live model to the `PlannerCallable` signature.

    Args:
        model: Bound chat model.

    Returns:
        Callable returning planned steps for an instruction.
    """

    def plan(instruction: str, canvas_context: str) -> list[dict[str, Any]] | None:
        outcome = asyncio.run(plan_with_llm(instruction, canvas_context, model=model))
        return [dict(step) for step in outcome.steps] if outcome.steps else None

    return plan
