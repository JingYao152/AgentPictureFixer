"""Offline evaluation never constructs a live model, and live scope is bounded."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from app.agent import mode_router, planner as planner_module
from tests.eval.live import InvocationCounter, run_live_case
from tests.eval.models import EvalCase, ExpectedBehavior
from tests.eval.runner import (
    fixture_planner,
    is_live_eligible,
    load_eval_sets,
    run_case,
    run_live_eval_set,
)

if TYPE_CHECKING:
    import pytest

CASES_PATH = Path(__file__).with_name("cases.json")
MODES_PATH = Path(__file__).with_name("cases") / "agent-modes.json"


def test_offline_clarify_never_constructs_a_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An offline clarify case uses the deterministic fallback only."""

    def _explode() -> None:
        raise AssertionError("offline clarify must not build a clarification model")

    monkeypatch.setattr(mode_router, "get_clarification_model", _explode)
    case = EvalCase(
        case_id="clarify-offline",
        category="clarification",
        instruction="帮我把它弄得好看一点",
        expected=ExpectedBehavior(mode="clarify", stop_reason="clarification"),
    )

    result = run_case(case, fixture_planner(case))

    assert result.passed is True


def test_offline_run_uses_no_live_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Offline planning never reaches a model even with planning enabled."""
    monkeypatch.setattr(planner_module.settings, "planner_enabled", True)
    planner_module.get_planner.cache_clear()
    eval_set = load_eval_sets([CASES_PATH, MODES_PATH])

    results = run_case(eval_set.cases[0], fixture_planner(eval_set.cases[0]))

    assert results.invocations == 0


def test_switching_modes_clears_both_model_caches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cache-clearing clears the planner and clarification models together."""
    calls: list[str] = []
    monkeypatch.setattr(
        planner_module.get_planner, "cache_clear", lambda: calls.append("planner")
    )
    monkeypatch.setattr(
        mode_router.get_clarification_model,
        "cache_clear",
        lambda: calls.append("clarify"),
    )

    from tests.eval import live

    live.clear_model_caches()

    assert calls == ["planner", "clarify"]


def test_scripted_react_cases_are_offline_only() -> None:
    """Every scripted case is excluded and reported as skipped."""
    eval_set = load_eval_sets([CASES_PATH, MODES_PATH])
    scripted = [case for case in eval_set.cases if case.scripted_responses]

    assert len(scripted) == 5
    assert all(not is_live_eligible(case) for case in scripted)

    from langchain_core.messages import AIMessage
    from langchain_core.runnables import RunnableLambda

    fake = RunnableLambda(lambda _messages: AIMessage(content="可以试试提亮。"))
    results = run_live_eval_set(
        eval_set,
        InvocationCounter(200),
        plan_model=fake,
        clarify_model=fake,
    )
    skipped = [result for result in results if result.status == "skipped"]

    assert len(skipped) == 5
    assert {result.skipped_reason for result in skipped} == {"offline-guardrail"}
    assert len([r for r in results if r.status != "skipped"]) == 22


def test_live_plan_case_skips_the_fixture_gate() -> None:
    """A live plan case is judged from the model, not the missing fixture."""
    case = EvalCase(
        case_id="live-plan",
        category="single_action",
        instruction="水平翻转",
        fixture=None,
        expected=ExpectedBehavior(tools=["flip_horizontal"]),
    )
    counter = InvocationCounter(10)

    from langchain_core.messages import AIMessage
    from langchain_core.runnables import RunnableLambda

    dialogue = [
        AIMessage(
            content="",
            tool_calls=[{"id": "call_1", "name": "flip_horizontal", "args": {}}],
        ),
        AIMessage(content=""),
    ]
    cursor = 0

    def _scripted(_messages: object) -> AIMessage:
        nonlocal cursor
        reply = dialogue[min(cursor, len(dialogue) - 1)]
        cursor += 1
        return reply

    from tests.eval import live as live_module

    counted = live_module._counted(RunnableLambda(_scripted), counter)
    outcome = run_live_case(case, counter, plan_model=counted)
    result = run_case(case, fixture_planner(case), live=outcome)

    assert result.passed is True
    assert result.actual_tools == ("flip_horizontal",)
    assert result.invocations > 0
