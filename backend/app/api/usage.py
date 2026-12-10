"""User-scoped usage, quota, and estimated cost dashboard API endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.core.database import get_db_session
from app.core.errors import AppError, ErrorCode
from app.models.user import User
from app.schemas.errors import ERROR_RESPONSES
from app.schemas.usage import UsageSummaryResponse
from app.services.usage_svc import get_user_usage_summary

router = APIRouter(prefix="/usage", tags=["Usage"], responses=ERROR_RESPONSES)

_ALLOWED_WINDOWS = frozenset({7, 30, 90})


@router.get(
    "/summary",
    response_model=UsageSummaryResponse,
    summary="Get authenticated user's usage, quota, and estimated cost summary",
)
async def read_usage_summary(
    days: int = Query(
        default=30, description="Lookback window in days (7, 30, or 90)"
    ),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> UsageSummaryResponse:
    """Return aggregated AI run volume, estimated cost, and quota metrics.

    Args:
        days: Lookback window in calendar days (`7`, `30`, or `90`).
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        User-scoped usage and cost summary.

    Raises:
        AppError: If `days` is not one of `7`, `30`, or `90`.
    """
    if days not in _ALLOWED_WINDOWS:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            error_code=ErrorCode.REQUEST_VALIDATION_FAILED,
            detail="days must be one of 7, 30, or 90",
            params={"allowed": sorted(_ALLOWED_WINDOWS)},
        )
    return await get_user_usage_summary(db, current_user.id, days=days)
