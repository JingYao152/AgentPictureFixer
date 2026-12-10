"""Conversational agent thread and turn endpoints."""

from __future__ import annotations

import asyncio
from typing import cast
import uuid

from fastapi import APIRouter, Depends, Header, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.graph import PlanInstructionUnrecognizedError
from app.api.auth import get_current_user
from app.api.deps import get_owned_session
from app.core.database import get_db_session
from app.core.errors import AppError, ErrorCode
from app.models.session import EditSession
from app.models.user import User
from app.schemas.agent import (
    AgentMessageResponse,
    AgentTurnResponse,
    CreateAgentTurnRequest,
)
from app.schemas.errors import ERROR_RESPONSES
from app.services.agent_svc import (
    AGENT_TURN_IN_PROGRESS_ERROR_CODE,
    AgentTurnConflictError,
    complete_idempotency_key,
    create_turn,
    list_messages,
    release_idempotency_key,
    reserve_idempotency_key,
)

router = APIRouter(prefix="/sessions", tags=["Agent"], responses=ERROR_RESPONSES)


@router.get(
    "/{session_id}/agent/messages",
    response_model=list[AgentMessageResponse],
    summary="List ordered conversational messages for an editing session",
)
async def list_agent_messages(
    session_id: uuid.UUID,
    session: EditSession = Depends(get_owned_session),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> list[AgentMessageResponse]:
    """Return all persisted conversation messages for an owned session.

    Args:
        session_id: Target session UUID.
        session: Owned session resolved from the path.
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        Messages ordered ascending by creation time with embedded plan summaries.
    """
    _ = session_id, current_user
    return await list_messages(db, session.id)


@router.post(
    "/{session_id}/agent/turns",
    response_model=AgentTurnResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit a conversational turn to the AI photo editing agent",
)
async def create_agent_turn(
    session_id: uuid.UUID,
    payload: CreateAgentTurnRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    session: EditSession = Depends(get_owned_session),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> AgentTurnResponse:
    """Process a conversational turn and persist user and assistant messages.

    Args:
        session_id: Target session UUID.
        payload: User prompt and selection inclusion flag.
        idempotency_key: Optional client-supplied `Idempotency-Key` header.
        session: Owned session resolved from the path.
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        Persisted user message, assistant reply, and optional execution plan.

    Raises:
        AppError: If the session turn lock is contended (409), an identical
            idempotent request is still in progress (409), or the planner is
            unavailable and no deterministic rule matches (422).
        asyncio.CancelledError: If the request is cancelled while awaiting
            turn execution.
    """
    _ = session_id, current_user
    reserved_key: str | None = None
    cleaned_key = idempotency_key.strip() if idempotency_key else ""
    if cleaned_key:
        try:
            reserved_key, cached_response = await reserve_idempotency_key(
                session.id, cleaned_key
            )
        except AgentTurnConflictError as exc:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                error_code=cast("ErrorCode", AGENT_TURN_IN_PROGRESS_ERROR_CODE),
                detail=exc.detail,
                params={"session_id": str(session.id)},
            ) from exc
        if cached_response is not None:
            return cached_response

    try:
        response = await create_turn(
            db,
            session=session,
            prompt=payload.prompt,
            include_selection=payload.include_selection,
            mode=payload.mode,
        )
    except AgentTurnConflictError as exc:
        await release_idempotency_key(reserved_key)
        raise AppError(
            status_code=status.HTTP_409_CONFLICT,
            error_code=cast("ErrorCode", AGENT_TURN_IN_PROGRESS_ERROR_CODE),
            detail=exc.detail,
            params={"session_id": str(session.id)},
        ) from exc
    except PlanInstructionUnrecognizedError as exc:
        await release_idempotency_key(reserved_key)
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            error_code=ErrorCode.PLAN_INSTRUCTION_UNRECOGNIZED,
            detail=str(exc),
            params={"instruction": exc.instruction},
        ) from exc
    except asyncio.CancelledError:
        await asyncio.shield(release_idempotency_key(reserved_key))
        raise
    except Exception:
        await release_idempotency_key(reserved_key)
        raise

    await complete_idempotency_key(reserved_key, response)
    return response
