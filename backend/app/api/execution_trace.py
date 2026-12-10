"""Read-only execution trace endpoints for plans and tool runs."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_owned_session
from app.core.database import get_db_session
from app.core.errors import AppError, ErrorCode
from app.models.plan import ExecutionPlan
from app.models.session import EditSession
from app.schemas.errors import ERROR_RESPONSES
from app.schemas.execution_trace import ExecutionTraceResponse
from app.services.execution_trace_svc import get_plan_trace, get_run_trace

router = APIRouter(
    prefix="/sessions", tags=["Execution Trace"], responses=ERROR_RESPONSES
)


@router.get(
    "/{session_id}/runs/{run_id}/trace",
    response_model=ExecutionTraceResponse,
    summary="Read the execution trace of one asynchronous tool run",
)
async def read_run_trace(
    session_id: uuid.UUID,
    run_id: uuid.UUID,
    session: EditSession = Depends(get_owned_session),
    db: AsyncSession = Depends(get_db_session),
) -> ExecutionTraceResponse:
    """Return attempt, timing, and cost detail for one tool run.

    Args:
        session_id: Target session UUID (authorization anchor).
        run_id: Target tool run UUID.
        session: Ordered session resolved from the path.
        db: Active database session.

    Returns:
        Execution trace for the run, with `recorded=false` for legacy runs.

    Raises:
        AppError: If the run is missing or belongs to another session.
    """
    del session_id
    trace = await get_run_trace(db, session, run_id)
    if trace is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.JOB_NOT_FOUND,
            detail="Tool run not found or access denied",
        )
    return trace


@router.get(
    "/{session_id}/plans/{plan_id}/trace",
    response_model=ExecutionTraceResponse,
    summary="Read the aggregated execution trace of one plan",
)
async def read_plan_trace(
    session_id: uuid.UUID,
    plan_id: uuid.UUID,
    session: EditSession = Depends(get_owned_session),
    db: AsyncSession = Depends(get_db_session),
) -> ExecutionTraceResponse:
    """Return step, attempt, timing, and cost detail for one plan.

    Args:
        session_id: Target session UUID (authorization anchor).
        plan_id: Target plan UUID.
        session: Ordered session resolved from the path.
        db: Active database session.

    Returns:
        Aggregated execution trace in plan step order.

    Raises:
        AppError: If the plan is missing or belongs to another session.
    """
    del session_id
    result = await db.execute(
        select(ExecutionPlan).where(
            ExecutionPlan.id == plan_id,
            ExecutionPlan.session_id == session.id,
        )
    )
    plan = result.scalar_one_or_none()
    if plan is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.PLAN_NOT_FOUND,
            detail="Execution plan not found or access denied",
        )
    return await get_plan_trace(db, session, plan)
