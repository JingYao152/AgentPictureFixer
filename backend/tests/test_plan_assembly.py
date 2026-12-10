"""Unit tests for pure plan assembly, readiness and settlement helpers."""

from __future__ import annotations

from app.agent.plan import (
    assemble_steps,
    cancel_remaining,
    needs_confirm,
    ready_steps,
    settle_status,
)
from app.schemas.plan import DAGStep


def test_assemble_defaults_sequential_dependencies() -> None:
    """Missing dependencies default to the previous step; multi-step waits."""
    steps = assemble_steps(
        [
            {"tool": "remove_background", "params": {}},
            {"tool": "flip_horizontal", "params": {}},
            {"tool": "adjust_color", "params": {"layer_id": "l1", "exposure": 0.3}},
        ]
    )

    assert [step.step_id for step in steps] == ["step_1", "step_2", "step_3"]
    assert steps[0].depends_on == []
    assert steps[1].depends_on == ["step_1"]
    assert steps[2].depends_on == ["step_2"]
    assert all(step.status == "waiting" for step in steps)
    assert needs_confirm(steps)


def test_assemble_preserves_explicit_dependencies() -> None:
    """Explicit dependency lists are kept as written."""
    steps = assemble_steps(
        [
            {"tool": "flip_horizontal", "params": {}, "depends_on": []},
            {"tool": "flip_vertical", "params": {}, "depends_on": []},
            {
                "tool": "adjust_color",
                "params": {"layer_id": "l1"},
                "depends_on": ["step_1", "step_2"],
            },
        ]
    )

    assert steps[2].depends_on == ["step_1", "step_2"]


def test_assemble_single_step_is_pending() -> None:
    """A one-step plan starts as pending so it can auto-execute."""
    steps = assemble_steps([DAGStep(step_id="only", tool_name="flip_horizontal")])

    assert steps[0].status == "pending"
    assert not needs_confirm(steps)


def test_assemble_preserves_the_erase_prompt() -> None:
    """A planner-supplied removal intent survives plan assembly."""
    steps = assemble_steps(
        [
            {
                "tool": "erase_selection",
                "params": {
                    "layer_id": "l1",
                    "prompt": "去掉左侧绿衣女士",
                },
            }
        ]
    )

    assert steps[0].input_params["prompt"] == "去掉左侧绿衣女士"


def test_ready_steps_require_succeeded_dependencies() -> None:
    """Only pending, undispached steps with succeeded deps are ready."""
    steps = assemble_steps(
        [
            {"tool": "flip_horizontal", "params": {}},
            {"tool": "flip_vertical", "params": {}},
        ]
    )
    for step in steps:
        step.status = "pending"

    assert [step.step_id for step in ready_steps(steps)] == ["step_1"]

    steps[0].status = "succeeded"
    assert [step.step_id for step in ready_steps(steps)] == ["step_2"]

    steps[1].run_id = "run-1"
    assert ready_steps(steps) == []


def test_settle_status_maps_step_outcomes() -> None:
    """Plan status follows open, failed, cancelled and completed steps."""
    steps = assemble_steps(
        [
            {"tool": "flip_horizontal", "params": {}},
            {"tool": "flip_vertical", "params": {}},
        ]
    )
    assert settle_status(steps) == "queued"

    steps[0].status = "running"
    assert settle_status(steps) == "running"

    steps[0].status = "failed"
    assert settle_status(steps) == "failed"

    steps[0].status = "succeeded"
    steps[1].status = "succeeded"
    assert settle_status(steps) == "completed"

    steps[1].status = "cancelled"
    assert settle_status(steps) == "cancelled"


def test_cancel_remaining_skips_dispatched_steps() -> None:
    """Cancelling flips pending/waiting but preserves running runs."""
    steps = assemble_steps(
        [
            {"tool": "flip_horizontal", "params": {}},
            {"tool": "flip_vertical", "params": {}},
            {"tool": "adjust_color", "params": {"layer_id": "l1"}},
        ]
    )
    steps[0].status = "running"
    steps[0].run_id = "run-1"

    cancelled = cancel_remaining(steps)

    assert cancelled[0].status == "running"
    assert cancelled[1].status == "cancelled"
    assert cancelled[2].status == "cancelled"
