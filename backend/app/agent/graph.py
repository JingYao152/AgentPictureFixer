"""LangGraph StateGraph planning and validation state machine."""

from __future__ import annotations

import inspect
import logging
from typing import TYPE_CHECKING, Any, NotRequired, TypedDict, cast

from langgraph.graph import END, StateGraph

from app.agent.context_window import apply_reference_layers, apply_reference_target
from app.agent.plan import assemble_steps, needs_confirm
from app.agent.planner import PlannerOutcome, plan_with_llm
from app.agent.validator import PlanValidationError, validate_dag_plan
from app.schemas.plan import DAGStep
from app.schemas.vision_observe import CanvasObservation

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

_MASK_TOOLS = frozenset({"erase_selection", "replace_selection", "inpaint"})


class PlanInstructionUnrecognizedError(ValueError):
    """The deterministic planner could not map an instruction to a tool."""

    def __init__(self, instruction: str) -> None:
        """Initialize the error with the original instruction.

        Args:
            instruction: User instruction that matched no rule.
        """
        super().__init__(f"Unrecognized edit instruction: {instruction}")
        self.instruction = instruction


# Deterministic fallback rules: keywords, tool, params, description.
DETERMINISTIC_RULES: list[tuple[tuple[str, ...], str, dict[str, Any] | None, str]] = [
    (
        ("去背景", "remove background"),
        "remove_background",
        None,
        "Remove background preserving foreground subject",
    ),
    (
        (
            "拆层",
            "拆分图层",
            "拆出文字",
            "decompose layers",
            "split layers",
        ),
        "decompose_layers",
        None,
        "Decompose image into subject and background layers",
    ),
    (
        ("水平翻转", "flip horizontal"),
        "flip_horizontal",
        None,
        "Flip layer horizontally",
    ),
    (
        ("垂直翻转", "flip vertical"),
        "flip_vertical",
        None,
        "Flip layer vertically",
    ),
    (
        ("调亮", "bright", "exposure"),
        "adjust_color",
        {"layer_id": "active_layer", "exposure": 0.3},
        "Increase exposure by +0.30",
    ),
    (
        ("暖色调", "warm", "temperature"),
        "adjust_color",
        {"layer_id": "active_layer", "temperature": 0.35},
        "Increase color temperature by +0.35",
    ),
    (
        ("旋转", "rotate"),
        "rotate_layer",
        {"layer_id": "active_layer", "angle": 90.0},
        "Rotate layer 90 degrees",
    ),
]


class PlanGraphState(TypedDict):
    """Execution state schema tracked across LangGraph nodes."""

    session_id: str
    user_prompt: str
    base_revision_id: str | None
    plan_id: str | None
    steps: list[dict[str, Any]]
    status: str
    error: str | None
    use_llm: NotRequired[bool]
    canvas_context: NotRequired[str]
    history: NotRequired[list[dict[str, Any]]]
    active_mask_id: NotRequired[str | None]
    include_selection: NotRequired[bool]
    observation: NotRequired[dict[str, Any] | None]
    outcome_mode: NotRequired[str]
    reply_text: NotRequired[str | None]
    resolved_target_layer_id: NotRequired[str | None]
    reference_layer_ids: NotRequired[list[str]]
    layer_ids: NotRequired[list[str]]


def decompose_prompt_to_steps(prompt: str) -> list[DAGStep]:
    """Decompose a natural language prompt into atomic DAGStep definitions.

    Applies the deterministic rule table and fails when no rule matches.

    Args:
        prompt: Raw user instruction string.

    Returns:
        List of generated DAGStep objects.

    Raises:
        PlanInstructionUnrecognizedError: When no deterministic rule matches.
    """
    lower = prompt.lower()
    steps: list[DAGStep] = []

    for keywords, tool_name, params, description in DETERMINISTIC_RULES:
        if not any(keyword in lower for keyword in keywords):
            continue
        step_params = dict(params or {})
        step_description = description
        if tool_name == "decompose_layers":
            include_text = any(keyword in lower for keyword in ("文字", "ocr"))
            step_params["include_text"] = include_text
            step_description = (
                "Decompose image with OCR text extraction"
                if include_text
                else description
            )
        steps.append(
            DAGStep(
                step_id=f"step_{len(steps) + 1}",
                tool_name=tool_name,
                input_params=step_params,
                depends_on=[steps[-1].step_id] if steps else [],
                description=step_description,
            )
        )

    if not steps:
        raise PlanInstructionUnrecognizedError(prompt)

    return steps


def _normalize_planner_outcome(raw: object) -> PlannerOutcome:
    """Normalize legacy or structured planner return values into PlannerOutcome.

    Args:
        raw: Return value from `plan_with_llm`.

    Returns:
        Normalized `PlannerOutcome` instance.
    """
    if isinstance(raw, PlannerOutcome):
        return raw
    if isinstance(raw, list):
        items = [
            cast("dict[str, Any]", item)
            for item in cast("list[Any]", raw)
            if isinstance(item, dict)
        ]
        if items:
            return PlannerOutcome(mode="plan", steps=items)
    return PlannerOutcome(mode="unavailable")


def _accepts_observation(fn: Callable[..., Any]) -> bool:
    """Return whether a planner callable accepts an `observation` keyword arg.

    Args:
        fn: Planner function or test stub.

    Returns:
        True when `observation` or `**kwargs` is present in the signature.
    """
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(
        param.name == "observation" or param.kind == inspect.Parameter.VAR_KEYWORD
        for param in params
    )


def _steps_with_upstream_selection(steps: list[DAGStep]) -> set[str]:
    """Return step IDs that depend directly or transitively on select_region_by_prompt.

    Args:
        steps: Assembled DAG steps in the current plan.

    Returns:
        Set of step IDs whose mask comes from an upstream selection step.
    """
    step_map = {step.step_id: step for step in steps}
    memo: dict[str, bool] = {}

    def _has_upstream(step_id: str, visiting: set[str]) -> bool:
        if step_id in memo:
            return memo[step_id]
        if step_id in visiting:
            return False
        step = step_map.get(step_id)
        if step is None:
            return False
        visiting.add(step_id)
        found = False
        for dep_id in step.depends_on:
            dep = step_map.get(dep_id)
            if dep is None:
                continue
            if dep.tool_name == "select_region_by_prompt" or _has_upstream(
                dep_id, visiting
            ):
                found = True
                break
        visiting.remove(step_id)
        memo[step_id] = found
        return found

    return {step.step_id for step in steps if _has_upstream(step.step_id, set())}


async def plan_node(state: PlanGraphState) -> dict[str, Any]:
    """LangGraph node: Decompose user prompt into DAG steps or a reply.

    Args:
        state: Current graph state.

    Returns:
        State update dictionary containing planned steps or reply outcome.
    """
    raw_reference_target = state.get("resolved_target_layer_id")
    reference_target = (
        raw_reference_target
        if isinstance(raw_reference_target, str) and raw_reference_target
        else None
    )
    raw_reference_layers = state.get("reference_layer_ids")
    reference_layers = (
        [str(item) for item in raw_reference_layers]
        if isinstance(raw_reference_layers, list)
        else []
    )

    def _bind_reference(steps: list[DAGStep]) -> list[DAGStep]:
        """Bind resolved follow-up targets and `@` mentions to plan steps.

        Args:
            steps: Assembled plan steps.

        Returns:
            The same steps with default targets and reference layers bound.
        """
        for step in steps:
            if reference_target is not None:
                apply_reference_target(
                    step.tool_name, step.input_params, reference_target
                )
            apply_reference_layers(step.tool_name, step.input_params, reference_layers)
        return steps

    raw_steps = state.get("steps")
    if raw_steps:
        # Pre-provided steps from direct API input
        steps = _bind_reference(
            assemble_steps([DAGStep.model_validate(s) for s in raw_steps])
        )
        return {
            "steps": [s.model_dump() for s in steps],
            "status": "planned",
            "outcome_mode": "plan",
            "reply_text": None,
        }

    if state.get("use_llm", False):
        raw_obs: object = state.get("observation")
        obs: CanvasObservation | None = None
        if isinstance(raw_obs, CanvasObservation):
            obs = raw_obs
        elif isinstance(raw_obs, dict):
            try:
                obs = CanvasObservation.model_validate(raw_obs)
            except Exception:
                logger.warning(
                    "Invalid canvas observation in graph state", exc_info=True
                )
                obs = None

        if _accepts_observation(plan_with_llm):
            raw_outcome: object = plan_with_llm(
                state["user_prompt"],
                state.get("canvas_context", ""),
                history=state.get("history"),
                observation=obs,
            )
        else:
            raw_outcome = plan_with_llm(
                state["user_prompt"],
                state.get("canvas_context", ""),
                history=state.get("history"),
            )
        if inspect.isawaitable(raw_outcome):
            raw_outcome = await raw_outcome
        outcome = _normalize_planner_outcome(raw_outcome)
        if outcome.mode == "plan":
            steps = _bind_reference(assemble_steps(outcome.steps))
            active_mask_id = state.get("active_mask_id")
            if state.get("include_selection", True) and active_mask_id:
                upstream_selected = _steps_with_upstream_selection(steps)
                for step in steps:
                    if (
                        step.tool_name in _MASK_TOOLS
                        and not step.input_params.get("mask_asset_id")
                        and step.step_id not in upstream_selected
                    ):
                        step.input_params["mask_asset_id"] = active_mask_id
            return {
                "steps": [s.model_dump() for s in steps],
                "status": "planned",
                "outcome_mode": "plan",
                "reply_text": None,
            }
        if outcome.mode in {"reply", "unsupported"}:
            return {
                "steps": [],
                "status": outcome.mode,
                "outcome_mode": outcome.mode,
                "reply_text": outcome.reply_text,
                "error": None,
            }

    steps = _bind_reference(
        assemble_steps(decompose_prompt_to_steps(state["user_prompt"]))
    )
    return {
        "steps": [s.model_dump() for s in steps],
        "status": "planned",
        "outcome_mode": "plan",
        "reply_text": None,
    }


def validate_node(state: PlanGraphState) -> dict[str, Any]:
    """LangGraph node: Validate tool presence, parameters, and DAG cycle freedom.

    Args:
        state: Current graph state.

    Returns:
        State update dictionary with validation status.
    """
    if state.get("status") in {"reply", "unsupported"}:
        return {
            "steps": [],
            "status": state["status"],
            "outcome_mode": state.get("outcome_mode", state["status"]),
            "reply_text": state.get("reply_text"),
            "error": None,
        }

    try:
        steps = [DAGStep.model_validate(s) for s in state["steps"]]
        raw_layer_ids = state.get("layer_ids")
        sorted_steps = validate_dag_plan(
            steps,
            has_active_selection=bool(
                state.get("include_selection", True) and state.get("active_mask_id")
            ),
            layer_ids=(
                {str(item) for item in raw_layer_ids}
                if isinstance(raw_layer_ids, list)
                else None
            ),
        )

        # Single step executes immediately without HITL pause
        multi_step = needs_confirm(sorted_steps)
        for step in sorted_steps:
            step.status = "waiting" if multi_step else "pending"
        next_status = "pending_confirm" if multi_step else "auto_execute"

        return {
            "steps": [s.model_dump() for s in sorted_steps],
            "status": next_status,
            "error": None,
        }
    except PlanValidationError as err:
        logger.warning("Plan validation error: %s", err)
        return {
            "status": "failed",
            "error": str(err),
        }


def execute_node(state: PlanGraphState) -> dict[str, Any]:
    """LangGraph node: Transition validated auto-executable plan to running.

    Args:
        state: Current graph state.

    Returns:
        State update dictionary marking status running.
    """
    _ = state
    return {"status": "running"}


def router_after_validate(state: PlanGraphState) -> str:
    """Determine next edge routing based on validation outcome.

    Args:
        state: Current graph state.

    Returns:
        Destination node name or END.
    """
    status = state.get("status")
    if status == "auto_execute":
        return "execute"
    return END


# Build and compile LangGraph StateGraph
workflow = StateGraph(PlanGraphState)
workflow.add_node("plan", plan_node)
workflow.add_node("validate", validate_node)
workflow.add_node("execute", execute_node)

workflow.set_entry_point("plan")
workflow.add_edge("plan", "validate")
workflow.add_conditional_edges(
    "validate",
    router_after_validate,
    {
        "execute": "execute",
        END: END,
    },
)
workflow.add_edge("execute", END)

plan_graph = workflow.compile()
