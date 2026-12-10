"""Image composite rendering, commercial export presets, and batch ZIP endpoints."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import UTC, datetime
import io
import json
import logging
from typing import TYPE_CHECKING, Any, Literal
import uuid
import zipfile

import aiofiles.os
from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.assets import (
    PRESIGN_DOWNLOAD_TTL_SECONDS,
    open_short_db_session,
)
from app.api.auth import get_current_user
from app.api.deps import require_owned_session
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.asset import Asset
from app.models.provider_config import UserProviderConfig
from app.models.revision import Revision
from app.models.user import User
from app.providers.cloud_provider import CloudAPIProvider
from app.providers.mock_provider import MockVisionProvider
from app.schemas.errors import ERROR_RESPONSES
from app.schemas.export import (
    EXPORT_PRESET_MAP,
    EXPORT_PRESETS,
    BatchExportRequest,
    ExportFitMode,
    ExportFormat,
    ExportPresetCatalogResponse,
    RasterExportFormat,
    SingleExportRequest,
)
from app.schemas.layer_doc import LayerDocument, LayerNode
from app.services import queue_svc
from app.services.asset_access_svc import get_session_allowed_asset_ids
from app.services.provider_settings_svc import load_user_config
from app.services.psd_svc import export_psd
from app.services.queue_svc import QueueService
from app.services.render_svc import render_document
from app.services.storage_svc import StorageService, storage_service

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

    from app.providers.base import BaseVisionProvider

router = APIRouter(prefix="/sessions", tags=["Export"], responses=ERROR_RESPONSES)
export_presets_router = APIRouter(
    prefix="/export", tags=["Export"], responses=ERROR_RESPONSES
)
logger = logging.getLogger(__name__)

EXPORT_JOB_KEY_PREFIX = "export:job:"
EXPORT_JOB_TTL_SECONDS = 3600
EXPORT_STORAGE_CONCURRENCY = 8


async def _resolve_export_provider(
    db: AsyncSession, user_id: uuid.UUID
) -> BaseVisionProvider:
    """Resolve the vision provider for export AI upscaling (shared with MCP).

    Args:
        db: Active database session.
        user_id: Authenticated user UUID.

    Returns:
        Configured `BaseVisionProvider` instance.
    """
    if settings.vision_provider_mode == "mock":
        return MockVisionProvider(step_delay=0.0)
    user_config = await load_user_config(db, user_id)
    if isinstance(user_config, UserProviderConfig):
        return await CloudAPIProvider.for_user(db, user_id)
    return CloudAPIProvider()


class AsyncExportAcceptedResponse(BaseModel):
    """Response returned with HTTP 202 when an export job is queued on ARQ."""

    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(description="Queued async export job identifier")
    status: Literal["queued"] = Field(default="queued")
    poll_url: str = Field(description="Relative polling endpoint for job status")


class ExportJobStatusResponse(BaseModel):
    """Polling payload describing an async composite or batch ZIP export job."""

    model_config = ConfigDict(extra="ignore")

    job_id: str
    kind: str = "composite"
    status: str
    progress: int = 0
    mime_type: str | None = None
    file_size: int = 0
    download_url: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    updated_at: str | None = None


def _hex_to_rgb(hex_color: str) -> list[int]:
    """Convert `#RRGGBB` to an `[R, G, B]` integer triple.

    Args:
        hex_color: 6-digit hex color string.

    Returns:
        List of three 0-255 integer RGB channel values.
    """
    raw = hex_color.lstrip("#")
    return [int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)]


def _finalize_raster_export(
    png_bytes: bytes,
    *,
    fmt: RasterExportFormat,
    quality: int,
    target_width: int | None,
    target_height: int | None,
    fit_mode: ExportFitMode,
    background_color: str | None,
) -> bytes:
    """Resize, fit, flatten background, and encode an intermediate PNG to target format.

    Args:
        png_bytes: Rendered (and optionally AI-upscaled) PNG bytes.
        fmt: Target raster format (`png`, `jpeg`, `webp`).
        quality: Compression quality (1-100) for JPEG/WebP.
        target_width: Optional target canvas width.
        target_height: Optional target canvas height.
        fit_mode: `contain`, `cover`, or `stretch`.
        background_color: Optional `#RRGGBB` background fill color.

    Returns:
        Encoded image bytes in the requested format.
    """
    import pyvips

    img = pyvips.Image.new_from_buffer(png_bytes, "").colourspace("srgb").cast("uchar")
    if target_width is not None and target_height is not None:
        if fit_mode == "stretch":
            img = img.resize(
                target_width / max(1, img.width),
                vscale=target_height / max(1, img.height),
                kernel="lanczos3",
            )
            if img.width < target_width or img.height < target_height:
                img = img.embed(
                    0,
                    0,
                    max(img.width, target_width),
                    max(img.height, target_height),
                    extend=pyvips.enums.Extend.COPY,
                )
            if img.width != target_width or img.height != target_height:
                img = img.crop(0, 0, target_width, target_height)
        elif fit_mode == "cover":
            scale = max(
                target_width / max(1, img.width),
                target_height / max(1, img.height),
            )
            resized = img.resize(scale, kernel="lanczos3")
            if resized.width < target_width or resized.height < target_height:
                resized = resized.embed(
                    0,
                    0,
                    max(resized.width, target_width),
                    max(resized.height, target_height),
                    extend=pyvips.enums.Extend.COPY,
                )
            img = resized.smartcrop(
                target_width,
                target_height,
                interesting=pyvips.enums.Interesting.CENTRE,
            )
        else:
            # contain: fit inside target_width x target_height centered on canvas
            scale = min(
                target_width / max(1, img.width),
                target_height / max(1, img.height),
            )
            resized = img.resize(scale, kernel="lanczos3")
            if not resized.hasalpha():
                resized = resized.bandjoin(255)
            pad_x = max(0, (target_width - resized.width) // 2)
            pad_y = max(0, (target_height - resized.height) // 2)
            if background_color is not None:
                rgb = _hex_to_rgb(background_color)
                bg_vals = [*rgb, 255]
            elif fmt == "jpeg":
                bg_vals = [255, 255, 255, 255]
            else:
                bg_vals = [0, 0, 0, 0]
            canvas = (
                pyvips.Image.black(target_width, target_height)
                .new_from_image(bg_vals)
                .copy(interpretation="srgb")
                .cast("uchar")
            )
            img = canvas.composite2(
                resized,
                pyvips.enums.BlendMode.OVER,
                x=pad_x,
                y=pad_y,
            )

    if background_color is not None:
        rgb = [float(c) for c in _hex_to_rgb(background_color)]
        if img.hasalpha():
            img = img.flatten(background=rgb)
    elif fmt == "jpeg" and img.hasalpha():
        img = img.flatten(background=[255.0, 255.0, 255.0])

    if fmt == "jpeg":
        return bytes(img.write_to_buffer(".jpg", Q=quality))
    if fmt == "webp":
        return bytes(img.write_to_buffer(".webp", Q=quality))
    return bytes(img.write_to_buffer(".png"))


@export_presets_router.get(
    "/presets",
    response_model=ExportPresetCatalogResponse,
    summary="List built-in commercial e-commerce export presets",
)
async def list_export_presets(
    _: User = Depends(get_current_user),
) -> ExportPresetCatalogResponse:
    """Return all built-in commercial platform export presets.

    Returns:
        ExportPresetCatalogResponse containing built-in presets.
    """
    return ExportPresetCatalogResponse(presets=list(EXPORT_PRESETS))


async def _load_asset_keys(
    db: AsyncSession,
    asset_ids: Sequence[uuid.UUID],
    user_id: uuid.UUID,
) -> dict[uuid.UUID, str]:
    """Batch-load owned Asset storage keys in a single `IN (...)` query.

    Falls back to `db.get` only when a unit-test mock session does not return
    `Asset` entities from `db.execute(...)`.

    Args:
        db: Active short-lived database session.
        asset_ids: Candidate asset UUIDs to resolve.
        user_id: Expected owner UUID.

    Returns:
        Mapping of owned `asset_id` -> `storage_key`.
    """
    unique_ids = list(dict.fromkeys(asset_ids))
    if not unique_ids:
        return {}

    keys_by_id: dict[uuid.UUID, str] = {}
    with suppress(Exception):
        result = await db.execute(
            select(Asset).where(
                Asset.id.in_(unique_ids),
                Asset.user_id == user_id,
            )
        )
        rows = result.scalars().all()
        for row in rows:
            if isinstance(row, Asset) and row.user_id == user_id:
                keys_by_id[row.id] = row.storage_key

    if not keys_by_id:
        for asset_id in unique_ids:
            asset = await db.get(Asset, asset_id)
            if isinstance(asset, Asset) and asset.user_id == user_id:
                keys_by_id[asset_id] = asset.storage_key

    return keys_by_id


async def _fetch_asset_bytes_concurrent(
    storage: StorageService,
    keys_by_id: dict[uuid.UUID, str],
    *,
    concurrency: int = EXPORT_STORAGE_CONCURRENCY,
) -> dict[uuid.UUID, bytes]:
    """Fetch multiple storage objects concurrently outside any DB transaction.

    Args:
        storage: Storage service instance.
        keys_by_id: Mapping of `asset_id` -> `storage_key`.
        concurrency: Maximum concurrent storage reads (`Semaphore`).

    Returns:
        Mapping of `asset_id` -> raw image bytes (missing objects omitted).
    """
    if not keys_by_id:
        return {}

    semaphore = asyncio.Semaphore(max(1, concurrency))

    async def _read_one(
        asset_id: uuid.UUID, storage_key: str
    ) -> tuple[uuid.UUID, bytes | None]:
        async with semaphore:
            try:
                return asset_id, await storage.read_file_bytes(storage_key)
            except FileNotFoundError:
                logger.warning("Missing asset file for asset %s", asset_id)
                return asset_id, None

    results = await asyncio.gather(
        *(_read_one(aid, key) for aid, key in keys_by_id.items())
    )
    return {aid: data for aid, data in results if data is not None}


async def _load_asset_bytes(
    db: AsyncSession,
    storage: StorageService,
    document: LayerDocument,
    user_id: uuid.UUID,
) -> dict[uuid.UUID, bytes]:
    """Load every raster layer asset referenced by a document.

    Args:
        db: Database session.
        storage: Object storage service.
        document: Document whose layer assets should be loaded.
        user_id: Expected owner of every referenced asset.

    Returns:
        Raw asset bytes keyed by asset UUID.
    """
    needed_ids = [
        asset_id
        for layer in document.layers
        for asset_id in (layer.asset_id, layer.mask_asset_id)
        if asset_id is not None
    ]
    keys_by_id = await _load_asset_keys(db, needed_ids, user_id)
    return await _fetch_asset_bytes_concurrent(storage, keys_by_id)


async def _write_initial_export_job_status(
    *,
    job_id: str,
    kind: Literal["composite", "batch_zip"],
    user_id: uuid.UUID,
    mime_type: str,
) -> None:
    """Record an initial `queued` export job status in Cache Redis."""
    cache_redis = queue_svc.get_cache_redis_client()
    payload: dict[str, Any] = {
        "job_id": job_id,
        "kind": kind,
        "user_id": str(user_id),
        "status": "queued",
        "progress": 0,
        "storage_key": None,
        "mime_type": mime_type,
        "file_size": 0,
        "error_code": None,
        "error_message": None,
        "updated_at": datetime.now(UTC).isoformat(),
    }
    await cache_redis.set(
        f"{EXPORT_JOB_KEY_PREFIX}{job_id}",
        json.dumps(payload, separators=(",", ":")),
        ex=EXPORT_JOB_TTL_SECONDS,
    )


@export_presets_router.get(
    "/jobs/{job_id}",
    response_model=ExportJobStatusResponse,
    summary="Poll status of an asynchronous export job",
)
async def get_export_job_status(
    job_id: str,
    current_user: User = Depends(get_current_user),
) -> ExportJobStatusResponse:
    """Return the current status of a queued/running/completed async export job.

    Args:
        job_id: Async export job UUID string.
        current_user: Authenticated user.

    Returns:
        `ExportJobStatusResponse` including `download_url` once completed.

    Raises:
        AppError: HTTP 404 when the export job does not exist or belongs to
            another user.
    """
    cache_redis = queue_svc.get_cache_redis_client()
    raw = await cache_redis.get(f"{EXPORT_JOB_KEY_PREFIX}{job_id}")
    if not raw:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_NOT_FOUND,
            detail="Export job not found or expired",
        )
    raw_str = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
    data = json.loads(raw_str)
    if str(data.get("user_id")) != str(current_user.id):
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_NOT_FOUND,
            detail="Export job not found or expired",
        )
    download_url = (
        f"/api/export/jobs/{job_id}/download"
        if data.get("status") == "completed" and data.get("storage_key")
        else None
    )
    return ExportJobStatusResponse(
        job_id=str(data.get("job_id", job_id)),
        kind=str(data.get("kind", "composite")),
        status=str(data.get("status", "queued")),
        progress=int(data.get("progress", 0)),
        mime_type=data.get("mime_type"),
        file_size=int(data.get("file_size", 0)),
        download_url=download_url,
        error_code=data.get("error_code"),
        error_message=data.get("error_message"),
        updated_at=data.get("updated_at"),
    )


@export_presets_router.get(
    "/jobs/{job_id}/download",
    response_class=Response,
    summary="Download the completed artifact for an asynchronous export job",
)
async def download_export_job_artifact(
    job_id: str,
    current_user: User = Depends(get_current_user),
) -> Response:
    """Redirect to or stream the artifact produced by a completed export job.

    Args:
        job_id: Async export job UUID string.
        current_user: Authenticated user.

    Returns:
        302 RedirectResponse in cloud mode, or X-Accel-Redirect / FileResponse
        in local mode.

    Raises:
        AppError: HTTP 404 when the job/artifact is missing, or HTTP 409 when
            the export job has not yet completed.
    """
    cache_redis = queue_svc.get_cache_redis_client()
    raw = await cache_redis.get(f"{EXPORT_JOB_KEY_PREFIX}{job_id}")
    if not raw:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_NOT_FOUND,
            detail="Export job not found or expired",
        )
    raw_str = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
    data = json.loads(raw_str)
    if str(data.get("user_id")) != str(current_user.id):
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_NOT_FOUND,
            detail="Export job not found or expired",
        )
    storage_key = data.get("storage_key")
    if data.get("status") != "completed" or not storage_key:
        raise AppError(
            status_code=status.HTTP_409_CONFLICT,
            error_code=ErrorCode.EXPORT_RENDER_FAILED,
            detail="Export job is not yet completed",
        )
    mime_type = str(data.get("mime_type") or "application/octet-stream")
    extra_headers: dict[str, str] = {"Cache-Control": "private, max-age=300"}
    if data.get("failed_count") is not None:
        extra_headers["X-Batch-Failed-Count"] = str(int(data["failed_count"]))
    if storage_service.provider != "local":
        presigned_url = await storage_service.generate_presigned_download_url(
            str(storage_key),
            expires_in=PRESIGN_DOWNLOAD_TTL_SECONDS,
        )
        return RedirectResponse(
            url=presigned_url,
            status_code=status.HTTP_302_FOUND,
            headers=extra_headers,
        )

    accel_prefix = (settings.local_accel_redirect_prefix or "").strip()
    if accel_prefix:
        accel_target = f"{accel_prefix.rstrip('/')}/{str(storage_key).lstrip('/')}"
        return Response(
            status_code=status.HTTP_200_OK,
            headers={
                "X-Accel-Redirect": accel_target,
                "Content-Type": mime_type,
                **extra_headers,
            },
        )

    local_path = storage_service._get_local_path(str(storage_key))
    if await aiofiles.os.path.isfile(local_path):
        return FileResponse(
            path=local_path,
            media_type=mime_type,
            headers=extra_headers,
        )
    try:
        contents = await storage_service.read_file_bytes(str(storage_key))
    except FileNotFoundError as exc:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_FILE_MISSING,
            detail="Export artifact file not found in storage",
        ) from exc
    return Response(content=contents, media_type=mime_type, headers=extra_headers)


def _output_extension(format: str) -> str:
    """Return the filename extension for an export format.

    Args:
        format: Export format identifier.

    Returns:
        File extension without a leading dot.
    """
    return "jpg" if format == "jpeg" else format


@router.post(
    "/{session_id}/export",
    summary="Export high-resolution composited canvas image",
    response_class=Response,
)
async def export_composite_image(
    session_id: uuid.UUID,
    payload: SingleExportRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
) -> Response:
    """Render and export the active document as a faithful composite image.

    Non-upscaled exports batch-load layer assets via one `IN (...)` query and
    bounded concurrent storage reads (`Semaphore(8)`) outside DB transactions
    and return binary bytes directly. AI-upscaled (`2x` | `4x`) requests
    validate pixel limits (`422`) and enqueue an ARQ async job returning
    HTTP `202 Accepted` with `job_id` and `poll_url`.

    Args:
        session_id: Target session UUID.
        payload: Format, scale, quality, preset, and upscale parameters.
        request: Incoming FastAPI request.
        current_user: Authenticated user identity.

    Returns:
        Direct binary Response (200) or JSONResponse (202 Accepted).

    Raises:
        AppError: If the session/preset/revision is missing, pixel limits are
            exceeded (422), or rendering/enqueueing fails.
    """
    preset = None
    if payload.preset_id is not None:
        preset = EXPORT_PRESET_MAP.get(payload.preset_id)
        if preset is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                error_code=ErrorCode.EXPORT_PRESET_NOT_FOUND,
                detail=f"Export preset '{payload.preset_id}' not found",
                params={"preset_id": payload.preset_id},
            )

    effective_format: ExportFormat = payload.format or (
        preset.format if preset is not None else "png"
    )
    effective_quality: int = (
        payload.quality
        if payload.quality is not None
        else (preset.quality if preset is not None else 90)
    )
    target_w = payload.target_width or (preset.width if preset is not None else None)
    target_h = payload.target_height or (preset.height if preset is not None else None)
    effective_fit: ExportFitMode = payload.fit_mode or (
        preset.fit_mode if preset is not None else "contain"
    )
    effective_bg = (
        payload.background_color
        if payload.background_color is not None
        else (preset.background_color if preset is not None else None)
    )
    upscale_factor = (
        2 if payload.ai_upscale == "2x" else (4 if payload.ai_upscale == "4x" else 1)
    )

    async with open_short_db_session(request) as db:
        session = await require_owned_session(db, session_id, current_user.id)
        if not session.current_revision_id:
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SESSION_NO_ACTIVE_REVISION,
                detail="Session has no active revision document",
            )

        rev_stmt = select(Revision).where(Revision.id == session.current_revision_id)
        rev_res = await db.execute(rev_stmt)
        curr_rev = rev_res.scalar_one_or_none()
        if not curr_rev:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                error_code=ErrorCode.SESSION_REVISION_MISSING,
                detail="Active revision document not found",
            )

        document = LayerDocument.model_validate(curr_rev.document)
        session_uuid = session.id
        session_user_id = session.user_id
        curr_rev_id = curr_rev.id

        # Guard against pyvips / provider OOM before allocating pixel buffers.
        render_w = max(1, round(document.canvas_width * payload.scale))
        render_h = max(1, round(document.canvas_height * payload.scale))
        input_pixels = render_w * render_h
        if input_pixels > settings.export_max_output_pixels:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                error_code=ErrorCode.EXPORT_PIXEL_LIMIT_EXCEEDED,
                detail="Rendered intermediate image exceeds maximum pixel limit",
                params={
                    "input_pixels": input_pixels,
                    "max_output_pixels": settings.export_max_output_pixels,
                },
            )
        if upscale_factor > 1 and effective_format != "psd":
            if input_pixels > settings.export_max_upscale_input_pixels:
                raise AppError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    error_code=ErrorCode.EXPORT_PIXEL_LIMIT_EXCEEDED,
                    detail="Input image exceeds maximum pixel limit for AI upscale",
                    params={
                        "input_pixels": input_pixels,
                        "max_input_pixels": settings.export_max_upscale_input_pixels,
                    },
                )
            upscaled_pixels = (render_w * upscale_factor) * (render_h * upscale_factor)
            if upscaled_pixels > settings.export_max_output_pixels:
                raise AppError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    error_code=ErrorCode.EXPORT_PIXEL_LIMIT_EXCEEDED,
                    detail="Upscaled output exceeds maximum pixel limit",
                    params={
                        "output_pixels": upscaled_pixels,
                        "max_output_pixels": settings.export_max_output_pixels,
                    },
                )

        final_w = target_w if target_w is not None else render_w * upscale_factor
        final_h = target_h if target_h is not None else render_h * upscale_factor
        if final_w * final_h > settings.export_max_output_pixels:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                error_code=ErrorCode.EXPORT_PIXEL_LIMIT_EXCEEDED,
                detail="Requested export dimensions exceed maximum output pixel limit",
                params={
                    "output_pixels": final_w * final_h,
                    "max_output_pixels": settings.export_max_output_pixels,
                },
            )

        keys_by_id: dict[uuid.UUID, str] = {}
        if not (upscale_factor > 1 and effective_format != "psd"):
            needed_ids = [
                asset_id
                for layer in document.layers
                for asset_id in (layer.asset_id, layer.mask_asset_id)
                if asset_id is not None
            ]
            keys_by_id = await _load_asset_keys(db, needed_ids, session_user_id)
        await db.commit()

    # AI-upscaled exports are offloaded to ARQ so API workers never block.
    if upscale_factor > 1 and effective_format != "psd":
        job_uuid = uuid.uuid4()
        job_id = str(job_uuid)
        mime_type = (
            "image/jpeg" if effective_format == "jpeg" else f"image/{effective_format}"
        )
        export_options: dict[str, Any] = {
            "format": effective_format,
            "quality": effective_quality,
            "scale": payload.scale,
            "ai_upscale": payload.ai_upscale,
            "target_width": target_w,
            "target_height": target_h,
            "fit_mode": effective_fit,
            "background_color": effective_bg,
            "preset_id": payload.preset_id,
        }
        await _write_initial_export_job_status(
            job_id=job_id,
            kind="composite",
            user_id=current_user.id,
            mime_type=mime_type,
        )
        await QueueService.enqueue_export_composite_job(
            job_id=job_uuid,
            user_id=current_user.id,
            session_id=session_uuid,
            revision_id=curr_rev_id,
            export_options=export_options,
        )
        accepted = AsyncExportAcceptedResponse(
            job_id=job_id,
            status="queued",
            poll_url=f"/api/export/jobs/{job_id}",
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=accepted.model_dump(mode="json"),
        )

    _ = StorageService
    asset_bytes = await _fetch_asset_bytes_concurrent(storage_service, keys_by_id)
    try:
        if effective_format == "psd":
            output_bytes = await asyncio.to_thread(
                export_psd, document, asset_bytes, scale=payload.scale
            )
        else:
            needs_postprocess = (
                target_w is not None and target_h is not None
            ) or effective_bg is not None
            if not needs_postprocess:
                output_bytes = await asyncio.to_thread(
                    render_document,
                    document,
                    asset_bytes,
                    scale=payload.scale,
                    format=effective_format,
                    quality=effective_quality,
                )
            else:
                base_png = await asyncio.to_thread(
                    render_document,
                    document,
                    asset_bytes,
                    scale=payload.scale,
                    format="png",
                    quality=100,
                )
                output_bytes = await asyncio.to_thread(
                    _finalize_raster_export,
                    base_png,
                    fmt=effective_format,
                    quality=effective_quality,
                    target_width=target_w,
                    target_height=target_h,
                    fit_mode=effective_fit,
                    background_color=effective_bg,
                )
    except AppError:
        raise
    except Exception as exc:
        logger.exception("Export rendering failed for session %s", session_id)
        raise AppError(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            error_code=ErrorCode.EXPORT_RENDER_FAILED,
            detail="Export rendering failed",
        ) from exc

    ext = _output_extension(effective_format)
    if effective_format == "psd":
        mime_type = "image/vnd.adobe.photoshop"
    else:
        mime_type = (
            "image/jpeg" if effective_format == "jpeg" else f"image/{effective_format}"
        )

    return Response(
        content=output_bytes,
        media_type=mime_type,
        headers={
            "Content-Disposition": f'attachment; filename="export_{session_id}.{ext}"',
        },
    )


async def build_session_batch_zip(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    user_id: uuid.UUID,
    payload: BatchExportRequest,
    storage: StorageService | None = None,
) -> tuple[bytes, int]:
    """Package requested session assets and revisions into a ZIP_STORED archive.

    Batch-loads Asset metadata via `IN (...)`, releases storage reads to
    bounded concurrent `Semaphore(8)` fetches, and stores already-compressed
    images with `ZIP_STORED` plus `manifest.json`.

    Args:
        db: Short-lived database session for metadata lookup.
        session_id: Target session UUID.
        user_id: Authenticated owner UUID.
        payload: Requested asset IDs, revision numbers, and output formatting.
        storage: Optional StorageService override.

    Returns:
        Tuple of `(zip_bytes, failed_count)`.

    Raises:
        AppError: If every requested item fails to render.
    """
    active_storage = storage or storage_service
    total = len(payload.asset_ids) + len(payload.revision_numbers)
    session = await require_owned_session(db, session_id, user_id)
    allowed_asset_ids = await get_session_allowed_asset_ids(db, session)

    eligible_asset_ids = [aid for aid in payload.asset_ids if aid in allowed_asset_ids]
    direct_assets: dict[uuid.UUID, Asset] = {}
    if eligible_asset_ids:
        with suppress(Exception):
            res = await db.execute(
                select(Asset).where(
                    Asset.id.in_(eligible_asset_ids),
                    Asset.user_id == session.user_id,
                )
            )
            for row in res.scalars().all():
                if isinstance(row, Asset) and row.user_id == session.user_id:
                    direct_assets[row.id] = row
        if not direct_assets:
            for aid in eligible_asset_ids:
                row = await db.get(Asset, aid)
                if isinstance(row, Asset) and row.user_id == session.user_id:
                    direct_assets[aid] = row

    revisions_by_num: dict[int, LayerDocument] = {}
    rev_asset_ids: list[uuid.UUID] = []
    for revision_number in payload.revision_numbers:
        rev_result = await db.execute(
            select(Revision).where(
                Revision.session_id == session.id,
                Revision.revision_number == revision_number,
            )
        )
        rev = rev_result.scalar_one_or_none()
        if rev is not None:
            doc = LayerDocument.model_validate(rev.document)
            revisions_by_num[revision_number] = doc
            for layer in doc.layers:
                if layer.asset_id is not None:
                    rev_asset_ids.append(layer.asset_id)
                if layer.mask_asset_id is not None:
                    rev_asset_ids.append(layer.mask_asset_id)

    all_keys: dict[uuid.UUID, str] = {
        aid: asset.storage_key for aid, asset in direct_assets.items()
    }
    if rev_asset_ids:
        all_keys.update(await _load_asset_keys(db, rev_asset_ids, session.user_id))
    await db.commit()

    all_bytes = await _fetch_asset_bytes_concurrent(active_storage, all_keys)

    zip_buffer = io.BytesIO()
    ext = _output_extension(payload.format)
    manifest_items: list[dict[str, object]] = []
    failed_count = 0

    def add_failure(item_type: str, item_id: str, reason: str) -> None:
        nonlocal failed_count
        failed_count += 1
        manifest_items.append(
            {"type": item_type, "id": item_id, "status": "failed", "reason": reason}
        )

    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_STORED) as zip_file:
        for index, asset_id in enumerate(payload.asset_ids):
            asset = direct_assets.get(asset_id)
            raw_bytes = all_bytes.get(asset_id)
            if asset is None or raw_bytes is None:
                add_failure("asset", str(asset_id), "asset_not_available")
                continue
            try:
                document = LayerDocument(
                    canvas_width=asset.width,
                    canvas_height=asset.height,
                    layers=[
                        LayerNode(
                            name="Candidate",
                            kind="raster",
                            asset_id=asset.id,
                            z_index=0,
                        )
                    ],
                )
                output = await asyncio.to_thread(
                    render_document,
                    document,
                    {asset.id: raw_bytes},
                    format=payload.format,
                    quality=payload.quality,
                )
                filename = f"asset_{index + 1}_{asset_id.hex[:8]}.{ext}"
                zip_file.writestr(filename, output)
                manifest_items.append(
                    {
                        "type": "asset",
                        "id": str(asset_id),
                        "status": "packaged",
                        "filename": filename,
                    }
                )
            except Exception as exc:
                logger.warning("Failed to include asset %s in ZIP: %s", asset_id, exc)
                add_failure("asset", str(asset_id), "render_failed")

        for revision_number in payload.revision_numbers:
            document = revisions_by_num.get(revision_number)
            if document is None:
                add_failure("revision", str(revision_number), "revision_not_found")
                continue
            try:
                output = await asyncio.to_thread(
                    render_document,
                    document,
                    all_bytes,
                    format=payload.format,
                    quality=payload.quality,
                )
                filename = f"revision_{revision_number}.{ext}"
                zip_file.writestr(filename, output)
                manifest_items.append(
                    {
                        "type": "revision",
                        "id": str(revision_number),
                        "status": "packaged",
                        "filename": filename,
                    }
                )
            except Exception as exc:
                logger.warning(
                    "Failed to include revision %s in ZIP: %s",
                    revision_number,
                    exc,
                )
                add_failure("revision", str(revision_number), "render_failed")

        if failed_count == total:
            raise AppError(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                error_code=ErrorCode.EXPORT_RENDER_FAILED,
                detail="Export rendering failed for every requested item",
                params={"failed_count": failed_count},
            )

        manifest = {
            "packaged_count": total - failed_count,
            "failed_count": failed_count,
            "items": manifest_items,
        }
        zip_file.writestr(
            "manifest.json",
            json.dumps(manifest, ensure_ascii=False, indent=2),
        )

    return zip_buffer.getvalue(), failed_count


@router.post(
    "/{session_id}/export-batch",
    response_model=AsyncExportAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Enqueue asynchronous ZIP packaging for session assets and revisions",
)
async def export_batch_zip(
    session_id: uuid.UUID,
    payload: BatchExportRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
) -> AsyncExportAcceptedResponse:
    """Validate batch export inputs in a short DB tx and enqueue an ARQ ZIP job.

    Args:
        session_id: Target session UUID.
        payload: Asset IDs, revision numbers, and output formatting.
        request: Incoming FastAPI request.
        current_user: Authenticated user identity.

    Returns:
        HTTP `202 Accepted` with `job_id` and `poll_url`.

    Raises:
        AppError: If the session is missing, the batch is empty, or the batch
            exceeds the 20-item limit.
    """
    total = len(payload.asset_ids) + len(payload.revision_numbers)
    if total > 20:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.EXPORT_BATCH_TOO_LARGE,
            detail="Batch export is limited to a maximum of 20 items per request",
            params={"limit": 20},
        )
    if total == 0:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.EXPORT_BATCH_EMPTY,
            detail="Batch export requires at least one asset id or revision number",
        )

    async with open_short_db_session(request) as db:
        session = await require_owned_session(db, session_id, current_user.id)
        session_uuid = session.id

    job_uuid = uuid.uuid4()
    job_id = str(job_uuid)
    await _write_initial_export_job_status(
        job_id=job_id,
        kind="batch_zip",
        user_id=current_user.id,
        mime_type="application/zip",
    )
    await QueueService.enqueue_export_batch_zip_job(
        job_id=job_uuid,
        user_id=current_user.id,
        target_id=session_uuid,
        export_options=payload.model_dump(mode="json"),
    )
    return AsyncExportAcceptedResponse(
        job_id=job_id,
        status="queued",
        poll_url=f"/api/export/jobs/{job_id}",
    )
