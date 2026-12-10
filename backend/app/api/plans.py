"""Execution plan management and confirmation endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.graph import PlanInstructionUnrecognizedError
from app.api.auth import get_current_user
from app.api.deps import get_owned_session
from app.core.database import get_db_session
from app.core.errors import AppError, ErrorCode
from app.models.plan import ExecutionPlan
from app.models.session import EditSession
from app.models.user import User
from app.schemas.errors import ERROR_RESPONSES
from app.schemas.plan import (
    ConfirmPlanRequest,
    CreatePlanRequest,
    PlanResponse,
)
from app.services.plan_svc import (
    PlanNotConfirmableError,
    PlanNotRetryableError,
    PlanService,
)

router = APIRouter(prefix="/sessions", tags=["Plans"], responses=ERROR_RESPONSES)


@router.post(
    "/{session_id}/plans",
    response_model=PlanResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate and validate a DAG execution plan from prompt",
)
async def create_plan(
    session_id: uuid.UUID,
    payload: CreatePlanRequest,
    session: EditSession = Depends(get_owned_session),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> PlanResponse:
    """Decompose prompt into a validated DAG plan, pausing for multi-step confirmation.

    Args:
        session_id: Target session UUID.
        payload: Prompt text to decompose.
        session: Owned session resolved from the path.
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        Structured plan response with DAG steps and current status.

    Raises:
        AppError: If session is not found or not owned by user.
    """
    try:
        plan = await PlanService.create_plan(
            session_id=session.id,
            user_prompt=payload.prompt,
            base_revision_id=session.current_revision_id,
            db=db,
        )
    except PlanInstructionUnrecognizedError as exc:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            error_code=ErrorCode.PLAN_INSTRUCTION_UNRECOGNIZED,
            detail=str(exc),
            params={"instruction": exc.instruction},
        ) from exc

    return PlanResponse.model_validate(plan)


@router.get(
    "/{session_id}/plans",
    response_model=list[PlanResponse],
    summary="List session execution plans, newest first",
)
async def list_plans(
    session_id: uuid.UUID,
    session: EditSession = Depends(get_owned_session),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> list[PlanResponse]:
    """Return plans belonging to an accessible session.

    Returns:
        Plans ordered newest first.
    """
    result = await db.execute(
        select(ExecutionPlan)
        .where(ExecutionPlan.session_id == session_id)
        .order_by(ExecutionPlan.created_at.desc(), ExecutionPlan.id.desc())
    )
    return [PlanResponse.model_validate(plan) for plan in result.scalars().all()]


async def _get_owned_plan(
    session_id: uuid.UUID, plan_id: uuid.UUID, user: User, db: AsyncSession
) -> ExecutionPlan:
    """Find a plan only when it belongs to the authenticated user's session.

    Returns:
        The matching plan.

    Raises:
        AppError: If the plan is missing or inaccessible.
    """
    result = await db.execute(
        select(ExecutionPlan)
        .join(EditSession, ExecutionPlan.session_id == EditSession.id)
        .where(
            ExecutionPlan.id == plan_id,
            ExecutionPlan.session_id == session_id,
            EditSession.user_id == user.id,
        )
    )
    plan = result.scalar_one_or_none()
    if plan is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.PLAN_NOT_FOUND,
            detail="Execution plan not found or access denied",
        )
    return plan


@router.post(
    "/{session_id}/plans/{plan_id}/confirm",
    response_model=PlanResponse,
    summary="Authorize and execute a pending multi-step execution plan",
)
async def confirm_plan(
    session_id: uuid.UUID,
    plan_id: uuid.UUID,
    payload: ConfirmPlanRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> PlanResponse:
    """Authorize execution of a pending multi-step plan.

    Args:
        session_id: Target session UUID.
        plan_id: Target plan UUID to confirm.
        payload: Confirmation flag and optional modified steps.
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        Updated plan response reflecting execution status.

    Raises:
        AppError: If plan or session is not found or not in pending_confirm.
    """
    plan = await _get_owned_plan(session_id, plan_id, current_user, db)

    if plan.status != "pending_confirm":
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.PLAN_INVALID_STATUS,
            detail=f"Plan cannot be confirmed in status '{plan.status}'",
            params={"status": plan.status},
        )

    if not payload.confirmed:
        updated_plan = await PlanService.cancel_plan(plan, db)
    else:
        try:
            updated_plan = await PlanService.confirm_plan(plan, db)
        except PlanNotConfirmableError as exc:
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.PLAN_INVALID_STATUS,
                detail=str(exc),
                params={"status": plan.status},
            ) from exc
    return PlanResponse.model_validate(updated_plan)


@router.post(
    "/{session_id}/plans/{plan_id}/cancel",
    response_model=PlanResponse,
    summary="Cancel a pending or running execution plan",
)
async def cancel_plan(
    session_id: uuid.UUID,
    plan_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> PlanResponse:
    """Cancel a proposed or running plan.

    Args:
        session_id: Target session UUID.
        plan_id: Target plan UUID to cancel.
        current_user: Authenticated user.
        db: Database session.

    Returns:
        Cancelled plan response.

    Raises:
        AppError: If plan is not found or cannot be cancelled.
    """
    plan = await _get_owned_plan(session_id, plan_id, current_user, db)

    if plan.status not in {"pending_confirm", "queued", "running"}:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.PLAN_INVALID_STATUS,
            detail=f"Plan cannot be cancelled in status '{plan.status}'",
            params={"status": plan.status},
        )

    return PlanResponse.model_validate(await PlanService.cancel_plan(plan, db))


@router.post(
    "/{session_id}/plans/{plan_id}/retry",
    response_model=PlanResponse,
    summary="Retry the last failed step of an execution plan",
)
async def retry_plan(
    session_id: uuid.UUID,
    plan_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> PlanResponse:
    """Retry a failed plan belonging to the authenticated user.

    Returns:
        Updated plan response.

    Raises:
        AppError: If the plan is inaccessible or cannot be retried.
    """
    plan = await _get_owned_plan(session_id, plan_id, current_user, db)
    if plan.status != "failed":
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.PLAN_INVALID_STATUS,
            detail=f"Plan cannot be retried in status '{plan.status}'",
            params={"status": plan.status},
        )
    try:
        updated_plan = await PlanService.retry_plan(plan, db)
    except PlanNotRetryableError as exc:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.PLAN_INVALID_STATUS,
            detail=str(exc),
            params={"status": plan.status},
        ) from exc
    return PlanResponse.model_validate(updated_plan)
