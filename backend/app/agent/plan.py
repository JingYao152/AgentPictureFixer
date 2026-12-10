"""Pure plan assembly and readiness helpers shared by planning and execution."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from app.schemas.plan import DAGStep, PlanStatus
from app.tools import tool_registry

if TYPE_CHECKING:
    from collections.abc import Sequence

_OPEN_STATUSES = {"pending", "waiting", "queued", "running"}


def _resolve_description(tool_name: str, raw_description: object) -> str | None:
    """Return a non-empty step description, falling back to ToolSpec.description.

    Args:
        tool_name: Registered tool identifier.
        raw_description: Optional description supplied by the planner or caller.

    Returns:
        Trimmed description string, or None when unavailable.
    """
    if isinstance(raw_description, str):
        stripped = raw_description.strip()
        if stripped:
            return stripped
    elif raw_description:
        return str(raw_description)
    spec = tool_registry.get(tool_name)
    return spec.description if spec is not None else None


def assemble_steps(raw: Sequence[DAGStep | dict[str, Any]]) -> list[DAGStep]:
    """Normalize planner output into validated-ready DAG steps.

    Missing ids become `step_N`; missing dependencies default to the previous
    step. Multi-step plans start in `waiting` until the user confirms, while a
    single step starts in `pending` for immediate execution.

    Args:
        raw: DAGStep objects or dictionaries with `tool`/`params` keys.

    Returns:
        Assembled DAGStep list in original order.
    """
    steps: list[DAGStep] = []
    for index, item in enumerate(raw, start=1):
        if isinstance(item, DAGStep):
            step = item.model_copy(deep=True)
            if not step.step_id:
                step.step_id = f"step_{index}"
            step.description = _resolve_description(step.tool_name, step.description)
            steps.append(step)
            continue

        step_id = str(item.get("step_id") or item.get("id") or f"step_{index}")
        tool_name = str(item.get("tool_name") or item.get("tool") or "")
        params_raw = item.get("input_params")
        if params_raw is None:
            params_raw = item.get("params")
        params = (
            dict(cast("dict[str, Any]", params_raw))
            if isinstance(params_raw, dict)
            else {}
        )
        depends_raw = item.get("depends_on")
        if depends_raw is None:
            depends = [steps[-1].step_id] if steps else []
        elif isinstance(depends_raw, list):
            depends = [str(dep) for dep in cast("list[Any]", depends_raw)]
        else:
            depends = []
        description = _resolve_description(tool_name, item.get("description"))
        steps.append(
            DAGStep(
                step_id=step_id,
                tool_name=tool_name,
                input_params=params,
                depends_on=depends,
                description=description,
            )
        )

    multi_step = len(steps) > 1
    for step in steps:
        step.status = "waiting" if multi_step else "pending"
    return steps


def ready_steps(steps: list[DAGStep]) -> list[DAGStep]:
    """Return steps whose dependencies have all succeeded and are undispached.

    Args:
        steps: Plan steps in any order.

    Returns:
        Steps that can be dispatched right now.
    """
    by_id = {step.step_id: step for step in steps}
    ready: list[DAGStep] = []
    for step in steps:
        if step.status != "pending" or step.run_id:
            continue
        if all(
            dep in by_id and by_id[dep].status == "succeeded" for dep in step.depends_on
        ):
            ready.append(step)
    return ready


def settle_status(steps: list[DAGStep]) -> PlanStatus:
    """Summarize step statuses into a plan status.

    Args:
        steps: Plan steps in any order.

    Returns:
        `failed` if any step failed, otherwise the open/terminal aggregate.
    """
    statuses = [step.status for step in steps]
    if any(status == "failed" for status in statuses):
        if any(status in {"queued", "running"} for status in statuses):
            return "running"
        return "failed"
    open_statuses = [status for status in statuses if status in _OPEN_STATUSES]
    if open_statuses:
        if all(status == "waiting" for status in open_statuses):
            return "queued"
        return "running"
    if any(status == "cancelled" for status in statuses):
        return "cancelled"
    return "completed"


def cancel_remaining(steps: list[DAGStep]) -> list[DAGStep]:
    """Mark undispached pending/waiting steps as cancelled.

    Args:
        steps: Plan steps in any order.

    Returns:
        New list with mutated copies; dispatched runs are left untouched.
    """
    return [
        step.model_copy(update={"status": "cancelled"})
        if step.status in {"pending", "waiting"}
        else step
        for step in steps
    ]


def needs_confirm(steps: list[DAGStep]) -> bool:
    """Whether the plan must pause for human confirmation.

    Args:
        steps: Plan steps in any order.

    Returns:
        True for plans with two or more steps.
    """
    return len(steps) > 1
