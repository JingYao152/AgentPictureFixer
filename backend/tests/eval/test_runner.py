"""Runner assertions catch wrong tools, invalid parameters, and missing fixtures."""

from __future__ import annotations

from tests.eval.models import EvalCase, ExpectedBehavior
from tests.eval.runner import fixture_planner, run_case


def _case(
    *,
    fixture: list[dict[str, object]] | None,
    expected: ExpectedBehavior,
) -> EvalCase:
    """Build a case for runner-focused tests.

    Args:
        fixture: Recorded planner output.
        expected: Expected behavior assertions.

    Returns:
        Evaluation case.
    """
    return EvalCase(
        case_id="runner-case",
        category="single_action",
        instruction="test instruction",
        fixture=fixture,
        expected=expected,
    )


def test_runner_fails_when_the_wrong_tool_is_selected() -> None:
    """A tool name mismatch fails even when the plan is structurally valid."""
    case = _case(
        fixture=[{"tool": "decompose_layers", "params": {}}],
        expected=ExpectedBehavior(tools=["remove_background"]),
    )

    result = run_case(case, fixture_planner(case))

    assert result.passed is False
    assert any("tools expected" in failure for failure in result.failures)
    assert result.actual_tools == ("decompose_layers",)


def test_runner_fails_when_a_parameter_violates_its_schema() -> None:
    """An out-of-range parameter fails before any step can execute."""
    case = _case(
        fixture=[
            {
                "tool": "adjust_color",
                "params": {"layer_id": "active_layer", "exposure": 2.0},
            }
        ],
        expected=ExpectedBehavior(tools=["adjust_color"]),
    )

    result = run_case(case, fixture_planner(case))

    assert result.passed is False
    assert any("plan validation failed" in failure for failure in result.failures)


def test_runner_fails_when_the_fixture_is_missing() -> None:
    """A missing recorded response fails without calling a live model."""
    case = _case(
        fixture=None,
        expected=ExpectedBehavior(tools=["upscale"]),
    )

    result = run_case(case, fixture_planner(case))

    assert result.passed is False
    assert any("missing fixture" in failure for failure in result.failures)


def test_runner_fails_when_confirmation_policy_differs() -> None:
    """A single-step plan must not claim to require confirmation."""
    case = _case(
        fixture=[{"tool": "flip_horizontal", "params": {}}],
        expected=ExpectedBehavior(tools=["flip_horizontal"], require_confirmation=True),
    )

    result = run_case(case, fixture_planner(case))

    assert result.passed is False
    assert any("confirmation expected" in failure for failure in result.failures)


def test_runner_passes_conversational_reply_with_reply_fixture() -> None:
    """A conversational reply case passes with empty tools and non-empty reply."""
    case = EvalCase(
        case_id="reply-case",
        category="conversational_reply",
        instruction="这张图哪里需要调整?",
        fixture=None,
        reply_fixture="建议适当提高阴影并微调色温。",
        expected=ExpectedBehavior(
            mode="reply",
            tools=[],
            require_confirmation=False,
        ),
    )

    result = run_case(case, fixture_planner(case))

    assert result.passed is True
    assert result.failures == ()
    assert result.actual_tools == ()


def test_runner_fails_reply_mode_when_reply_fixture_is_missing() -> None:
    """A reply case without a non-empty reply_fixture fails evaluation."""
    case = EvalCase(
        case_id="reply-missing-text",
        category="conversational_reply",
        instruction="这张图哪里需要调整?",
        fixture=None,
        reply_fixture="   ",
        expected=ExpectedBehavior(
            mode="reply",
            tools=[],
            require_confirmation=False,
        ),
    )

    result = run_case(case, fixture_planner(case))

    assert result.passed is False
    assert any("reply_fixture" in failure for failure in result.failures)


def test_runner_fails_reply_mode_when_planner_emits_tool_calls() -> None:
    """A reply case fails if the planner emits tool calls instead of replying."""
    case = EvalCase(
        case_id="reply-unexpected-tools",
        category="conversational_reply",
        instruction="这张图哪里需要调整?",
        fixture=[
            {
                "tool": "adjust_color",
                "params": {"layer_id": "active_layer", "exposure": 0.2},
            }
        ],
        reply_fixture="建议适当提高曝光。",
        expected=ExpectedBehavior(
            mode="reply",
            tools=[],
            require_confirmation=False,
        ),
    )

    result = run_case(case, fixture_planner(case))

    assert result.passed is False
    assert result.actual_tools == ("adjust_color",)
    assert any("reply mode" in failure for failure in result.failures)


def test_runner_checks_resolved_mode_and_react_max_iterations() -> None:
    """Runner catches resolved_mode mismatches and ReAct iteration overruns."""
    wrong_route = EvalCase(
        case_id="wrong-route",
        category="react_iterative",
        mode="auto",
        instruction="水平翻转",
        fixture=[{"tool": "flip_horizontal", "params": {}}],
        expected=ExpectedBehavior(
            mode="plan",
            resolved_mode="react",
            tools=["flip_horizontal"],
        ),
    )
    route_result = run_case(wrong_route, fixture_planner(wrong_route))
    assert route_result.passed is False
    assert any("resolved_mode expected" in f for f in route_result.failures)

    over_iter = EvalCase(
        case_id="over-iter",
        category="react_iterative",
        mode="react",
        instruction="先提亮看看",
        scripted_responses=[
            {
                "tool": "adjust_color",
                "params": {"layer_id": "layer_1", "exposure": 0.1},
            },
            {
                "tool": "adjust_color",
                "params": {"layer_id": "layer_1", "exposure": 0.2},
            },
            {"text": "done"},
        ],
        expected=ExpectedBehavior(
            mode="react",
            resolved_mode="react",
            max_iterations=1,
            tools=["adjust_color", "adjust_color"],
        ),
    )
    iter_result = run_case(over_iter, fixture_planner(over_iter))
    assert iter_result.passed is False
    assert any("iterations expected <=" in f for f in iter_result.failures)


def test_runner_accepts_matching_alternative_plan_expectation() -> None:
    """A plan matching an equivalent alternative branch passes with full assertions."""
    from tests.eval.models import ParamConstraint, PlanExpectation

    case = _case(
        fixture=[
            {
                "tool": "replace_background",
                "params": {"layer_id": "layer_1", "prompt": "sunny beach"},
            }
        ],
        expected=ExpectedBehavior(
            tools=["remove_background", "replace_background"],
            require_confirmation=True,
            alternatives=[
                PlanExpectation(
                    tools=["replace_background"],
                    require_confirmation=False,
                    param_constraints=[
                        ParamConstraint(step="step_1", field="prompt", op="present")
                    ],
                )
            ],
        ),
    )

    result = run_case(case, fixture_planner(case))

    assert result.passed is True
    assert result.failures == ()
    assert result.tools_matched is True
    assert result.expected_tools == ("replace_background",)
    assert result.actual_tools == ("replace_background",)
    assert result.param_assertions_passed == 1
    assert result.param_assertions_total == 1


def test_runner_reports_matched_alternative_failure_or_all_options() -> None:
    """Failing alternative branches keep tools_matched or list every valid option."""
    from tests.eval.models import ParamConstraint, PlanExpectation

    bad_param = _case(
        fixture=[
            {
                "tool": "replace_background",
                "params": {"layer_id": "layer_1", "prompt": "sunny beach"},
            }
        ],
        expected=ExpectedBehavior(
            tools=["remove_background", "replace_background"],
            require_confirmation=True,
            alternatives=[
                PlanExpectation(
                    tools=["replace_background"],
                    require_confirmation=False,
                    param_constraints=[
                        ParamConstraint(
                            step="step_1", field="prompt", op="eq", value="snow"
                        )
                    ],
                )
            ],
        ),
    )

    bad_param_result = run_case(bad_param, fixture_planner(bad_param))
    assert bad_param_result.passed is False
    assert bad_param_result.tools_matched is True
    assert any("step_1.prompt" in f for f in bad_param_result.failures)

    wrong_tool = _case(
        fixture=[{"tool": "upscale", "params": {"scale": 2.0}}],
        expected=bad_param.expected,
    )

    wrong_tool_result = run_case(wrong_tool, fixture_planner(wrong_tool))
    assert wrong_tool_result.passed is False
    assert wrong_tool_result.tools_matched is False
    assert any(
        "tools expected one of" in f and "replace_background" in f
        for f in wrong_tool_result.failures
    )
