"""Execution trace assembly and authorization behavior."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock
import uuid

import pytest

from app.models.plan import ExecutionPlan
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.schemas.plan import DAGStep
from app.services.execution_trace_svc import (
    _merge_step,
    _step_from_trace,
    get_plan_trace,
    get_run_trace,
)


def _session() -> EditSession:
    """Build a minimal session for service calls.

    Returns:
        Unsaved session instance.
    """
    return EditSession(id=uuid.uuid4(), user_id=uuid.uuid4(), title="trace")


def _trace_payload(started: datetime, **overrides: object) -> dict[str, Any]:
    """Build a persisted trace dictionary.

    Args:
        started: Trace start timestamp.
        **overrides: Fields to override on the default payload.

    Returns:
        Trace dictionary shaped like the worker output.
    """
    payload: dict[str, Any] = {
        "tool_run_id": str(uuid.uuid4()),
        "tool_name": "remove_background",
        "started_at": started.isoformat(),
        "finished_at": (started + timedelta(seconds=2)).isoformat(),
        "duration_ms": 2000,
        "cost": 0.08,
        "source": "cloud:fal/birefnet",
        "sources": ["cloud:fal/birefnet"],
        "fallback_reason": None,
        "attempts": [
            {
                "task": "remove_background",
                "provider": "fal",
                "model": "birefnet",
                "ordinal": 1,
                "outcome": "succeeded",
                "duration_ms": 2000,
                "used": True,
            }
        ],
        "attempts_truncated": False,
    }
    payload.update(overrides)
    return payload


def test_step_from_trace_parses_attempts() -> None:
    """A persisted trace becomes a typed step view."""
    started = datetime.now(UTC)

    view = _step_from_trace(_trace_payload(started))

    assert view.tool_name == "remove_background"
    assert view.duration_ms == 2000
    assert view.cost == pytest.approx(0.08)
    assert view.sources == ["cloud:fal/birefnet"]
    assert len(view.attempts) == 1
    assert view.attempts[0].outcome == "succeeded"
    assert view.attempts[0].used is True


def test_merge_step_without_run_uses_plan_timing() -> None:
    """A synchronous step falls back to plan timestamps and zero cost."""
    started = datetime.now(UTC)
    step = DAGStep(
        step_id="a",
        tool_name="crop_canvas",
        status="succeeded",
        started_at=started,
        finished_at=started + timedelta(milliseconds=12),
        duration_ms=12,
    )

    view = _merge_step(step, None)

    assert view.step_id == "a"
    assert view.duration_ms == 12
    assert view.cost == pytest.approx(0.0)
    assert view.attempts == []


def test_merge_step_with_run_but_no_trace_uses_run_timing() -> None:
    """Legacy runs without a trace still expose start and finish times."""
    started = datetime.now(UTC)
    run = ToolRun(
        id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        tool_name="upscale",
        status="succeeded",
        started_at=started,
        finished_at=started + timedelta(seconds=1),
        result_data=None,
    )
    step = DAGStep(
        step_id="b", tool_name="upscale", status="succeeded", run_id=str(run.id)
    )

    view = _merge_step(step, run)

    assert view.tool_run_id == str(run.id)
    assert view.duration_ms == 1000
    assert view.attempts == []


@pytest.mark.asyncio
async def test_plan_trace_aggregates_runs_and_costs() -> None:
    """Plan aggregation merges per-run traces and sums their cost."""
    session = _session()
    started = datetime.now(UTC)
    run = ToolRun(
        id=uuid.uuid4(),
        session_id=session.id,
        tool_name="remove_background",
        status="succeeded",
        started_at=started,
        finished_at=started + timedelta(seconds=2),
        result_data={"trace": _trace_payload(started)},
    )
    plan = ExecutionPlan(
        id=uuid.uuid4(),
        session_id=session.id,
        user_prompt="cut out",
        status="completed",
        created_at=started,
        dag_steps=[
            DAGStep(
                step_id="a",
                tool_name="crop_canvas",
                status="succeeded",
                started_at=started,
                finished_at=started + timedelta(milliseconds=20),
                duration_ms=20,
            ).model_dump(mode="json"),
            DAGStep(
                step_id="b",
                tool_name="remove_background",
                status="succeeded",
                run_id=str(run.id),
            ).model_dump(mode="json"),
        ],
    )
    db = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = [run]
    db.execute.return_value = result

    trace = await get_plan_trace(db, session, plan)

    assert trace.recorded is True
    assert len(trace.steps) == 2
    assert trace.steps[0].step_id == "a"
    assert trace.steps[1].attempts[0].provider == "fal"
    assert trace.total_cost == pytest.approx(0.08)
    assert trace.duration_ms == 2000


@pytest.mark.asyncio
async def test_run_trace_rejects_foreign_session() -> None:
    """A run belonging to another session is reported as missing."""
    session = _session()
    run = ToolRun(
        id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        tool_name="upscale",
        status="succeeded",
    )
    db = AsyncMock()
    db.get.return_value = run

    assert await get_run_trace(db, session, run.id) is None


@pytest.mark.asyncio
async def test_run_trace_reports_unrecorded_legacy_run() -> None:
    """A run without a trace returns recorded=false instead of raising."""
    session = _session()
    run = ToolRun(
        id=uuid.uuid4(),
        session_id=session.id,
        tool_name="upscale",
        status="succeeded",
        result_data=None,
    )
    db = AsyncMock()
    db.get.return_value = run

    trace = await get_run_trace(db, session, run.id)

    assert trace is not None
    assert trace.recorded is False
    assert trace.steps == []
