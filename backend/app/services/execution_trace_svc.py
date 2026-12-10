"""Read-only execution trace assembly for runs and plans."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from app.models.tool_run import ToolRun
from app.schemas.execution_trace import (
    ExecutionTraceResponse,
    ProviderAttemptView,
    StepTraceView,
)
from app.schemas.plan import DAGStep

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models.plan import ExecutionPlan
    from app.models.session import EditSession


def _step_from_trace(trace: dict[str, Any]) -> StepTraceView:
    """Build one step view from a persisted worker trace.

    Args:
        trace: Trace dictionary stored under `ToolRun.result_data`.

    Returns:
        Step trace carrying attempts, timing, cost, and provenance.
    """
    raw_attempts = trace.get("attempts")
    attempts = (
        [ProviderAttemptView.model_validate(item) for item in raw_attempts]
        if isinstance(raw_attempts, list)
        else []
    )
    raw_sources = trace.get("sources")
    sources = (
        [str(item) for item in raw_sources] if isinstance(raw_sources, list) else []
    )
    raw_duration = trace.get("duration_ms")
    return StepTraceView(
        tool_name=str(trace.get("tool_name") or ""),
        tool_run_id=(
            str(trace["tool_run_id"]) if trace.get("tool_run_id") is not None else None
        ),
        status="succeeded",
        started_at=trace.get("started_at"),
        finished_at=trace.get("finished_at"),
        duration_ms=int(raw_duration) if isinstance(raw_duration, int) else None,
        cost=float(trace.get("cost") or 0.0),
        source=str(trace["source"]) if trace.get("source") else None,
        sources=sources,
        fallback_reason=(
            str(trace["fallback_reason"]) if trace.get("fallback_reason") else None
        ),
        attempts=attempts,
        attempts_truncated=bool(trace.get("attempts_truncated")),
    )


def _trace_of(run: ToolRun) -> dict[str, Any] | None:
    """Return the persisted trace dictionary for a run when present.

    Args:
        run: Persisted tool run.

    Returns:
        Trace dictionary, or None for runs created before tracing existed.
    """
    result_data = run.result_data or {}
    trace = result_data.get("trace")
    return trace if isinstance(trace, dict) else None


def _merge_step(step: DAGStep, run: ToolRun | None) -> StepTraceView:
    """Merge a plan step with its persisted run trace.

    Args:
        step: Plan step definition and status.
        run: Asynchronous run dispatched for the step, when available.

    Returns:
        Step trace preferring run-level detail and falling back to plan timing.
    """
    if run is None:
        return StepTraceView(
            step_id=step.step_id,
            tool_name=step.tool_name,
            status=step.status,
            started_at=step.started_at,
            finished_at=step.finished_at,
            duration_ms=step.duration_ms,
            error_message=step.error_message,
        )

    trace = _trace_of(run)
    if trace is None:
        return StepTraceView(
            step_id=step.step_id,
            tool_name=step.tool_name,
            tool_run_id=str(run.id),
            status=run.status,
            started_at=run.started_at,
            finished_at=run.finished_at,
            duration_ms=(
                int((run.finished_at - run.started_at).total_seconds() * 1000)
                if run.started_at and run.finished_at
                else None
            ),
            error_message=run.error_message,
        )

    view = _step_from_trace(trace)
    return view.model_copy(
        update={
            "step_id": step.step_id,
            "tool_run_id": str(run.id),
            "status": run.status,
            "error_message": run.error_message or step.error_message,
        }
    )


def _total_duration(steps: list[StepTraceView], created_at: datetime) -> int | None:
    """Compute wall-clock duration from step timestamps.

    Args:
        steps: Step traces in plan order.
        created_at: Plan creation time used when no step started yet.

    Returns:
        Duration in milliseconds, or None when no timing evidence exists.
    """
    starts = [step.started_at for step in steps if step.started_at is not None]
    ends = [step.finished_at for step in steps if step.finished_at is not None]
    if not starts and not ends:
        return None
    start = min(starts) if starts else created_at
    end = max(ends) if ends else datetime.now(UTC)
    return max(0, int((end - start).total_seconds() * 1000))


async def get_run_trace(
    db: AsyncSession,
    session: EditSession,
    run_id: uuid.UUID,
) -> ExecutionTraceResponse | None:
    """Load the trace for one asynchronous run owned by the session.

    Args:
        db: Database session.
        session: Session already authorized for the caller.
        run_id: Target tool run identifier.

    Returns:
        Trace response, or None when the run is missing or belongs elsewhere.
    """
    run = await db.get(ToolRun, run_id)
    if run is None or run.session_id != session.id:
        return None

    trace = _trace_of(run)
    if trace is None:
        return ExecutionTraceResponse(
            recorded=False,
            session_id=session.id,
            status=run.status,
            steps=[],
        )

    view = _step_from_trace(trace).model_copy(
        update={
            "tool_run_id": str(run.id),
            "status": run.status,
            "error_message": run.error_message,
        }
    )
    return ExecutionTraceResponse(
        recorded=True,
        session_id=session.id,
        status=run.status,
        duration_ms=view.duration_ms,
        total_cost=view.cost,
        steps=[view],
    )


async def get_plan_trace(
    db: AsyncSession,
    session: EditSession,
    plan: ExecutionPlan,
) -> ExecutionTraceResponse:
    """Load and aggregate the trace for one execution plan.

    Args:
        db: Database session.
        session: Session already authorized for the caller.
        plan: Plan whose steps and runs should be aggregated.

    Returns:
        Trace response in plan step order.
    """
    result = await db.execute(select(ToolRun).where(ToolRun.plan_id == plan.id))
    runs_by_id = {str(run.id): run for run in result.scalars().all()}

    steps: list[StepTraceView] = []
    for raw_step in plan.dag_steps or []:
        step = DAGStep.model_validate(raw_step)
        run = runs_by_id.get(step.run_id) if step.run_id else None
        steps.append(_merge_step(step, run))

    recorded = any(
        step.attempts or step.started_at is not None or step.tool_run_id is not None
        for step in steps
    )
    return ExecutionTraceResponse(
        recorded=recorded,
        session_id=session.id,
        plan_id=plan.id,
        status=plan.status,
        duration_ms=_total_duration(steps, plan.created_at),
        total_cost=sum(step.cost for step in steps),
        steps=steps,
    )
