"""Live evaluation adapters stay offline-testable and budget-safe."""

from __future__ import annotations

import inspect

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
import pytest

from app.agent import planner as planner_module
from tests.eval import live as live_module
from tests.eval.live import (
    BudgetExceeded,
    InvocationCounter,
    build_live_clarify_model,
    build_live_plan_model,
    probe_endpoint,
    run_live_case,
)
from tests.eval.models import EvalCase, ExpectedBehavior


def _model(replies: list[AIMessage]) -> RunnableLambda[object, AIMessage]:
    """Build a scripted runnable returning the given messages in order.

    Args:
        replies: Messages returned in sequence; the last repeats.

    Returns:
        Scripted runnable.
    """
    cursor = 0

    def _invoke(_messages: object) -> AIMessage:
        nonlocal cursor
        reply = replies[min(cursor, len(replies) - 1)]
        cursor += 1
        return reply

    return RunnableLambda(_invoke)


def _case(mode: str = "plan", **expected: object) -> EvalCase:
    """Build a minimal case for the requested expected mode.

    Args:
        mode: Expected planner mode.
        **expected: Additional `ExpectedBehavior` fields.

    Returns:
        Evaluation case.
    """
    return EvalCase(
        case_id="live-case",
        category="single_action",
        instruction="水平翻转",
        expected=ExpectedBehavior(mode=mode, **expected),  # type: ignore[arg-type]
    )


def test_plan_model_binds_tools_and_drops_sdk_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The live plan model is tool-bound, retry-free, and time-limited."""
    captured: dict[str, object] = {}

    class _FakeChat:
        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)
            self.bound = False

        def bind_tools(self, schemas: object) -> _FakeChat:
            self.bound = True
            captured["schemas"] = schemas
            return self

        def invoke(self, messages: object) -> AIMessage:
            return AIMessage(content="")

    monkeypatch.setattr(live_module, "ChatOpenAI", _FakeChat)
    counter = InvocationCounter(max_invocations=5)
    model = build_live_plan_model(counter)

    assert getattr(model, "func", None) is not None
    assert captured["max_retries"] == 0
    assert captured["timeout"] == pytest.approx(60.0)
    assert captured["schemas"]


def test_clarify_model_is_not_tool_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    """The clarification model keeps the same limits without tool bindings."""
    captured: dict[str, object] = {}

    class _FakeChat:
        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)

        def bind_tools(self, schemas: object) -> _FakeChat:
            raise AssertionError("clarify model must not bind tools")

        def invoke(self, messages: object) -> AIMessage:
            return AIMessage(content="ok")

    monkeypatch.setattr(live_module, "ChatOpenAI", _FakeChat)
    counter = InvocationCounter(max_invocations=5)
    build_live_clarify_model(counter).invoke([])

    assert captured["max_retries"] == 0
    assert captured["timeout"] == pytest.approx(60.0)
    assert counter.invocations == 1


def test_live_outcome_maps_each_planner_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Plan, reply, unsupported, and unavailable all map into the outcome."""
    counter = InvocationCounter(max_invocations=50)

    plan_replies = _model(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_1",
                        "name": "flip_horizontal",
                        "args": {},
                    }
                ],
            ),
            AIMessage(content=""),
        ]
    )
    plan_outcome = run_live_case(_case(), counter, plan_model=plan_replies)
    assert plan_outcome.mode == "plan"
    assert plan_outcome.steps == [{"tool": "flip_horizontal", "params": {}}]

    reply_model = _model([AIMessage(content="建议提高曝光。")])
    reply_outcome = run_live_case(
        _case(mode="reply"), InvocationCounter(50), plan_model=reply_model
    )
    assert reply_outcome.mode == "reply"
    assert reply_outcome.reply_text == "建议提高曝光。"

    unsupported_model = _model([AIMessage(content="[UNSUPPORTED] 这不太适合修图。")])
    unsupported_outcome = run_live_case(
        _case(mode="unsupported"), InvocationCounter(50), plan_model=unsupported_model
    )
    assert unsupported_outcome.mode == "unsupported"


def test_unavailable_model_response_is_preserved() -> None:
    """An exception inside the planner surfaces as an unavailable outcome."""

    def _explode(_messages: object) -> AIMessage:
        raise RuntimeError("upstream down")

    outcome = run_live_case(
        _case(), InvocationCounter(10), plan_model=RunnableLambda(_explode)
    )

    assert outcome.mode == "unavailable"


def test_clarify_fallback_is_reported_not_swallowed() -> None:
    """A failing clarification model keeps `used_fallback` for the assertions."""

    def _explode(_messages: object) -> AIMessage:
        raise RuntimeError("upstream down")

    outcome = run_live_case(
        _case(mode="clarify"),
        InvocationCounter(10),
        clarify_model=RunnableLambda(_explode),
    )

    assert outcome.used_fallback is True
    assert outcome.mode == "clarify"


def test_budget_exceeded_is_not_an_exception_subclass() -> None:
    """The budget error must escape the production `except Exception` guards."""
    assert issubclass(BudgetExceeded, BaseException)
    assert not issubclass(BudgetExceeded, Exception)


def test_budget_exceeded_survives_planner_and_clarify_guards() -> None:
    """Both production guards re-raise the budget error unchanged."""

    def _charge_then_explode(_messages: object) -> AIMessage:
        raise BudgetExceeded("budget spent")

    model = RunnableLambda(_charge_then_explode)

    with pytest.raises(BudgetExceeded):
        run_live_case(_case(), InvocationCounter(0), plan_model=model)
    with pytest.raises(BudgetExceeded):
        run_live_case(_case(mode="clarify"), InvocationCounter(0), clarify_model=model)


def test_probe_reports_failure_without_raising() -> None:
    """A failing probe returns a reason instead of propagating."""

    def _explode(_messages: object) -> AIMessage:
        raise RuntimeError("connection refused")

    ok, reason = probe_endpoint(InvocationCounter(5), RunnableLambda(_explode))

    assert ok is False
    assert "probe failed" in reason


@pytest.mark.asyncio
async def test_plan_with_llm_accepts_injected_model() -> None:
    """`plan_with_llm` uses the injected model and keeps its old default path."""
    signature = inspect.signature(planner_module.plan_with_llm)
    assert signature.parameters["model"].default is None

    injected = _model(
        [
            AIMessage(
                content="",
                tool_calls=[{"id": "call_1", "name": "flip_vertical", "args": {}}],
            ),
            AIMessage(content=""),
        ]
    )
    outcome = await planner_module.plan_with_llm(
        "垂直翻转", "canvas 1080x1080", model=injected
    )

    assert outcome.mode == "plan"
    assert [step["tool"] for step in outcome.steps] == ["flip_vertical"]
