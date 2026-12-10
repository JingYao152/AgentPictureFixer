"""Shared FastAPI dependencies for owner-scoped resources."""

from __future__ import annotations

import uuid  # ruff: ignore[typing-only-standard-library-import] - FastAPI resolves path annotations at runtime

from fastapi import Depends, status
from sqlalchemy.ext.asyncio import AsyncSession  # ruff: ignore[typing-only-third-party-import] - resolved at runtime

from app.api.auth import get_current_user
from app.core.database import get_db_session
from app.core.errors import AppError, ErrorCode
from app.models.session import EditSession
from app.models.user import User  # ruff: ignore[typing-only-first-party-import] - resolved at runtime


async def require_owned_session(
    db: AsyncSession,
    session_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    detail: str = "Session not found or access denied",
) -> EditSession:
    """Load a session only when it belongs to the given user.

    Args:
        db: Active database session.
        session_id: Target session UUID.
        user_id: Authenticated owner UUID.
        detail: Error detail returned when the session is unavailable.

    Returns:
        The owned session.

    Raises:
        AppError: The session is missing or owned by another user.
    """
    session = await db.get(EditSession, session_id)
    if session is None or session.user_id != user_id:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.SESSION_NOT_FOUND,
            detail=detail,
        )
    return session


async def get_owned_session(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> EditSession:
    """Resolve the caller's session from the path or raise a 404.

    Args:
        session_id: Target session UUID.
        current_user: Authenticated user.
        db: Active database session.

    Returns:
        The owned session.
    """
    return await require_owned_session(db, session_id, current_user.id)
