"""Selection commit, read, undo, and redo endpoints."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import TYPE_CHECKING
import uuid

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.assets import open_short_db_session, read_upload_spooled
from app.api.auth import get_current_user
from app.api.deps import require_owned_session
from app.core.database import get_db_session
from app.core.errors import AppError, ErrorCode
from app.models.asset import Asset
from app.models.revision import Revision
from app.models.user import User
from app.schemas.errors import ERROR_RESPONSES
from app.schemas.layer_doc import LayerDocument
from app.services.image_svc import inspect_image_bytes, normalize_mask_bytes
from app.services.queue_svc import get_cache_redis_client
from app.services.selection_svc import SelectionService, SelectionState
from app.services.storage_svc import storage_service

if TYPE_CHECKING:
    from app.models.session import EditSession

router = APIRouter(prefix="/sessions", tags=["Selection"], responses=ERROR_RESPONSES)

MAX_MASK_SIZE = 20 * 1024 * 1024


class SelectionResponse(BaseModel):
    """Active selection mask and its committed history."""

    model_config = ConfigDict(extra="forbid")

    mask_asset_id: uuid.UUID | None = Field(
        default=None, description="Active mask asset UUID"
    )
    history: list[uuid.UUID] = Field(
        default_factory=list, description="Committed mask asset versions"
    )
    index: int = Field(default=-1, description="Current position in the history")
    can_undo: bool = Field(default=False, description="Whether an older version exists")
    can_redo: bool = Field(default=False, description="Whether a newer version exists")
    simulated: bool = Field(
        default=False, description="Whether the active mask came from the mock provider"
    )


def get_selection_service() -> SelectionService:
    """Build the selection service from the shared Cache Redis client.

    Returns:
        Selection service bound to the Cache Redis connection.
    """
    return SelectionService(get_cache_redis_client())


async def _load_active_revision(
    db: AsyncSession,
    session_id: uuid.UUID,
    user_id: uuid.UUID,
) -> tuple[EditSession, Revision]:
    """Load the caller's session and its active revision.

    Args:
        db: Database session.
        session_id: Target session UUID.
        user_id: Authenticated user UUID.

    Returns:
        The owned session and its current revision.

    Raises:
        AppError: If the session is missing, not owned, or has no revision.
    """
    session = await require_owned_session(db, session_id, user_id)
    if not session.current_revision_id:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.SESSION_NO_ACTIVE_REVISION,
            detail="Session has no active revision document",
        )
    revision = await db.get(Revision, session.current_revision_id)
    if revision is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.SESSION_REVISION_MISSING,
            detail="Active revision document not found",
        )
    return session, revision


def _to_response(state: SelectionState) -> SelectionResponse:
    """Convert a stored selection state to the API response.

    Args:
        state: Stored selection state.

    Returns:
        Serializable selection response.
    """
    return SelectionResponse(
        mask_asset_id=state.mask_asset_id,
        history=state.history,
        index=state.index,
        can_undo=state.can_undo,
        can_redo=state.can_redo,
        simulated=state.simulated,
    )


async def _persist_mask_asset(
    request: Request,
    *,
    session_id: uuid.UUID,
    user_id: uuid.UUID,
    canvas_width: int,
    canvas_height: int,
    file: UploadFile,
) -> uuid.UUID:
    """Validate, normalize, store, and record a PNG mask upload outside long DB tx.

    Args:
        request: Incoming FastAPI request for opening a short DB commit session.
        session_id: Target session UUID.
        user_id: Authenticated owner UUID.
        canvas_width: Active canvas width in pixels.
        canvas_height: Active canvas height in pixels.
        file: Uploaded PNG mask file.

    Returns:
        Newly created mask Asset UUID.

    Raises:
        AppError: If the uploaded file is unsupported, oversized (413), or corrupt.
    """
    if file.content_type != "image/png":
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.UPLOAD_UNSUPPORTED_TYPE,
            detail="Selection masks must be PNG images",
            params={"content_type": file.content_type or ""},
        )

    data = await read_upload_spooled(
        file,
        max_bytes=MAX_MASK_SIZE,
        too_large_detail="Selection mask exceeds the 20MB limit",
    )

    try:
        mask_bytes = await asyncio.to_thread(
            normalize_mask_bytes, data, canvas_width, canvas_height
        )
        meta, blurhash = await asyncio.to_thread(inspect_image_bytes, mask_bytes)
    except Exception as exc:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.UPLOAD_INVALID_IMAGE,
            detail="Invalid selection mask image",
        ) from exc

    mask_id = uuid.uuid4()
    storage_key = f"sessions/{session_id}/masks/{mask_id}.png"
    await storage_service.save_file_bytes(storage_key, mask_bytes, "image/png")

    try:
        async with open_short_db_session(request) as db:
            db.add(
                Asset(
                    id=mask_id,
                    user_id=user_id,
                    storage_key=storage_key,
                    mime_type="image/png",
                    width=meta.width,
                    height=meta.height,
                    file_size=len(mask_bytes),
                    has_alpha=meta.has_alpha,
                    blurhash=blurhash,
                )
            )
            await db.commit()
    except BaseException:
        with suppress(Exception):
            await storage_service.delete_file(storage_key)
        raise

    return mask_id


@router.post(
    "/{session_id}/selection",
    response_model=SelectionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Commit a painted mask as the active selection",
)
async def commit_selection(
    session_id: uuid.UUID,
    request: Request,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    selection: SelectionService = Depends(get_selection_service),
) -> SelectionResponse:
    """Store a mask PNG as an Asset and append it to the selection history.

    Args:
        session_id: Target session UUID.
        request: Incoming FastAPI request.
        file: Multipart mask PNG.
        current_user: Authenticated user.
        selection: Selection state service.

    Returns:
        Updated selection state.
    """
    async with open_short_db_session(request) as db:
        session, revision = await _load_active_revision(db, session_id, current_user.id)
        doc = LayerDocument.model_validate(revision.document)
        session_uuid = session.id
        revision_uuid = revision.id
        canvas_width = doc.canvas_width
        canvas_height = doc.canvas_height

    mask_id = await _persist_mask_asset(
        request,
        session_id=session_uuid,
        user_id=current_user.id,
        canvas_width=canvas_width,
        canvas_height=canvas_height,
        file=file,
    )
    state = await selection.commit(session_uuid, revision_uuid, mask_id)
    return _to_response(state)


@router.post(
    "/{session_id}/selection/refine",
    response_model=SelectionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Refine an existing selection mask with brush edits",
)
async def refine_selection(
    session_id: uuid.UUID,
    request: Request,
    file: UploadFile = File(...),
    base_mask_asset_id: uuid.UUID | None = Form(default=None),
    current_user: User = Depends(get_current_user),
    selection: SelectionService = Depends(get_selection_service),
) -> SelectionResponse:
    """Store a brush-refined mask PNG and push it onto the selection history.

    Args:
        session_id: Target session UUID.
        request: Incoming FastAPI request.
        file: Multipart refined mask PNG.
        base_mask_asset_id: Optional SAM2 or prior mask asset UUID that was refined.
        current_user: Authenticated user.
        selection: Selection state service.

    Returns:
        Updated selection state with undo pointing back to the prior mask.

    Raises:
        AppError: If the base mask is not owned or the refined mask is invalid.
    """
    async with open_short_db_session(request) as db:
        session, revision = await _load_active_revision(db, session_id, current_user.id)
        if base_mask_asset_id is not None:
            base_asset = await db.get(Asset, base_mask_asset_id)
            if base_asset is None or base_asset.user_id != current_user.id:
                raise AppError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    error_code=ErrorCode.ASSET_NOT_FOUND,
                    detail="Base mask asset not found",
                )
        doc = LayerDocument.model_validate(revision.document)
        session_uuid = session.id
        revision_uuid = revision.id
        canvas_width = doc.canvas_width
        canvas_height = doc.canvas_height

    mask_id = await _persist_mask_asset(
        request,
        session_id=session_uuid,
        user_id=current_user.id,
        canvas_width=canvas_width,
        canvas_height=canvas_height,
        file=file,
    )
    state = await selection.commit(session_uuid, revision_uuid, mask_id)
    return _to_response(state)


@router.get(
    "/{session_id}/selection",
    response_model=SelectionResponse,
    summary="Read the active selection for the current revision",
)
async def read_selection(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    selection: SelectionService = Depends(get_selection_service),
) -> SelectionResponse:
    """Return the active mask and its history for the current revision.

    Args:
        session_id: Target session UUID.
        current_user: Authenticated user.
        db: Database session.
        selection: Selection state service.

    Returns:
        Active selection state, empty when none was committed.
    """
    session, revision = await _load_active_revision(db, session_id, current_user.id)
    state = await selection.get(session.id, revision.id)
    return _to_response(state)


@router.post(
    "/{session_id}/selection/undo",
    response_model=SelectionResponse,
    summary="Restore the previous committed selection",
)
async def undo_selection(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    selection: SelectionService = Depends(get_selection_service),
) -> SelectionResponse:
    """Move the selection pointer one committed version back.

    Args:
        session_id: Target session UUID.
        current_user: Authenticated user.
        db: Database session.
        selection: Selection state service.

    Returns:
        Updated selection state.
    """
    session, revision = await _load_active_revision(db, session_id, current_user.id)
    state = await selection.undo(session.id, revision.id)
    return _to_response(state)


@router.post(
    "/{session_id}/selection/redo",
    response_model=SelectionResponse,
    summary="Restore the next committed selection",
)
async def redo_selection(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    selection: SelectionService = Depends(get_selection_service),
) -> SelectionResponse:
    """Move the selection pointer one committed version forward.

    Args:
        session_id: Target session UUID.
        current_user: Authenticated user.
        db: Database session.
        selection: Selection state service.

    Returns:
        Updated selection state.
    """
    session, revision = await _load_active_revision(db, session_id, current_user.id)
    state = await selection.redo(session.id, revision.id)
    return _to_response(state)


@router.delete(
    "/{session_id}/selection",
    response_model=SelectionResponse,
    summary="Clear the active selection for the current revision",
)
async def clear_selection(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
    selection: SelectionService = Depends(get_selection_service),
) -> SelectionResponse:
    """Reset the active selection mask for the current revision to empty.

    Args:
        session_id: Target session UUID.
        current_user: Authenticated user.
        db: Database session.
        selection: Selection state service.

    Returns:
        Empty selection state with ``mask_asset_id=None``.
    """
    session, revision = await _load_active_revision(db, session_id, current_user.id)
    state = await selection.clear(session.id, revision.id)
    return _to_response(state)
