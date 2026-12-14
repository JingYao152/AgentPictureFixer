"""Interactive object segmentation API endpoints."""

from __future__ import annotations

import asyncio
from contextlib import suppress
import logging
from typing import Literal, cast
import uuid

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.assets import open_short_db_session
from app.api.auth import get_current_user
from app.api.deps import require_owned_session
from app.api.selection import get_selection_service
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.asset import Asset
from app.models.revision import Revision
from app.models.user import User
from app.providers.base import BaseVisionProvider
from app.providers.cloud_provider import (
    CloudAPIProvider,
    ProviderRateLimitedError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.providers.tasks import VisionTask
from app.schemas.errors import ERROR_RESPONSES
from app.schemas.layer_doc import LayerDocument
from app.services.image_svc import inspect_image_bytes, normalize_mask_bytes
from app.services.queue_svc import get_cache_redis_client
from app.services.sam_embedding_svc import (
    SamEmbeddingUnavailableError,
    ensure_remote_decoder_onnx_path,
    find_local_decoder_onnx_path,
    get_or_compute_sam_embedding,
)
from app.services.selection_svc import SelectionService
from app.services.storage_svc import StorageService, storage_service

router = APIRouter(prefix="/sessions", tags=["Segmentation"], responses=ERROR_RESPONSES)
logger = logging.getLogger(__name__)


class SegmentPoint(BaseModel):
    """One positive or negative click used to refine a mask."""

    model_config = ConfigDict(extra="forbid")

    x: float = Field(description="Horizontal coordinate relative to the layer")
    y: float = Field(description="Vertical coordinate relative to the layer")
    label: Literal["foreground", "background"] = Field(
        default="foreground", description="Whether the point includes or excludes"
    )


class SegmentPointRequest(BaseModel):
    """Payload representing an interactive point-click on a layer."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str = Field(description="Target layer identifier")
    x: float = Field(description="Horizontal coordinate relative to layer")
    y: float = Field(description="Vertical coordinate relative to layer")
    mode: Literal["foreground", "background"] = Field(
        default="foreground", description="Click inclusion mode"
    )
    points: list[SegmentPoint] | None = Field(
        default=None,
        description="Optional multi-point refinement; takes precedence over x/y",
    )


class SegmentPointResponse(BaseModel):
    """Result payload returning created mask asset reference."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    mask_asset_id: uuid.UUID = Field(description="Created binary mask asset UUID")
    storage_key: str = Field(description="Object storage path")
    width: int = Field(description="Mask width in pixels")
    height: int = Field(description="Mask height in pixels")


class SegmentEmbeddingRequest(BaseModel):
    """Payload requesting a cached SAM image embedding for a raster layer."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str = Field(description="Target raster layer identifier")


class SegmentEmbeddingResponse(BaseModel):
    """Compressed float16 SAM image embedding and coordinate projection metadata."""

    model_config = ConfigDict(extra="forbid")

    asset_id: uuid.UUID = Field(description="Source raster asset UUID")
    embedding_b64: str = Field(
        description="Base64-encoded gzip-compressed little-endian float16 tensor"
    )
    embedding_shape: list[int] = Field(
        description="Tensor shape, e.g. [1, 256, 64, 64]"
    )
    dtype: Literal["float16"] = Field(default="float16")
    compression: Literal["gzip"] = Field(default="gzip")
    original_width: int = Field(gt=0)
    original_height: int = Field(gt=0)
    input_width: int = Field(gt=0)
    input_height: int = Field(gt=0)
    transform_matrix: list[list[float]] = Field(
        description="3x3 affine matrix mapping original pixels to encoder space"
    )
    cached: bool = Field(description="Whether the embedding was served from Redis")
    decoder_model_url: str = Field(
        description="Relative URL for optional browser ONNX decoder download"
    )


def get_segmentation_provider() -> BaseVisionProvider:
    """Build a real-only provider so segmentation never returns a placeholder.

    Returns:
        Provider router that fails instead of falling back to the mock.
    """
    return CloudAPIProvider(mode="real")


@router.post(
    "/{session_id}/segment-point",
    response_model=SegmentPointResponse,
    summary="Compute segmentation mask from point-click coordinates",
)
async def segment_point(
    session_id: uuid.UUID,
    payload: SegmentPointRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    provider: BaseVisionProvider = Depends(get_segmentation_provider),
    selection: SelectionService = Depends(get_selection_service),
) -> SegmentPointResponse:
    """Generate an object mask from positive and negative click points.

    Uses two short DB transactions (metadata lookup before storage/provider I/O,
    and mask `Asset` persistence afterwards) so DB connections are never held
    across network or inference calls.

    Args:
        session_id: Target session UUID.
        payload: Layer ID and click coordinates.
        request: Incoming FastAPI request.
        current_user: Authenticated user.
        provider: Real segmentation provider.
        selection: Selection state service.

    Returns:
        SegmentPointResponse containing the mask asset UUID.

    Raises:
        AppError: If the session, layer, or asset is missing, a point is out
            of bounds, or no real segmentation provider is available.
    """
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

        doc = LayerDocument.model_validate(curr_rev.document)
        target_layer = next(
            (layer for layer in doc.layers if layer.id == payload.layer_id), None
        )

        if not target_layer or not target_layer.asset_id:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                error_code=ErrorCode.SEGMENT_LAYER_NOT_FOUND,
                detail=(
                    f"Target raster layer '{payload.layer_id}' not found in document"
                ),
                params={"layer_id": payload.layer_id},
            )

        asset = await db.get(Asset, target_layer.asset_id)
        if not asset:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                error_code=ErrorCode.SEGMENT_ASSET_NOT_FOUND,
                detail="Layer source asset not found",
            )

        session_uuid = session.id
        curr_rev_id = curr_rev.id
        asset_storage_key = asset.storage_key
        asset_width = asset.width
        asset_height = asset.height
        await db.commit()

    points = (
        [point.model_dump() for point in payload.points]
        if payload.points
        else [{"x": payload.x, "y": payload.y, "label": payload.mode}]
    )
    for point in points:
        if not (0 <= point["x"] <= asset_width and 0 <= point["y"] <= asset_height):
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SEGMENT_POINT_OUT_OF_BOUNDS,
                detail=(
                    f"Coordinates ({point['x']}, {point['y']}) exceed layer bounds "
                    f"({asset_width}x{asset_height})"
                ),
                params={
                    "x": point["x"],
                    "y": point["y"],
                    "width": asset_width,
                    "height": asset_height,
                },
            )

    # StorageService reference preserved for test monkeypatching compatibility
    _ = StorageService
    try:
        image_bytes = await storage_service.read_file_bytes(asset_storage_key)
    except FileNotFoundError as exc:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_FILE_MISSING,
            detail="Layer source image file is missing",
        ) from exc

    try:
        result = await provider.run_task(
            VisionTask.SEGMENT,
            image_data=image_bytes,
            points=points,
            user_id=current_user.id,
        )
    except ProviderRateLimitedError as exc:
        raise AppError(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            error_code=ErrorCode.PROVIDER_RATE_LIMITED,
            detail="The segmentation provider is rate limited",
            params={"retry_after_seconds": exc.retry_after},
        ) from exc
    except (ProviderUnavailableError, ProviderTimeoutError) as exc:
        raise AppError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code=ErrorCode.SEGMENT_PROVIDER_UNAVAILABLE,
            detail="No real segmentation provider is available",
        ) from exc
    except Exception as exc:
        logger.exception("Segmentation provider failed: %s", exc)
        raise AppError(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            error_code=ErrorCode.SEGMENT_FAILED,
            detail="Segmentation algorithm execution failed",
        ) from exc

    storage_key: str | None = None
    try:
        raw_mask = cast("bytes", result.output)
        mask_bytes = await asyncio.to_thread(
            normalize_mask_bytes, raw_mask, asset_width, asset_height
        )
        mask_meta, blurhash = await asyncio.to_thread(inspect_image_bytes, mask_bytes)
        mask_id = uuid.uuid4()
        storage_key = f"sessions/{session_id}/masks/{mask_id}.png"
        await storage_service.save_file_bytes(storage_key, mask_bytes, "image/png")

        async with open_short_db_session(request) as db:
            db.add(
                Asset(
                    id=mask_id,
                    user_id=current_user.id,
                    storage_key=storage_key,
                    mime_type="image/png",
                    width=mask_meta.width,
                    height=mask_meta.height,
                    file_size=len(mask_bytes),
                    has_alpha=mask_meta.has_alpha,
                    blurhash=blurhash,
                )
            )
            await db.commit()
        await selection.commit(session_uuid, curr_rev_id, mask_id)
    except BaseException as exc:
        if storage_key is not None:
            with suppress(Exception):
                await storage_service.delete_file(storage_key)
        if not isinstance(exc, Exception):
            raise
        logger.exception("Failed to persist segmentation mask: %s", exc)
        raise AppError(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            error_code=ErrorCode.SEGMENT_FAILED,
            detail="Segmentation algorithm execution failed",
        ) from exc

    return SegmentPointResponse(
        mask_asset_id=mask_id,
        storage_key=storage_key,
        width=mask_meta.width,
        height=mask_meta.height,
    )


@router.post(
    "/{session_id}/segment-embedding",
    response_model=SegmentEmbeddingResponse,
    summary="Compute or fetch Redis-cached SAM embedding for browser ONNX preview",
)
async def segment_embedding(
    session_id: uuid.UUID,
    payload: SegmentEmbeddingRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
) -> SegmentEmbeddingResponse:
    """Return a Redis-cached compressed float16 SAM image embedding for a layer.

    Args:
        session_id: Target session UUID.
        payload: Target layer identifier.
        request: Incoming FastAPI request.
        current_user: Authenticated user.

    Returns:
        Compressed float16 embedding tensor with affine transform metadata.

    Raises:
        AppError: If revision/layer/asset is missing or SAM encoder is unavailable.
    """
    async with open_short_db_session(request) as db:
        session = await require_owned_session(db, session_id, current_user.id)
        if not session.current_revision_id:
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.SESSION_NO_ACTIVE_REVISION,
                detail="Session has no active revision document",
            )

        curr_rev = await db.get(Revision, session.current_revision_id)
        if not curr_rev:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                error_code=ErrorCode.SESSION_REVISION_MISSING,
                detail="Active revision document not found",
            )

        doc = LayerDocument.model_validate(curr_rev.document)
        target_layer = next(
            (layer for layer in doc.layers if layer.id == payload.layer_id), None
        )
        if not target_layer or not target_layer.asset_id:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                error_code=ErrorCode.SEGMENT_LAYER_NOT_FOUND,
                detail=(
                    f"Target raster layer '{payload.layer_id}' not found in document"
                ),
                params={"layer_id": payload.layer_id},
            )

        asset = await db.get(Asset, target_layer.asset_id)
        if not asset or asset.user_id != current_user.id:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                error_code=ErrorCode.SEGMENT_ASSET_NOT_FOUND,
                detail="Layer source asset not found",
            )
        asset_id = asset.id
        asset_storage_key = asset.storage_key

    try:
        image_bytes = await storage_service.read_file_bytes(asset_storage_key)
    except FileNotFoundError as exc:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_FILE_MISSING,
            detail="Layer source image file is missing",
        ) from exc

    try:
        embedding_payload, cached = await get_or_compute_sam_embedding(
            image_bytes, get_cache_redis_client()
        )
    except SamEmbeddingUnavailableError as exc:
        raise AppError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code=ErrorCode.SEGMENT_PROVIDER_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    return SegmentEmbeddingResponse(
        asset_id=asset_id,
        cached=cached,
        **embedding_payload,
    )


@router.get(
    "/segmentation/decoder-model",
    response_class=Response,
    summary="Serve local quantized SAM ONNX decoder model for browser preview",
)
async def get_sam_decoder_model(
    _current_user: User = Depends(get_current_user),
) -> Response:
    """Serve the SAM ONNX decoder via CDN redirect, X-Accel-Redirect, or FileResponse.

    Args:
        _current_user: Authenticated user identity.

    Returns:
        302 CDN redirect, X-Accel-Redirect, or FileResponse streaming from disk.

    Raises:
        AppError: 404 when no CDN URL is set and no local ONNX file is present.
    """
    cdn_url = (settings.sam_decoder_cdn_url or "").strip()
    if cdn_url:
        return RedirectResponse(
            url=cdn_url,
            status_code=status.HTTP_302_FOUND,
            headers={"Cache-Control": "public, max-age=3600"},
        )

    model_path = find_local_decoder_onnx_path()
    is_local_model = model_path is not None
    if model_path is None:
        model_path = await ensure_remote_decoder_onnx_path()
    if model_path is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_FILE_MISSING,
            detail="Local SAM ONNX decoder model is not installed on the server",
        )

    accel_prefix = (settings.local_accel_redirect_prefix or "").strip()
    if is_local_model and accel_prefix:
        accel_target = f"{accel_prefix.rstrip('/')}/models/{model_path.name}"
        return Response(
            status_code=status.HTTP_200_OK,
            headers={
                "X-Accel-Redirect": accel_target,
                "Content-Type": "application/octet-stream",
                "Cache-Control": "public, max-age=86400",
            },
        )

    return FileResponse(
        path=model_path,
        media_type="application/octet-stream",
        headers={"Cache-Control": "public, max-age=86400"},
    )
