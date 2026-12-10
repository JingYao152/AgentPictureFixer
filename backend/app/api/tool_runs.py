"""Owner-scoped tool-run query and cancellation endpoints."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.core.database import get_db_session
from app.core.errors import AppError, ErrorCode
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.models.user import User
from app.schemas.errors import ERROR_RESPONSES
from app.schemas.tool_run import ToolRunResponse
from app.services.plan_svc import PlanService, resume_session_plans
from app.services.queue_svc import get_redis_client
from app.services.tool_run_svc import (
    TERMINAL_RUN_STATUSES,
    mark_run_cancelled,
    publish_run_cancelled,
)

router = APIRouter(prefix="/tool-runs", tags=["Tool Runs"], responses=ERROR_RESPONSES)
logger = logging.getLogger(__name__)


async def _get_owned_run(
    db: AsyncSession, run_id: uuid.UUID, user_id: uuid.UUID
) -> ToolRun:
    """Load a run only when the authenticated user owns its session.

    Args:
        db: Active database session.
        run_id: Tool run UUID.
        user_id: Authenticated user id.

    Returns:
        The owned run.

    Raises:
        AppError: The run is missing or owned by another user.
    """
    owned = await db.scalar(
        select(ToolRun.id)
        .join(EditSession, ToolRun.session_id == EditSession.id)
        .where(ToolRun.id == run_id, EditSession.user_id == user_id)
    )
    run = await db.get(ToolRun, run_id)
    if owned is None or not isinstance(run, ToolRun):
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.JOB_NOT_FOUND,
            detail="Tool run not found",
        )
    return run


@router.get(
    "/{run_id}",
    response_model=ToolRunResponse,
    summary="Get the status of one owned asynchronous tool run",
)
async def get_tool_run(
    run_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> ToolRunResponse:
    """Return status, progress, error, and result metadata for one run.

    Args:
        run_id: Tool run UUID.
        current_user: Authenticated user.
        db: Database session.

    Returns:
        Owner-visible run state.
    """
    return ToolRunResponse.model_validate(
        await _get_owned_run(db, run_id, current_user.id)
    )


@router.post(
    "/{run_id}/cancel",
    response_model=ToolRunResponse,
    summary="Cancel a queued or running tool run",
)
async def cancel_tool_run(
    run_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> ToolRunResponse:
    """Cancel a run and report the resulting server-confirmed status.

    A queued run never executes. A running run becomes cancelled immediately;
    the worker's guarded writes discard any provider result that arrives later.

    Args:
        run_id: Tool run UUID.
        current_user: Authenticated user.
        db: Database session.

    Returns:
        The run after cancellation.
    """
    run = await _get_owned_run(db, run_id, current_user.id)
    if run.status in TERMINAL_RUN_STATUSES:
        return ToolRunResponse.model_validate(run)

    # Re-read under a row lock so concurrent cancels apply exactly once.
    locked = await db.get(ToolRun, run_id, with_for_update=True, populate_existing=True)
    if isinstance(locked, ToolRun) and mark_run_cancelled(locked):
        run = locked
        await db.commit()
        await publish_run_cancelled(get_redis_client(), run)
        if run.plan_id is not None:
            await PlanService.advance_after_tool_run(db, run)
        try:
            await resume_session_plans(db, run.session_id)
        except Exception:
            logger.exception("Failed to resume plans after cancelling %s", run.id)
    else:
        await db.commit()
        if isinstance(locked, ToolRun):
            run = locked
    return ToolRunResponse.model_validate(run)
