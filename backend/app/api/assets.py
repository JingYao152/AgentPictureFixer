"""Asset upload, two-stage presigned URLs, and binary serving endpoints."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
import inspect
import json
import logging
import tempfile
from typing import TYPE_CHECKING, Literal, cast
import uuid

import aiofiles.os
from fastapi import (
    APIRouter,
    Depends,
    File,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

from app.api.auth import get_current_user
from app.core.config import settings
from app.core.database import async_session_factory, get_db_session
from app.core.errors import AppError, ErrorCode
from app.models.asset import Asset
from app.models.user import User
from app.schemas.errors import ERROR_RESPONSES
from app.schemas.session import AssetResponse
from app.services import queue_svc
from app.services.image_svc import inspect_image_bytes
from app.services.storage_svc import storage_service

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/assets", tags=["assets"], responses=ERROR_RESPONSES)
logger = logging.getLogger(__name__)

ALLOWED_MIME_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}
CANONICAL_LOADER_FORMATS: dict[str, tuple[str, str]] = {
    "jpegload_buffer": ("image/jpeg", "jpg"),
    "pngload_buffer": ("image/png", "png"),
    "webpload_buffer": ("image/webp", "webp"),
}
MAX_FILE_SIZE = 20 * 1024 * 1024  # 20 MB
UPLOAD_CHUNK_SIZE = 256 * 1024  # 256 KB
UPLOAD_SPOOL_MAX_MEMORY = 2 * 1024 * 1024  # 2 MB in-RAM spool before temp file
PRESIGN_UPLOAD_TTL_SECONDS = 900  # 15 minutes
PRESIGN_DOWNLOAD_TTL_SECONDS = 900  # >= 600s
UPLOAD_INTENT_KEY_PREFIX = "upload:intent:"


class AssetPresignRequest(BaseModel):
    """Request payload for issuing a presigned direct-to-storage upload URL."""

    content_type: str = Field(..., min_length=1, max_length=128)
    file_size: int = Field(..., ge=1)
    filename: str | None = Field(default=None, max_length=255)


class AssetPresignResponse(BaseModel):
    """Presigned upload URL contract returned by `POST /api/assets/presign`."""

    asset_id: uuid.UUID
    storage_key: str
    upload_url: str
    method: Literal["PUT"] = "PUT"
    headers: dict[str, str] = Field(default_factory=dict)
    expires_in: int = PRESIGN_UPLOAD_TTL_SECONDS
    fallback_direct_upload: bool = False


class AssetCompleteRequest(BaseModel):
    """Request payload confirming a client's presigned direct upload."""

    asset_id: uuid.UUID


@asynccontextmanager
async def open_short_db_session(
    request: Request,
) -> AsyncGenerator[AsyncSession]:
    """Open a short-lived DB session while honoring test `dependency_overrides`.

    Args:
        request: Incoming FastAPI request.

    Yields:
        Active `AsyncSession` scoped strictly to the short DB block.
    """
    override = request.app.dependency_overrides.get(get_db_session)
    if override is not None:
        if inspect.isasyncgenfunction(override):
            gen = override()
            try:
                db = await gen.__anext__()
                yield cast("AsyncSession", db)
            finally:
                await gen.aclose()
            return
        result = override()
        if inspect.isawaitable(result):
            result = await result
        yield cast("AsyncSession", result)
        return

    async with async_session_factory() as db:
        yield db


async def read_upload_spooled(
    file: UploadFile,
    *,
    max_bytes: int,
    chunk_size: int = UPLOAD_CHUNK_SIZE,
    spool_max_size: int = UPLOAD_SPOOL_MAX_MEMORY,
    too_large_detail: str | None = None,
) -> bytes:
    """Stream an UploadFile in 256 KB chunks into a SpooledTemporaryFile.

    Aborts immediately with HTTP `413` (`upload.too_large`) if the incoming
    stream exceeds `max_bytes`, guaranteeing temp-file cleanup on any exit path.

    Args:
        file: FastAPI `UploadFile` stream.
        max_bytes: Hard upper byte limit.
        chunk_size: Incremental read chunk size in bytes (default 256 KB).
        spool_max_size: In-memory spool threshold before spilling to disk.
        too_large_detail: Optional human-readable error message.

    Returns:
        Complete validated payload bytes.

    Raises:
        AppError: HTTP 413 (`upload.too_large`) when payload exceeds `max_bytes`.
    """
    limit_mb = max(1, max_bytes // (1024 * 1024))
    detail = (
        too_large_detail or f"File size exceeds maximum allowed limit of {limit_mb}MB."
    )
    total = 0
    with tempfile.SpooledTemporaryFile(max_size=spool_max_size) as spool:
        while True:
            chunk = await file.read(chunk_size)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise AppError(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    error_code=ErrorCode.UPLOAD_TOO_LARGE,
                    detail=detail,
                    params={"limit_mb": limit_mb},
                )
            spool.write(chunk)
        spool.seek(0)
        return spool.read()


async def _compensating_delete(storage_key: str) -> None:
    """Best-effort delete of a newly uploaded orphan object on DB failure."""
    try:
        await storage_service.delete_file(storage_key)
    except Exception:
        logger.warning(
            "Compensating delete failed for orphan storage key %s",
            storage_key,
            exc_info=True,
        )


@router.post(
    "/presign",
    response_model=AssetPresignResponse,
    status_code=status.HTTP_200_OK,
    summary="Issue a presigned PUT URL for direct client-to-storage image upload",
)
async def presign_asset_upload(
    payload: AssetPresignRequest,
    current_user: User = Depends(get_current_user),
) -> AssetPresignResponse:
    """Validate upload metadata and issue a short-lived presigned PUT URL.

    Stores a 15-minute upload intent in Cache Redis so `POST /api/assets/complete`
    can verify ownership and object metadata without proxying bytes through FastAPI.

    Args:
        payload: Content type, file size, and optional filename.
        current_user: Authenticated user.

    Returns:
        `AssetPresignResponse` containing the upload URL and signed headers.

    Raises:
        AppError: HTTP 400 on unsupported MIME type or HTTP 413 on oversized file.
    """
    content_type = payload.content_type.strip().lower()
    ext = ALLOWED_MIME_TYPES.get(content_type)
    if ext is None:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.UPLOAD_UNSUPPORTED_TYPE,
            detail=(
                f"Unsupported image type '{content_type}'. Allowed: JPEG, PNG, WebP."
            ),
            params={"content_type": content_type},
        )
    if payload.file_size > MAX_FILE_SIZE:
        raise AppError(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            error_code=ErrorCode.UPLOAD_TOO_LARGE,
            detail="File size exceeds maximum allowed limit of 20MB.",
            params={"limit_mb": MAX_FILE_SIZE // (1024 * 1024)},
        )

    asset_id = uuid.uuid4()
    storage_key = f"users/{current_user.id}/assets/{asset_id}.{ext}"
    intent_key = f"{UPLOAD_INTENT_KEY_PREFIX}{asset_id}"
    intent_payload = {
        "user_id": str(current_user.id),
        "storage_key": storage_key,
        "content_type": content_type,
        "file_size": payload.file_size,
        "filename": payload.filename,
    }

    cache_redis = queue_svc.get_cache_redis_client()
    await cache_redis.set(
        intent_key,
        json.dumps(intent_payload, separators=(",", ":")),
        ex=PRESIGN_UPLOAD_TTL_SECONDS,
    )

    if storage_service.provider == "local":
        return AssetPresignResponse(
            asset_id=asset_id,
            storage_key=storage_key,
            upload_url="/api/assets/upload",
            method="PUT",
            headers={"Content-Type": content_type},
            expires_in=PRESIGN_UPLOAD_TTL_SECONDS,
            fallback_direct_upload=True,
        )

    upload_url = await storage_service.generate_presigned_upload_url(
        storage_key,
        content_type,
        expires_in=PRESIGN_UPLOAD_TTL_SECONDS,
    )
    return AssetPresignResponse(
        asset_id=asset_id,
        storage_key=storage_key,
        upload_url=upload_url,
        method="PUT",
        headers={"Content-Type": content_type},
        expires_in=PRESIGN_UPLOAD_TTL_SECONDS,
        fallback_direct_upload=False,
    )


@router.post(
    "/complete",
    response_model=AssetResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Verify a presigned direct upload and persist the Asset record",
)
async def complete_presigned_upload(
    payload: AssetCompleteRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
) -> Asset:
    """Confirm a direct-to-storage upload, inspect metadata, and persist `Asset`.

    Executes storage verification and image inspection completely outside any DB
    transaction, then writes the `Asset` row in a single short transaction with
    compensating orphan deletion on commit failure.

    Args:
        payload: Completion payload containing the issued `asset_id`.
        request: Incoming FastAPI request.
        current_user: Authenticated user.

    Returns:
        Created `Asset` ORM entity serialized as `AssetResponse`.

    Raises:
        AppError: HTTP 404 when intent/object is missing, 413 when oversized,
            or 400 when image bytes are invalid/unsupported.
    """
    intent_key = f"{UPLOAD_INTENT_KEY_PREFIX}{payload.asset_id}"
    cache_redis = queue_svc.get_cache_redis_client()
    raw_intent = await cache_redis.get(intent_key)
    if not raw_intent:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_NOT_FOUND,
            detail="Upload intent not found or expired",
        )
    intent_str = (
        raw_intent.decode("utf-8") if isinstance(raw_intent, bytes) else str(raw_intent)
    )
    intent = json.loads(intent_str)
    if str(intent.get("user_id")) != str(current_user.id):
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_NOT_FOUND,
            detail="Upload intent not found or expired",
        )

    storage_key = str(intent["storage_key"])
    head = await storage_service.head_object(storage_key)
    if head is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_FILE_MISSING,
            detail="Uploaded asset not found in storage",
        )
    actual_size = int(head.get("content_length", 0))
    if actual_size <= 0 or actual_size > MAX_FILE_SIZE:
        await _compensating_delete(storage_key)
        raise AppError(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            error_code=ErrorCode.UPLOAD_TOO_LARGE,
            detail="File size exceeds maximum allowed limit of 20MB.",
            params={"limit_mb": MAX_FILE_SIZE // (1024 * 1024)},
        )

    try:
        data = await storage_service.read_file_bytes(storage_key)
    except FileNotFoundError as exc:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_FILE_MISSING,
            detail="Uploaded asset not found in storage",
        ) from exc

    if len(data) > MAX_FILE_SIZE:
        await _compensating_delete(storage_key)
        raise AppError(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            error_code=ErrorCode.UPLOAD_TOO_LARGE,
            detail="File size exceeds maximum allowed limit of 20MB.",
            params={"limit_mb": MAX_FILE_SIZE // (1024 * 1024)},
        )

    try:
        meta, blurhash = await asyncio.to_thread(inspect_image_bytes, data)
    except Exception as exc:
        await _compensating_delete(storage_key)
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.UPLOAD_INVALID_IMAGE,
            detail="Invalid image format or corrupt image file.",
        ) from exc

    canonical_format = CANONICAL_LOADER_FORMATS.get(meta.format_name)
    if canonical_format is None:
        await _compensating_delete(storage_key)
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.UPLOAD_UNSUPPORTED_TYPE,
            detail=(
                f"Unsupported decoded image format '{meta.format_name}'. "
                "Allowed: JPEG, PNG, WebP."
            ),
            params={"format_name": meta.format_name},
        )

    canonical_mime, _ext = canonical_format
    asset = Asset(
        id=payload.asset_id,
        user_id=current_user.id,
        storage_key=storage_key,
        mime_type=canonical_mime,
        width=meta.width,
        height=meta.height,
        file_size=len(data),
        has_alpha=meta.has_alpha,
        blurhash=blurhash,
    )

    try:
        async with open_short_db_session(request) as db:
            db.add(asset)
            await db.commit()
            await db.refresh(asset)
    except BaseException:
        await _compensating_delete(storage_key)
        raise

    with suppress(Exception):
        await cache_redis.delete(intent_key)

    return asset


@router.post(
    "/upload",
    response_model=AssetResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a local image asset (JPEG, PNG, WebP ≤ 20MB)",
)
async def upload_asset(
    request: Request,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
) -> Asset:
    """Stream-read and inspect an uploaded image outside DB, then persist in a short tx.

    Args:
        request: Incoming FastAPI request.
        file: Multipart uploaded file.
        current_user: Authenticated user.

    Returns:
        Created Asset entity model.

    Raises:
        AppError: If file type is unsupported, corrupt, or size exceeds 20MB (413).
    """
    content_type = file.content_type or ""
    if content_type not in ALLOWED_MIME_TYPES:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.UPLOAD_UNSUPPORTED_TYPE,
            detail=(
                f"Unsupported image type '{content_type}'. Allowed: JPEG, PNG, WebP."
            ),
            params={"content_type": content_type},
        )

    data = await read_upload_spooled(
        file,
        max_bytes=MAX_FILE_SIZE,
        too_large_detail="File size exceeds maximum allowed limit of 20MB.",
    )

    try:
        meta, blurhash = await asyncio.to_thread(inspect_image_bytes, data)
    except Exception as exc:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.UPLOAD_INVALID_IMAGE,
            detail="Invalid image format or corrupt image file.",
        ) from exc

    canonical_format = CANONICAL_LOADER_FORMATS.get(meta.format_name)
    if canonical_format is None:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.UPLOAD_UNSUPPORTED_TYPE,
            detail=(
                f"Unsupported decoded image format '{meta.format_name}'. "
                "Allowed: JPEG, PNG, WebP."
            ),
            params={"format_name": meta.format_name},
        )

    canonical_mime, ext = canonical_format
    asset_id = uuid.uuid4()
    storage_key = f"users/{current_user.id}/assets/{asset_id}.{ext}"

    await storage_service.save_file_bytes(storage_key, data, canonical_mime)

    asset = Asset(
        id=asset_id,
        user_id=current_user.id,
        storage_key=storage_key,
        mime_type=canonical_mime,
        width=meta.width,
        height=meta.height,
        file_size=len(data),
        has_alpha=meta.has_alpha,
        blurhash=blurhash,
    )
    try:
        async with open_short_db_session(request) as db:
            db.add(asset)
            await db.commit()
            await db.refresh(asset)
    except BaseException:
        await _compensating_delete(storage_key)
        raise

    return asset


@router.get("/{asset_id}", response_class=Response)
async def get_asset_binary(
    asset_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
) -> Response:
    """Download or redirect to stored asset image bytes without holding a DB tx.

    Ownership and ETag validation execute inside a short DB transaction that
    closes before any object storage or filesystem I/O. In cloud S3/R2 mode,
    returns `302 Found` to a short-lived presigned URL; in local mode, returns
    `X-Accel-Redirect` (when configured) or `FileResponse` streaming from disk.

    Args:
        asset_id: Asset UUID.
        request: Incoming request carrying conditional headers.
        current_user: Authenticated user.

    Returns:
        304 Not Modified, 302 RedirectResponse, X-Accel-Redirect, or FileResponse.

    Raises:
        AppError: If asset not found or access denied.
    """
    async with open_short_db_session(request) as db:
        asset = await db.get(Asset, asset_id)
        if asset is None or asset.user_id != current_user.id:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                error_code=ErrorCode.ASSET_NOT_FOUND,
                detail="Asset not found or access denied",
            )
        storage_key = asset.storage_key
        mime_type = asset.mime_type
        asset_uuid = asset.id

    etag = f'"{asset_uuid}"'
    cache_headers = {
        "Cache-Control": "private, max-age=31536000, immutable",
        "ETag": etag,
    }
    if_none_match = request.headers.get("if-none-match")
    if if_none_match is not None:
        candidates = {tag.strip() for tag in if_none_match.split(",")}
        if etag in candidates:
            return Response(
                status_code=status.HTTP_304_NOT_MODIFIED,
                headers=cache_headers,
            )

    if storage_service.provider != "local":
        presigned_url = await storage_service.generate_presigned_download_url(
            storage_key,
            expires_in=PRESIGN_DOWNLOAD_TTL_SECONDS,
        )
        return RedirectResponse(
            url=presigned_url,
            status_code=status.HTTP_302_FOUND,
            headers={
                "Cache-Control": "private, max-age=300",
                "ETag": etag,
            },
        )

    accel_prefix = (settings.local_accel_redirect_prefix or "").strip()
    if accel_prefix:
        accel_target = f"{accel_prefix.rstrip('/')}/{storage_key.lstrip('/')}"
        return Response(
            status_code=status.HTTP_200_OK,
            headers={
                **cache_headers,
                "X-Accel-Redirect": accel_target,
                "Content-Type": mime_type,
            },
        )

    local_path = storage_service._get_local_path(storage_key)
    if await aiofiles.os.path.isfile(local_path):
        return FileResponse(
            path=local_path,
            media_type=mime_type,
            headers=cache_headers,
        )

    try:
        contents = await storage_service.read_file_bytes(storage_key)
    except FileNotFoundError as exc:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_FILE_MISSING,
            detail="Asset file not found in storage",
        ) from exc

    return Response(
        content=contents,
        media_type=mime_type,
        headers=cache_headers,
    )
