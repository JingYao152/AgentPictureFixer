"""Evaluation set loading and case execution."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
import json
from typing import TYPE_CHECKING, Any, NamedTuple, TypedDict, cast
import uuid

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from app.agent.mode_router import clarify_instruction, route_turn_mode
from app.agent.plan import assemble_steps, needs_confirm, settle_status
from app.agent.planner import build_history_messages
from app.agent.react import InMemoryReactRuntime, run_react_loop
from app.agent.validator import PlanValidationError, validate_dag_plan
from app.schemas.layer_doc import LayerDocument, LayerNode
from app.schemas.plan import DAGStep

if TYPE_CHECKING:
    from pathlib import Path

    from langchain_core.language_models import LanguageModelInput
    from langchain_core.runnables import Runnable

    from tests.eval.live import InvocationCounter, LiveOutcome
    from tests.eval.models import EvalCase, EvalSet, ParamConstraint, PlanExpectation

PlannerCallable = Callable[[str, str], list[dict[str, Any]] | None]


def load_eval_set(path: Path) -> EvalSet:
    """Load and validate an evaluation set from JSON.

    Args:
        path: Path to the evaluation set file.

    Returns:
        Validated evaluation set.
    """
    from tests.eval.models import EvalSet

    payload = json.loads(path.read_text(encoding="utf-8"))
    return EvalSet.model_validate(payload)


def load_eval_sets(paths: Sequence[Path]) -> EvalSet:
    """Load and merge multiple evaluation JSON files into one validated EvalSet.

    Args:
        paths: Ordered paths to evaluation JSON files.

    Returns:
        Combined and validated `EvalSet`.
    """
    from tests.eval.models import EvalSet

    version = "1"
    merged_cases: list[dict[str, Any]] = []
    for idx, path in enumerate(paths):
        payload = cast("dict[str, Any]", json.loads(path.read_text(encoding="utf-8")))
        if idx == 0 and isinstance(payload.get("version"), str):
            version = payload["version"]
        raw_cases = payload.get("cases")
        if isinstance(raw_cases, list):
            merged_cases.extend(
                cast("dict[str, Any]", item)
                for item in cast("list[object]", raw_cases)
                if isinstance(item, dict)
            )
    return EvalSet.model_validate({"version": version, "cases": merged_cases})


def _constraint_failure(
    constraint: ParamConstraint, steps: list[DAGStep]
) -> str | None:
    """Evaluate one parameter constraint.

    Args:
        constraint: Declared assertion.
        steps: Validated plan steps in execution order.

    Returns:
        Failure description, or None when the constraint holds.
    """
    step = next((item for item in steps if item.step_id == constraint.step), None)
    if step is None:
        return f"constraint step {constraint.step} not found"
    if constraint.op == "present":
        if constraint.field not in step.input_params:
            return (
                f"{constraint.step}.{constraint.field} missing "
                f"(params: {sorted(step.input_params)})"
            )
        return None

    actual = step.input_params.get(constraint.field)
    expected = constraint.value
    if constraint.op == "eq":
        matched = actual == expected
    elif constraint.op == "in":
        matched = (
            actual in expected if isinstance(expected, list) else actual == expected
        )
    elif not isinstance(actual, int | float):
        matched = False
    elif constraint.op == "gt":
        matched = actual > expected
    elif constraint.op == "gte":
        matched = actual >= expected
    elif constraint.op == "lt":
        matched = actual < expected
    else:
        matched = actual <= expected
    if matched:
        return None
    return (
        f"{constraint.step}.{constraint.field} expected {constraint.op} {expected!r}, "
        f"got {actual!r}"
    )


def _simulate_terminal_status(steps: list[DAGStep], fail_step: str | None) -> str:
    """Apply terminal statuses and summarize the plan state.

    Args:
        steps: Validated plan steps.
        fail_step: Step that should be marked failed, if any.

    Returns:
        Aggregated plan status from the real status helper.
    """
    for step in steps:
        step.status = "failed" if step.step_id == fail_step else "succeeded"
    return settle_status(steps)


def _build_scripted_react_model(
    scripted_responses: list[dict[str, Any]],
) -> RunnableLambda[Any, AIMessage]:
    """Build a deterministic fake model from scripted ReAct response entries.

    Args:
        scripted_responses: Sequence of tool-call or text response dicts.

    Returns:
        RunnableLambda yielding scripted AIMessage instances.
    """
    messages: list[AIMessage] = []
    for idx, item in enumerate(scripted_responses, start=1):
        if "tool" in item:
            messages.append(
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": f"eval_call_{idx}",
                            "name": str(item["tool"]),
                            "args": dict(
                                cast("dict[str, Any]", item.get("params") or {})
                            ),
                        }
                    ],
                )
            )
        else:
            messages.append(AIMessage(content=str(item.get("text") or "Done.")))

    cursor = 0

    def _invoke(_msgs: object) -> AIMessage:
        nonlocal cursor
        if cursor >= len(messages):
            return AIMessage(content="Done.")
        reply = messages[cursor]
        cursor += 1
        return reply

    return RunnableLambda(_invoke)


def _run_react_case(
    case: EvalCase,
    route_failures: list[str],
) -> CaseResult:
    """Execute a scripted multi-turn ReAct evaluation case.

    Args:
        case: Evaluation case with `scripted_responses`.
        route_failures: Any mode-routing failures already detected.

    Returns:
        Evaluated `CaseResult`.
    """
    failures = list(route_failures)
    if not case.scripted_responses:
        failures.append("missing scripted_responses: no recorded ReAct sequence")
        return CaseResult(
            case_id=case.case_id,
            category=case.category,
            passed=False,
            failures=tuple(failures),
            expected_tools=tuple(case.expected.tools),
            actual_tools=(),
        )

    doc = LayerDocument(
        canvas_width=1080,
        canvas_height=1080,
        active_layer_id="layer_1",
        layers=[LayerNode(id="layer_1", name="Base", role="base")],
    )
    runtime = InMemoryReactRuntime(doc)
    model = _build_scripted_react_model(case.scripted_responses)
    result = asyncio.run(
        run_react_loop(
            session_id=uuid.uuid4(),
            message_id=uuid.uuid4(),
            prompt=case.instruction,
            runtime=runtime,
            history=list(case.history),
            model=model,
        )
    )

    executed_entries = [
        entry for entry in result.trace if entry.status in {"succeeded", "handoff"}
    ]
    actual_tools = [entry.tool for entry in executed_entries]
    expected_tools = list(case.expected.tools)

    observed = actual_tools
    if not case.expected.ordered:
        observed = sorted(actual_tools)
        expected_tools = sorted(expected_tools)
    if observed != expected_tools:
        failures.append(f"tools expected {expected_tools}, got {actual_tools}")

    if (
        case.expected.max_iterations is not None
        and result.iterations > case.expected.max_iterations
    ):
        failures.append(
            f"iterations expected <= {case.expected.max_iterations}, "
            f"got {result.iterations}"
        )

    if (
        case.expected.stop_reason is not None
        and result.stop_reason != case.expected.stop_reason
    ):
        failures.append(
            f"stop_reason expected {case.expected.stop_reason}, "
            f"got {result.stop_reason}"
        )

    trace_steps = [
        DAGStep(
            step_id=f"step_{idx}",
            tool_name=entry.tool,
            input_params=dict(entry.params_summary),
            depends_on=[],
        )
        for idx, entry in enumerate(executed_entries, start=1)
    ]
    for constraint in case.expected.param_constraints:
        failure = _constraint_failure(constraint, trace_steps)
        if failure is not None:
            failures.append(failure)

    return CaseResult(
        case_id=case.case_id,
        category=case.category,
        passed=not failures,
        failures=tuple(failures),
        expected_tools=tuple(case.expected.tools),
        actual_tools=tuple(actual_tools),
    )


def run_case(
    case: EvalCase,
    planner: PlannerCallable,
    *,
    live: LiveOutcome | None = None,
) -> CaseResult:
    """Execute one evaluation case against a planner function or live outcome.

    Args:
        case: Case definition with fixture and expectations.
        planner: Function returning recorded tool calls for the instruction.
        live: Optional real-model outcome. When provided, assertions read the
            live outcome instead of the recorded fixture.

    Returns:
        Case result with pass flag, failure reasons, and observed tools.
    """
    if case.history:
        build_history_messages(case.history)

    route_failures: list[str] = []
    if case.expected.resolved_mode is not None:
        decision = route_turn_mode(case.instruction, requested_mode=case.mode)
        if decision.resolved_mode != case.expected.resolved_mode:
            route_failures.append(
                f"resolved_mode expected {case.expected.resolved_mode}, "
                f"got {decision.resolved_mode}"
            )

    live_kwargs = _live_kwargs(live)
    expected_mode = case.expected.mode
    if expected_mode == "clarify":
        failures = list(route_failures)
        if live is not None:
            if live.mode != "clarify" or live.used_fallback:
                failures.append(
                    "clarification fell back or returned an unexpected live mode: "
                    f"{live.mode}"
                )
            reply_text = live.reply_text
            suggestions = list(live.suggestions)
            actual_tools = tuple(
                str(step.get("tool", ""))
                for step in live.steps
                if isinstance(step, dict)
            )
        else:
            if case.reply_fixture:
                clarify_res = asyncio.run(
                    clarify_instruction(
                        case.instruction,
                        case.canvas_context,
                        history=case.history,
                        model=RunnableLambda(
                            lambda _msgs: AIMessage(content=case.reply_fixture or "")
                        ),
                    )
                )
            else:
                from app.agent.mode_router import _deterministic_clarification

                clarify_res = _deterministic_clarification(case.instruction)
            reply_text = clarify_res.reply_text
            suggestions = list(clarify_res.suggestions)
            actual_tools = ()
        if not reply_text.strip():
            failures.append("clarification reply was empty")
        if not 0 <= len(suggestions) <= 3:
            failures.append(
                f"clarification suggestions expected 0-3, got {len(suggestions)}"
            )
        if case.expected.tools:
            failures.append(f"tools expected {case.expected.tools}, got []")
        if case.expected.require_confirmation:
            failures.append("confirmation expected True, got False")
        if (
            case.expected.stop_reason is not None
            and case.expected.stop_reason != "clarification"
        ):
            failures.append(
                f"stop_reason expected {case.expected.stop_reason}, got clarification"
            )
        return CaseResult(
            case_id=case.case_id,
            category=case.category,
            passed=not failures,
            failures=tuple(failures),
            expected_tools=tuple(case.expected.tools),
            actual_tools=actual_tools,
            **live_kwargs,
        )

    if expected_mode == "react":
        return _run_react_case(case, route_failures)

    if expected_mode == "reply":
        if live is not None:
            raw = live.steps
            actual_tools = tuple(
                str(item.get("tool", "")) for item in raw if isinstance(item, dict)
            )
            failures = list(route_failures)
            if live.mode != "reply":
                failures.append(f"live mode expected reply, got {live.mode}")
            if not live.reply_text.strip():
                failures.append("live reply text was empty")
            if raw:
                failures.append(
                    f"expected reply mode without tool calls, got {len(raw)} steps"
                )
            if case.expected.tools:
                failures.append(f"tools expected {case.expected.tools}, got []")
            if case.expected.require_confirmation:
                failures.append("confirmation expected True, got False")
            if case.expected.error is not None:
                failures.append(f"expected error {case.expected.error}, got reply")
            return CaseResult(
                case_id=case.case_id,
                category=case.category,
                passed=not failures,
                failures=tuple(failures),
                expected_tools=tuple(case.expected.tools),
                actual_tools=actual_tools,
                **live_kwargs,
            )

        raw = planner(case.instruction, case.canvas_context)
        actual_tools = tuple(
            str(item.get("tool", "")) for item in (raw or []) if isinstance(item, dict)
        )
        failures = list(route_failures)
        if not (case.reply_fixture and case.reply_fixture.strip()):
            failures.append(
                "missing reply_fixture: expected non-empty conversational reply"
            )
        if raw:
            failures.append(
                f"expected reply mode without tool calls, got {len(raw)} steps"
            )
        if case.expected.tools:
            failures.append(f"tools expected {case.expected.tools}, got []")
        if case.expected.require_confirmation:
            failures.append("confirmation expected True, got False")
        if case.expected.error is not None:
            failures.append(f"expected error {case.expected.error}, got reply")
        return CaseResult(
            case_id=case.case_id,
            category=case.category,
            passed=not failures,
            failures=tuple(failures),
            expected_tools=tuple(case.expected.tools),
            actual_tools=actual_tools,
            **live_kwargs,
        )

    if expected_mode == "unsupported" or case.expected.error is not None:
        if live is not None:
            raw = live.steps
            actual_tools = tuple(
                str(item.get("tool", "")) for item in raw if isinstance(item, dict)
            )
            failures = list(route_failures)
            if live.mode != "unsupported":
                failures.append(f"live mode expected unsupported, got {live.mode}")
            if not live.reply_text.strip():
                failures.append("live unsupported reply was empty")
            if raw:
                failures.append(
                    f"expected unsupported instruction, got {len(raw)} steps"
                )
            if case.expected.tools:
                failures.append(f"tools expected {case.expected.tools}, got []")
            if case.expected.require_confirmation:
                failures.append("confirmation expected True, got False")
            return CaseResult(
                case_id=case.case_id,
                category=case.category,
                passed=not failures,
                failures=tuple(failures),
                expected_tools=tuple(case.expected.tools),
                actual_tools=actual_tools,
                **live_kwargs,
            )

        raw = planner(case.instruction, case.canvas_context)
        actual_tools = tuple(
            str(item.get("tool", "")) for item in (raw or []) if isinstance(item, dict)
        )
        failures = list(route_failures)
        if raw is not None:
            failures.append(f"expected unsupported instruction, got {len(raw)} steps")
        if case.expected.tools:
            failures.append(f"tools expected {case.expected.tools}, got []")
        if case.expected.require_confirmation:
            failures.append("confirmation expected True, got False")
        return CaseResult(
            case_id=case.case_id,
            category=case.category,
            passed=not failures,
            failures=tuple(failures),
            expected_tools=tuple(case.expected.tools),
            actual_tools=actual_tools,
            **live_kwargs,
        )

    if live is not None:
        if live.mode != "plan":
            return CaseResult(
                case_id=case.case_id,
                category=case.category,
                passed=False,
                failures=(
                    *route_failures,
                    f"live mode expected plan, got {live.mode}",
                ),
                expected_tools=tuple(case.expected.tools),
                actual_tools=(),
                tools_matched=False,
                is_plan=True,
                **live_kwargs,
            )
        raw = live.steps
    else:
        if case.fixture is None:
            return CaseResult(
                case_id=case.case_id,
                category=case.category,
                passed=False,
                failures=(
                    *route_failures,
                    "missing fixture: no recorded planner response",
                ),
                expected_tools=tuple(case.expected.tools),
                actual_tools=(),
                is_plan=case.expected.mode == "plan",
            )
        raw = planner(case.instruction, case.canvas_context)

    if raw is None:
        return CaseResult(
            case_id=case.case_id,
            category=case.category,
            passed=False,
            failures=(*route_failures, "planner returned no steps"),
            expected_tools=tuple(case.expected.tools),
            actual_tools=(),
            is_plan=case.expected.mode == "plan",
            **live_kwargs,
        )

    steps = assemble_steps(raw)
    try:
        validated = validate_dag_plan(steps)
    except PlanValidationError as exc:
        return CaseResult(
            case_id=case.case_id,
            category=case.category,
            passed=False,
            failures=(*route_failures, f"plan validation failed: {exc}"),
            expected_tools=tuple(case.expected.tools),
            actual_tools=tuple(step.tool_name for step in steps),
            tools_matched=False,
            is_plan=case.expected.mode == "plan",
            **live_kwargs,
        )

    actual_tools = [step.tool_name for step in validated]
    branches: list[PlanExpectation] = [case.expected, *case.expected.alternatives]
    evaluated = [
        _evaluate_plan_branch(validated, branch, route_failures) for branch in branches
    ]

    passing = next((item for item in evaluated if not item.failures), None)
    if passing is not None:
        chosen = passing
        failures_out: tuple[str, ...] = ()
        tools_matched = True
        param_passed = chosen.param_passed
        param_total = chosen.param_total
        expected_tools_out = chosen.raw_tools
    else:
        matched_branch = next((item for item in evaluated if item.tools_matched), None)
        if matched_branch is not None:
            chosen = matched_branch
            failures_out = chosen.failures
            tools_matched = True
            param_passed = chosen.param_passed
            param_total = chosen.param_total
            expected_tools_out = chosen.raw_tools
        elif case.expected.alternatives:
            expected_options = [list(branch.tools) for branch in branches]
            failures_out = (
                *route_failures,
                f"tools expected one of {expected_options}, got {actual_tools}",
            )
            tools_matched = False
            param_passed = 0
            param_total = 0
            expected_tools_out = evaluated[0].raw_tools
        else:
            chosen = evaluated[0]
            failures_out = chosen.failures
            tools_matched = chosen.tools_matched
            param_passed = chosen.param_passed
            param_total = chosen.param_total
            expected_tools_out = chosen.raw_tools

    return CaseResult(
        case_id=case.case_id,
        category=case.category,
        passed=not failures_out,
        failures=failures_out,
        expected_tools=expected_tools_out,
        actual_tools=tuple(actual_tools),
        param_assertions_passed=param_passed,
        param_assertions_total=param_total,
        tools_matched=tools_matched,
        is_plan=case.expected.mode == "plan",
        **live_kwargs,
    )


class _BranchEval(NamedTuple):
    """Evaluation outcome of one candidate `PlanExpectation` branch."""

    raw_tools: tuple[str, ...]
    failures: tuple[str, ...]
    tools_matched: bool
    param_passed: int
    param_total: int


def _evaluate_plan_branch(
    validated: list[DAGStep],
    branch: PlanExpectation,
    route_failures: Sequence[str],
) -> _BranchEval:
    """Evaluate a validated plan against one candidate expectation branch.

    Args:
        validated: Validated DAG steps in execution order.
        branch: Expected tool sequence, confirmation, and constraint rules.
        route_failures: Any mode-routing failures already observed.

    Returns:
        Structured branch evaluation result.
    """
    actual_tools = [step.tool_name for step in validated]
    expected_tools = list(branch.tools)
    observed = actual_tools
    if not branch.ordered:
        observed = sorted(actual_tools)
        expected_tools = sorted(expected_tools)
    tools_matched = observed == expected_tools

    failures = list(route_failures)
    if not tools_matched:
        failures.append(f"tools expected {expected_tools}, got {actual_tools}")

    if needs_confirm(validated) != branch.require_confirmation:
        failures.append(
            "confirmation expected "
            f"{branch.require_confirmation}, got {needs_confirm(validated)}"
        )

    param_total = len(branch.param_constraints)
    param_failures = 0
    for constraint in branch.param_constraints:
        failure = _constraint_failure(constraint, validated)
        if failure is not None:
            param_failures += 1
            failures.append(failure)

    terminal = _simulate_terminal_status(validated, branch.fail_step)
    if terminal != branch.terminal_status:
        failures.append(
            f"terminal status expected {branch.terminal_status}, got {terminal}"
        )

    return _BranchEval(
        raw_tools=tuple(branch.tools),
        failures=tuple(failures),
        tools_matched=tools_matched,
        param_passed=param_total - param_failures,
        param_total=param_total,
    )


class _LiveKwargs(TypedDict, total=False):
    """Metric fields copied from a live outcome into a case result."""

    invocations: int
    latencies_ms: list[float]


def _live_kwargs(live: LiveOutcome | None) -> _LiveKwargs:
    """Return the live metric fields shared by every case result.

    Args:
        live: Optional real-model outcome.

    Returns:
        Keyword arguments for `CaseResult`.
    """
    if live is None:
        return {}
    return {
        "invocations": live.invocations,
        "latencies_ms": list(live.latencies_ms),
    }


def skipped_result(case: EvalCase, reason: str) -> CaseResult:
    """Build a skipped result for a case outside the live channel's scope.

    Args:
        case: Case definition that was not executed.
        reason: Machine-readable skip reason.

    Returns:
        Skipped case result.
    """
    return CaseResult(
        case_id=case.case_id,
        category=case.category,
        passed=False,
        status="skipped",
        skipped_reason=reason,
        failures=(),
        expected_tools=tuple(case.expected.tools),
        actual_tools=(),
    )


def fixture_planner(case: EvalCase) -> PlannerCallable:
    """Bind a case fixture as a planner callable.

    Args:
        case: Case carrying the recorded response.

    Returns:
        Planner that returns the recorded tool calls for any input.
    """

    def plan(_: str, __: str) -> list[dict[str, Any]] | None:
        return case.fixture

    return plan


class CaseResult:
    """Outcome of one evaluation case."""

    __slots__ = (
        "actual_tools",
        "case_id",
        "category",
        "expected_tools",
        "failures",
        "invocations",
        "is_plan",
        "latencies_ms",
        "param_assertions_passed",
        "param_assertions_total",
        "passed",
        "skipped_reason",
        "status",
        "tools_matched",
    )

    def __init__(
        self,
        *,
        case_id: str,
        category: str,
        passed: bool,
        failures: tuple[str, ...],
        expected_tools: tuple[str, ...],
        actual_tools: tuple[str, ...],
        status: str | None = None,
        skipped_reason: str | None = None,
        invocations: int = 0,
        latencies_ms: list[float] | None = None,
        param_assertions_passed: int = 0,
        param_assertions_total: int = 0,
        tools_matched: bool | None = None,
        is_plan: bool = False,
    ) -> None:
        """Initialize a case result.

        Args:
            case_id: Case identifier.
            category: Behavior category.
            passed: Whether every assertion held.
            failures: Human-readable failure reasons.
            expected_tools: Expected tool sequence.
            actual_tools: Observed tool sequence.
            status: Explicit `passed`, `failed`, or `skipped`; derived from
                `passed` when omitted.
            skipped_reason: Machine-readable skip reason.
            invocations: Model invocations consumed by the case.
            latencies_ms: Per-invocation latency samples in milliseconds.
            param_assertions_passed: Parameter constraints that held.
            param_assertions_total: Parameter constraints evaluated.
            tools_matched: Whether a plan case's tool sequence matched.
            is_plan: Whether the case expects a plan outcome.
        """
        self.status = (
            status if status is not None else ("passed" if passed else "failed")
        )
        self.passed = self.status == "passed"
        self.skipped_reason = skipped_reason
        self.case_id = case_id
        self.category = category
        self.failures = failures
        self.expected_tools = expected_tools
        self.actual_tools = actual_tools
        self.invocations = invocations
        self.latencies_ms = latencies_ms or []
        self.param_assertions_passed = param_assertions_passed
        self.param_assertions_total = param_assertions_total
        self.tools_matched = tools_matched
        self.is_plan = is_plan


def run_eval_set(eval_set: EvalSet) -> list[CaseResult]:
    """Execute every case in an evaluation set.

    Args:
        eval_set: Loaded evaluation set.

    Returns:
        Per-case results in set order.
    """
    return [run_case(case, fixture_planner(case)) for case in eval_set.cases]


def is_live_eligible(case: EvalCase) -> bool:
    """Return whether a case measures single-shot model behavior.

    Scripted ReAct cases assert code guardrails, so they stay offline.

    Args:
        case: Evaluation case.

    Returns:
        True when the case can run against a live model.
    """
    return not case.scripted_responses


def run_live_eval_set(
    eval_set: EvalSet,
    counter: InvocationCounter,
    *,
    plan_model: Runnable[LanguageModelInput, AIMessage] | None = None,
    clarify_model: Runnable[LanguageModelInput, AIMessage] | None = None,
    outcomes_out: dict[str, LiveOutcome] | None = None,
) -> list[CaseResult]:
    """Execute every live-eligible case against the configured models.

    Args:
        eval_set: Loaded evaluation set.
        counter: Invocation counter shared by the run.
        plan_model: Optional injected plan model for tests.
        clarify_model: Optional injected clarification model for tests.
        outcomes_out: Optional dictionary populated with captured `LiveOutcome`
            instances keyed by `case_id`.

    Returns:
        Per-case results in set order, with ineligible cases marked skipped.
        Raises `BudgetExceeded` when the invocation budget is exhausted.
    """
    from tests.eval.live import run_live_case

    results: list[CaseResult] = []
    for case in eval_set.cases:
        if not is_live_eligible(case):
            results.append(skipped_result(case, "offline-guardrail"))
            continue
        outcome = run_live_case(
            case,
            counter,
            plan_model=plan_model,
            clarify_model=clarify_model,
        )
        if outcomes_out is not None:
            outcomes_out[case.case_id] = outcome
        results.append(run_case(case, fixture_planner(case), live=outcome))
    return results
