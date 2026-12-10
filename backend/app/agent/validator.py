"""DAG plan validation, cycle detection, and topological sequencing."""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING

from app.tools.registry import tool_registry

if TYPE_CHECKING:
    from app.schemas.plan import DAGStep

MAX_PLAN_STEPS = 8
_SELECTION_CONSUMING_TOOLS = frozenset({"erase_selection", "replace_selection"})


class PlanValidationError(ValueError):
    """Raised when a DAG plan violates structure, parameters, or acyclic constraints."""


def validate_dag_plan(
    steps: list[DAGStep],
    *,
    has_active_selection: bool = False,
    layer_ids: set[str] | None = None,
) -> list[DAGStep]:
    """Validate DAG plan constraints, parameters, and topological order.

    Checks:
        1. Non-empty plan and step count <= 8.
        2. Unique step identifiers.
        3. All tools exist in ToolRegistry.
        4. Tool input parameters pass Pydantic schema validation.
        5. All dependency references exist.
        6. Acyclic dependency graph (Kahn's algorithm).
        7. Selection-consuming tools have a mask, active selection, or
           upstream `select_region_by_prompt` dependency.
        8. Reference layer ids exist in the current document when known.

    Args:
        steps: List of DAGStep nodes to validate.
        has_active_selection: Whether the session currently has an active
            committed selection available for mask-consuming steps.
        layer_ids: Current document layer ids; unknown references are rejected
            only when this set is provided.

    Returns:
        Topologically sorted list of validated DAGStep nodes.

    Raises:
        PlanValidationError: If any constraint is violated.
    """
    if not steps:
        raise PlanValidationError("Execution plan must contain at least 1 step")

    if len(steps) > MAX_PLAN_STEPS:
        raise PlanValidationError(
            f"Execution plan exceeds maximum limit of {MAX_PLAN_STEPS} steps "
            f"(received {len(steps)})"
        )

    step_map: dict[str, DAGStep] = {}
    for step in steps:
        if step.step_id in step_map:
            raise PlanValidationError(
                f"Duplicate step identifier detected: '{step.step_id}'"
            )
        step_map[step.step_id] = step

    # 1. Tool presence & parameter schema validation
    for step in steps:
        spec = tool_registry.get(step.tool_name)
        if spec is None:
            raise PlanValidationError(
                f"Tool '{step.tool_name}' in step '{step.step_id}' is not "
                f"registered in ToolRegistry"
            )

        try:
            validated = spec.validate_params(step.input_params)
        except Exception as exc:
            raise PlanValidationError(
                f"Parameter validation failed for tool '{step.tool_name}' "
                f"in step '{step.step_id}': {exc}"
            ) from exc

        raw_references = getattr(validated, "reference_layer_ids", None)
        if layer_ids is not None and raw_references:
            for reference_id in raw_references:
                if reference_id not in layer_ids:
                    raise PlanValidationError(
                        f"Step '{step.step_id}' references unknown layer "
                        f"'{reference_id}'"
                    )

    # 2. Dependency reference integrity
    for step in steps:
        for dep_id in step.depends_on:
            if dep_id not in step_map:
                raise PlanValidationError(
                    f"Step '{step.step_id}' depends on non-existent step '{dep_id}'"
                )
            if dep_id == step.step_id:
                raise PlanValidationError(
                    f"Step '{step.step_id}' cannot depend on itself"
                )

    # 3. Topological sorting & Cycle Detection via Kahn's algorithm
    in_degree: dict[str, int] = {s.step_id: len(s.depends_on) for s in steps}
    dependents: dict[str, list[str]] = {s.step_id: [] for s in steps}

    for step in steps:
        for dep_id in step.depends_on:
            dependents[dep_id].append(step.step_id)

    queue = deque([sid for sid, deg in in_degree.items() if deg == 0])
    sorted_step_ids: list[str] = []

    while queue:
        current_id = queue.popleft()
        sorted_step_ids.append(current_id)

        for dependent_id in dependents[current_id]:
            in_degree[dependent_id] -= 1
            if in_degree[dependent_id] == 0:
                queue.append(dependent_id)

    if len(sorted_step_ids) != len(steps):
        raise PlanValidationError(
            "Cyclic dependency detected: The execution plan contains a cycle "
            "and cannot be scheduled"
        )

    # Return steps in topological execution order
    sorted_steps = [step_map[sid] for sid in sorted_step_ids]

    # 4. Context-aware selection precondition check
    has_upstream_selection: dict[str, bool] = {}
    for step in sorted_steps:
        has_upstream = any(
            step_map[dep_id].tool_name == "select_region_by_prompt"
            or has_upstream_selection[dep_id]
            for dep_id in step.depends_on
        )
        has_upstream_selection[step.step_id] = has_upstream
        if (
            step.tool_name in _SELECTION_CONSUMING_TOOLS
            and not step.input_params.get("mask_asset_id")
            and not has_active_selection
            and not has_upstream
        ):
            raise PlanValidationError(
                f"Tool '{step.tool_name}' in step '{step.step_id}' requires an "
                "active selection, explicit mask_asset_id, or upstream "
                "select_region_by_prompt step"
            )

    return sorted_steps
