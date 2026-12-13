"""ARQ background worker settings and task execution pipelines."""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
import hashlib
import importlib.util
import inspect
import json
import logging
import os
from pathlib import Path
import tempfile
from typing import TYPE_CHECKING, Any, ClassVar, Literal, cast
import uuid
import zipfile

from arq import cron, func
from arq.connections import RedisSettings
import httpx
import redis.asyncio as aioredis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import selectinload

from app.core.config import settings, tool_deadline_seconds
from app.core.errors import (
    ErrorCode,
    SelectionEmptyError,
    SelectionGroundingFailedError,
)
from app.core.metrics import (
    BackgroundMetricsSampler,
    attach_sqlalchemy_metrics,
    record_arq_queue_wait,
)
from app.models.asset import Asset
from app.models.batch_job import BatchJob
from app.models.provider_config import UserProviderConfig
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.providers.adapters import (
    MultiReferenceUnsupportedError,
    PromptUnsupportedError,
    UpstreamAsyncPendingError,
    reset_active_upstream_async,
    set_active_upstream_async,
)
from app.providers.cloud_provider import (
    CloudAPIProvider,
    ProviderDeferredRetryError,
    ProviderRateLimitedError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.providers.tasks import VisionTask
from app.schemas.layer_doc import (
    ColorAdjustments,
    LayerDocument,
    LayerNode,
    Transform2D,
)
from app.services import image_svc, queue_svc
from app.services.image_svc import inspect_image_bytes, mask_has_selection
from app.services.layer_guard import LayerLockedError
from app.services.ocr_svc import (
    extract_text_boxes,
    is_ocr_source_hash,
    normalize_text_boxes,
    ocr_source_hash,
    punch_alpha,
    sample_text_colors,
    scale_text_boxes,
    sort_text_boxes,
    text_mask_png,
)
from app.services.provider_settings_svc import load_user_config
from app.services.region_grounding import bbox_to_points, ground_region
from app.services.render_svc import render_document
from app.services.revision_svc import RevisionConflictError, commit_revision
from app.services.selection_svc import SelectionService, resolve_mask_asset_id
from app.services.storage_svc import StorageService
from app.services.tool_run_svc import TERMINAL_RUN_STATUSES

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable

    import pyvips

    from app.providers.base import BaseVisionProvider, ProviderAttempt, TaskResult

logger = logging.getLogger(__name__)

# Bound the attempt list persisted per run so a retry storm cannot bloat JSONB.
MAX_TRACE_ATTEMPTS = 8

QUEUE_IO_CLOUD = "q:io_cloud"
QUEUE_LOCAL_CV = "q:local_cv"
QUEUE_BATCH_ITEM = "q:batch_item"
QUEUE_CONTROL = "q:control"

HEARTBEAT_LEASE_TTL_SECONDS = 30
HEARTBEAT_LEASE_RENEW_INTERVAL_SECONDS = 10.0
EXPORT_JOB_TTL_SECONDS = 3600


async def _commit_if_in_transaction(db: AsyncSession) -> None:
    """Release any open DB transaction before slow object-storage or network I/O.

    Args:
        db: Active database session.
    """
    if isinstance(db, AsyncSession) and db.in_transaction():
        await db.commit()


@contextlib.asynccontextmanager
async def heartbeat_lease(
    redis_client: aioredis.Redis | None,
    lease_key: str,
    *,
    extra_refresh_keys: tuple[str, ...] = (),
    ttl_seconds: int = HEARTBEAT_LEASE_TTL_SECONDS,
    renew_interval_seconds: float = HEARTBEAT_LEASE_RENEW_INTERVAL_SECONDS,
) -> AsyncGenerator[None]:
    """Maintain a short-TTL Redis heartbeat lease while a worker task runs.

    Args:
        redis_client: Active async Redis client, or None to no-op.
        lease_key: Primary Redis lease key deleted when the block exits.
        extra_refresh_keys: Secondary lease keys refreshed alongside `lease_key`
            but left to expire naturally (for example, shared parent batch keys).
        ttl_seconds: Lease TTL in seconds (default 30s).
        renew_interval_seconds: Renewal cadence in seconds (default 10s).

    Yields:
        Control to the guarded worker execution block.
    """
    if redis_client is None:
        yield
        return

    owner = str(uuid.uuid4())
    all_keys = (lease_key, *extra_refresh_keys)
    for key in all_keys:
        with contextlib.suppress(Exception):
            await redis_client.set(key, owner, ex=ttl_seconds)

    async def _renew_loop() -> None:
        while True:
            await asyncio.sleep(renew_interval_seconds)
            for key in all_keys:
                with contextlib.suppress(Exception):
                    renewed = await redis_client.expire(key, ttl_seconds)
                    if not renewed:
                        await redis_client.set(key, owner, ex=ttl_seconds)

    renew_task = asyncio.create_task(_renew_loop())
    try:
        yield
    finally:
        renew_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await renew_task
        with contextlib.suppress(Exception):
            await redis_client.delete(lease_key)


class MockSourceRejectedError(ValueError):
    """Mock output was rejected by strict provider routing."""


class OcrProviderUnavailableError(ValueError):
    """OCR text extraction was requested without a real OCR provider."""


class TextRegionNotFoundError(ValueError):
    """Target text region could not be localized via OCR, mask, or bbox."""

    def __init__(self, target_text: str | None = None) -> None:
        """Initialize with the optional unmatched target text string."""
        super().__init__(
            f"Text region not found for target: {target_text}"
            if target_text
            else "Text region not found"
        )
        self.target_text = target_text


def _reject_mock_in_strict(provider: BaseVisionProvider, result: TaskResult) -> None:
    """Refuse mock output when the provider is configured for real results only.

    Args:
        provider: Provider that produced the result.
        result: Task result carrying provenance.

    Raises:
        MockSourceRejectedError: If the result is mock output under strict routing.
    """
    strict = getattr(provider, "strict", None)
    if strict is None:
        strict = settings.vision_provider_strict
    mode = getattr(provider, "mode", None)
    if result.source == "mock" and (strict or mode == "real"):
        raise MockSourceRejectedError("Mock provider output rejected in strict mode")


async def publish_session_event(
    redis_client: aioredis.Redis,
    session_id: str,
    event_payload: dict[str, Any],
) -> None:
    """Publish a real-time event envelope to the session Redis Pub/Sub channel.

    Args:
        redis_client: Active async Redis client instance.
        session_id: Target editing session UUID string.
        event_payload: Structured event data dictionary.
    """
    channel = f"session:{session_id}:events"
    message = json.dumps(event_payload, default=str)
    await redis_client.publish(channel, message)


async def publish_revision_updated(
    redis_client: aioredis.Redis,
    session_id: uuid.UUID | str,
    revision: Revision,
) -> None:
    """Broadcast a committed revision on the session event channel.

    Args:
        redis_client: Active async Redis client.
        session_id: Session that owns the revision.
        revision: Newly committed revision.
    """
    try:
        await publish_session_event(
            redis_client,
            str(session_id),
            {
                "event_type": "revision_updated",
                "session_id": str(session_id),
                "revision_id": str(revision.id),
                "revision_number": revision.revision_number,
            },
        )
    except Exception:
        logger.exception(
            "Failed to publish revision %s for session %s", revision.id, session_id
        )


async def _get_base_image_bytes(
    db: AsyncSession,
    storage: StorageService,
    provider: BaseVisionProvider,
    edit_session: EditSession,
    doc: LayerDocument,
    input_params: dict[str, Any],
) -> bytes:
    """Extract or generate base image bytes for layer-modifying vision operations.

    Args:
        db: Database session.
        storage: Object storage manager.
        provider: Vision AI provider.
        edit_session: Active EditSession model.
        doc: Current LayerDocument snapshot.
        input_params: Tool arguments dictionary.

    Returns:
        Raw image bytes.
    """
    target_asset_id: uuid.UUID | None = None
    explicit_asset = input_params.get("source_asset_id") or input_params.get("asset_id")
    if explicit_asset:
        try:
            target_asset_id = uuid.UUID(str(explicit_asset))
        except ValueError:
            target_asset_id = None

    target_layer_id = input_params.get("layer_id")
    if not target_asset_id and target_layer_id:
        for lyr in doc.layers:
            if lyr.id == target_layer_id and lyr.asset_id:
                target_asset_id = lyr.asset_id
                break

    if not target_asset_id and doc.active_layer_id:
        for lyr in doc.layers:
            if lyr.id == doc.active_layer_id and lyr.asset_id:
                target_asset_id = lyr.asset_id
                break

    if not target_asset_id:
        for lyr in doc.layers:
            if lyr.asset_id:
                target_asset_id = lyr.asset_id
                break

    if not target_asset_id and edit_session.source_asset_id:
        target_asset_id = edit_session.source_asset_id

    if target_asset_id:
        asset = await db.get(Asset, target_asset_id)
        storage_key = (
            asset.storage_key
            if asset and asset.user_id == edit_session.user_id
            else None
        )
        await _commit_if_in_transaction(db)
        if storage_key:
            try:
                return await storage.read_file_bytes(storage_key)
            except FileNotFoundError:
                pass

    # Fallback: synthesize default in-memory canvas image
    await db.commit()
    generated = await provider.run_task(
        VisionTask.GENERATE,
        user_id=edit_session.user_id,
        prompt="Base layer visual",
        width=1024,
        height=1024,
        count=1,
    )
    return cast("list[bytes]", generated.output)[0]


async def _load_reference_images(
    ctx: _WorkerContext,
    raw_ids: object,
) -> list[bytes]:
    """Load reference layer pixels in request order, including hidden layers.

    Args:
        ctx: Active worker execution context.
        raw_ids: Raw `reference_layer_ids` parameter.

    Returns:
        Encoded image bytes for each referenced raster layer.

    Raises:
        ValueError: A referenced layer or its asset is unavailable.
    """
    if not isinstance(raw_ids, list):
        return []
    targets: list[tuple[str, str]] = []
    for raw_id in cast("list[object]", raw_ids)[:4]:
        layer_id = str(raw_id)
        layer = next((item for item in ctx.doc.layers if item.id == layer_id), None)
        if layer is None or layer.asset_id is None:
            raise ValueError(f"Reference layer '{layer_id}' not found")
        asset = await ctx.db.get(Asset, layer.asset_id)
        if asset is None or asset.user_id != ctx.session.user_id:
            raise ValueError(f"Reference layer '{layer_id}' has no accessible asset")
        targets.append((layer_id, asset.storage_key))
    await _commit_if_in_transaction(ctx.db)
    images: list[bytes] = []
    for layer_id, storage_key in targets:
        try:
            images.append(await ctx.storage.read_file_bytes(storage_key))
        except FileNotFoundError as exc:
            raise ValueError(
                f"Reference layer '{layer_id}' image is missing from storage"
            ) from exc
    return images


async def _save_asset(
    ctx: _WorkerContext,
    image_bytes: bytes,
    mime_type: str = "image/png",
) -> Asset:
    """Persist binary image to storage and register new Asset database row.

    Args:
        ctx: Active worker execution context.
        image_bytes: Binary image bytes.
        mime_type: MIME content type.

    Returns:
        Created Asset model.
    """
    meta, blurhash = await asyncio.to_thread(inspect_image_bytes, image_bytes)
    asset_id = uuid.uuid4()
    ext = "png" if "png" in mime_type else "jpg"
    key = f"sessions/{ctx.session_id}/assets/{asset_id}.{ext}"

    await _commit_if_in_transaction(ctx.db)
    await ctx.storage.save_file_bytes(key, image_bytes, mime_type)
    asset = Asset(
        id=asset_id,
        user_id=ctx.session.user_id,
        storage_key=key,
        mime_type=mime_type,
        width=meta.width,
        height=meta.height,
        file_size=len(image_bytes),
        has_alpha=meta.has_alpha,
        blurhash=blurhash,
    )
    ctx.db.add(asset)
    ctx.produced_asset_ids.append(asset_id)
    return asset


async def _load_all_asset_bytes(
    db: AsyncSession,
    storage: StorageService,
    doc: LayerDocument,
    owner_user_id: uuid.UUID,
) -> dict[uuid.UUID, bytes]:
    """Load image bytes for all raster layers in a document.

    Args:
        db: Database session.
        storage: Object storage manager.
        doc: Layer document to inspect.
        owner_user_id: Expected owner of every referenced asset.

    Returns:
        Mapping of asset UUID to file bytes.
    """
    keys_by_id: dict[uuid.UUID, str] = {}
    for layer in doc.layers:
        for asset_id in (layer.asset_id, layer.mask_asset_id):
            if asset_id is None or asset_id in keys_by_id:
                continue
            asset = await db.get(Asset, asset_id)
            if asset and asset.user_id == owner_user_id:
                keys_by_id[asset_id] = asset.storage_key
    await _commit_if_in_transaction(db)
    asset_bytes: dict[uuid.UUID, bytes] = {}
    for asset_id, storage_key in keys_by_id.items():
        with contextlib.suppress(FileNotFoundError):
            asset_bytes[asset_id] = await storage.read_file_bytes(storage_key)
    return asset_bytes


def _cut_and_punch_layer(source_bytes: bytes, mask_bytes: bytes) -> tuple[bytes, bytes]:
    """Extract object pixels using mask and punch a hole into source layer.

    Args:
        source_bytes: Raw source image bytes.
        mask_bytes: Raw mask image bytes where white indicates target object.

    Returns:
        Tuple of (extracted_object_png_bytes, punched_source_png_bytes).
    """
    import pyvips

    src = pyvips.Image.new_from_buffer(source_bytes, "")
    mask = pyvips.Image.new_from_buffer(mask_bytes, "")
    if mask.width != src.width or mask.height != src.height:
        mask = mask.thumbnail_image(
            src.width, height=src.height, size=pyvips.enums.Size.FORCE
        )

    mask_alpha = (
        mask.extract_band(mask.bands - 1) if mask.hasalpha() else mask.extract_band(0)
    )
    if mask_alpha.format != "uchar":
        mask_alpha = mask_alpha.cast("uchar")

    if src.hasalpha():
        src_rgb = src.extract_band(0, n=src.bands - 1)
        src_alpha = src.extract_band(src.bands - 1)
    else:
        src_rgb = src
        src_alpha = (
            pyvips.Image.black(src.width, src.height).new_from_image(255).cast("uchar")
        )

    # Object layer alpha: src_alpha * (mask_alpha / 255.0)
    obj_alpha = ((src_alpha.cast("float") * mask_alpha.cast("float")) / 255.0).cast(
        "uchar"
    )
    obj_img = src_rgb.bandjoin(obj_alpha)
    obj_bytes = bytes(obj_img.write_to_buffer(".png"))

    # Punched source alpha: src_alpha * ((255 - mask_alpha) / 255.0)
    punch_mask = (255 - mask_alpha).cast("uchar")
    punched_alpha = ((src_alpha.cast("float") * punch_mask.cast("float")) / 255.0).cast(
        "uchar"
    )
    punched_img = src_rgb.bandjoin(punched_alpha)
    punched_bytes = bytes(punched_img.write_to_buffer(".png"))

    return obj_bytes, punched_bytes


def _expand_canvas_with_mask(
    source_bytes: bytes,
    cur_w: int,
    cur_h: int,
    target_w: int,
    target_h: int,
) -> tuple[bytes, bytes]:
    """Place source image into an expanded canvas and construct an infill mask.

    Args:
        source_bytes: Flattened image bytes of the current canvas.
        cur_w: Current canvas width.
        cur_h: Current canvas height.
        target_w: Expanded target width.
        target_h: Expanded target height.

    Returns:
        Tuple of (extended_canvas_bytes, border_mask_bytes).
    """
    import pyvips

    src = pyvips.Image.new_from_buffer(source_bytes, "")
    offset_x = max(0, (target_w - cur_w) // 2)
    offset_y = max(0, (target_h - cur_h) // 2)

    if src.hasalpha():
        canvas = pyvips.Image.black(target_w, target_h).new_from_image([0, 0, 0, 0])
    else:
        canvas = pyvips.Image.black(target_w, target_h).new_from_image([0, 0, 0])
    canvas = canvas.insert(src, offset_x, offset_y)
    extended_bytes = bytes(canvas.write_to_buffer(".png"))

    mask = pyvips.Image.black(target_w, target_h).new_from_image(255).cast("uchar")
    inner = pyvips.Image.black(cur_w, cur_h).cast("uchar")
    mask = mask.insert(inner, offset_x, offset_y)
    mask_bytes = bytes(mask.write_to_buffer(".png"))

    return extended_bytes, mask_bytes


def _feather_mask(mask_bytes: bytes) -> bytes:
    """Soften a hard selection mask so an inpaint patch blends into its edges.

    Args:
        mask_bytes: Encoded selection mask.

    Returns:
        Encoded single-band PNG mask with a Gaussian falloff.
    """
    import pyvips

    mask = pyvips.Image.new_from_buffer(mask_bytes, "")
    if not mask.hasalpha() and mask.bands > 1:
        mask = mask.extract_band(0)
    radius = max(2.0, min(mask.width, mask.height) * 0.01)
    feathered = mask.gaussblur(radius)
    return bytes(feathered.write_to_buffer(".png"))


def _normalized_rgb(image: pyvips.Image) -> pyvips.Image:
    """Return a three-band float RGB image in the 0..1 range.

    Args:
        image: Source image with at least one band.

    Returns:
        Normalized three-band float image.
    """
    rgb = image.extract_band(0, n=min(image.bands, 3))
    if rgb.bands == 1:
        rgb = rgb.bandjoin([rgb, rgb])
    elif rgb.bands == 2:
        rgb = rgb.extract_band(0).bandjoin([rgb.extract_band(0), rgb.extract_band(0)])
    divisor = {
        "ushort": 65535.0,
        "uint": 4294967295.0,
        "float": 1.0,
        "double": 1.0,
    }.get(str(image.format), 255.0)
    return rgb.cast("float") / divisor


def _mask_alpha(mask: pyvips.Image, width: int, height: int) -> pyvips.Image:
    """Return a float 0..1 alpha image resized to the target dimensions.

    Args:
        mask: Decoded mask image.
        width: Target width in pixels.
        height: Target height in pixels.

    Returns:
        Single-band float mask.
    """
    import pyvips

    if mask.width != width or mask.height != height:
        mask = mask.thumbnail_image(width, height=height, size=pyvips.enums.Size.FORCE)
    alpha = (
        mask.extract_band(mask.bands - 1) if mask.hasalpha() else mask.extract_band(0)
    )
    divisor = {
        "ushort": 65535.0,
        "uint": 4294967295.0,
        "float": 1.0,
        "double": 1.0,
    }.get(str(mask.format), 255.0)
    return alpha.cast("float") / divisor


def _masked_means(
    image: pyvips.Image, weight: pyvips.Image
) -> tuple[list[float], float] | None:
    """Compute per-band means and luminance spread over a weighted region.

    Args:
        image: Normalized RGB image.
        weight: Float mask in 0..1 selecting the region.

    Returns:
        Per-band means and luminance standard deviation, or None when empty.
    """
    total = weight.avg()
    if total <= 1e-6:
        return None
    bands = image.bandsplit()
    means = [((band * weight).avg() / total) for band in bands]
    lum = bands[0] * 0.2126 + bands[1] * 0.7152 + bands[2] * 0.0722
    mean_lum = (lum * weight).avg() / total
    variance = ((lum * lum * weight).avg() / total) - mean_lum * mean_lum
    return means, variance**0.5 if variance > 0 else 0.0


def _estimate_inpaint_adjustments(
    source_bytes: bytes,
    output_bytes: bytes,
    mask_bytes: bytes,
) -> ColorAdjustments:
    """Estimate color-match adjustments between an inpaint patch and its source.

    Args:
        source_bytes: Original layer image bytes.
        output_bytes: Provider inpaint output bytes.
        mask_bytes: Selection mask bytes identifying the inpainted region.

    Returns:
        Bounded non-destructive adjustments; zero when the images are unusable.
    """
    import pyvips

    try:
        source = pyvips.Image.new_from_buffer(source_bytes, "")
        output = pyvips.Image.new_from_buffer(output_bytes, "")
        mask = pyvips.Image.new_from_buffer(mask_bytes, "")
        if source.width != output.width or source.height != output.height:
            source = source.thumbnail_image(
                output.width,
                height=output.height,
                size=pyvips.enums.Size.FORCE,
            )
        alpha = _mask_alpha(mask, output.width, output.height)
        patch_stats = _masked_means(
            _normalized_rgb(output), (alpha > 0.5).cast("float")
        )
        source_stats = _masked_means(
            _normalized_rgb(source), (alpha < 0.05).cast("float")
        )
        if patch_stats is None or source_stats is None:
            return ColorAdjustments()

        patch_means, patch_std = patch_stats
        source_means, source_std = source_stats
        patch_lum = (
            patch_means[0] * 0.2126 + patch_means[1] * 0.7152 + patch_means[2] * 0.0722
        )
        source_lum = (
            source_means[0] * 0.2126
            + source_means[1] * 0.7152
            + source_means[2] * 0.0722
        )
        exposure = 0.0
        if patch_lum > 1e-3 and source_lum > 1e-3:
            from math import log2

            exposure = log2(source_lum / patch_lum)
        contrast = 0.0
        if patch_std > 1e-3 and source_std > 1e-3:
            contrast = source_std / patch_std - 1.0
        temperature = (
            (source_means[0] - source_means[2]) - (patch_means[0] - patch_means[2])
        ) / 0.3

        def bound(value: float) -> float:
            return max(-0.35, min(0.35, value))

        return ColorAdjustments(
            exposure=bound(exposure),
            contrast=bound(contrast),
            temperature=bound(temperature),
        )
    except Exception:
        return ColorAdjustments()


def _prepare_inpaint_patch(
    source_bytes: bytes,
    output_bytes: bytes,
    mask_bytes: bytes,
) -> tuple[bytes, ColorAdjustments]:
    """Build the feathered mask and color-match adjustments for an inpaint patch.

    Args:
        source_bytes: Original layer image bytes.
        output_bytes: Provider inpaint output bytes.
        mask_bytes: Selection mask bytes.

    Returns:
        Feathered mask PNG bytes and bounded color adjustments.
    """
    return (
        _feather_mask(mask_bytes),
        _estimate_inpaint_adjustments(source_bytes, output_bytes, mask_bytes),
    )


def _fit_canvas(image_data: bytes, width: int, height: int) -> bytes:
    """Resize a generated image to the exact canvas size.

    Args:
        image_data: Encoded provider output.
        width: Required output width.
        height: Required output height.

    Returns:
        PNG bytes at the requested dimensions.
    """
    import pyvips

    image = pyvips.Image.new_from_buffer(image_data, "")
    if image.width == width and image.height == height:
        return image_data
    resized = image.thumbnail_image(width, height=height, size=pyvips.enums.Size.FORCE)
    return bytes(resized.write_to_buffer(".png"))


async def _advance_parent_plan(db: AsyncSession, tool_run: ToolRun) -> None:
    """Advance the plan that owns a finished tool run, if one exists.

    The import is local because `plan_svc` imports this module's event helper.

    Args:
        db: Database session.
        tool_run: Finished tool run.
    """
    if tool_run.plan_id is None:
        return
    from app.services.plan_svc import PlanService

    await PlanService.advance_after_tool_run(db, tool_run)


async def _resume_session_plans(db: AsyncSession, session_id: uuid.UUID) -> None:
    """Advance plans waiting on a session whose run just settled.

    The import is local because `plan_svc` imports this module's event helper.

    Args:
        db: Database session.
        session_id: Session whose execution slot was just released.
    """
    from app.services.plan_svc import resume_session_plans

    try:
        await resume_session_plans(db, session_id)
    except Exception:
        logger.exception("Failed to resume plans for session %s", session_id)


class _RunStoppedError(Exception):
    """A run is no longer allowed to write worker results."""

    def __init__(self, status: str) -> None:
        self.status = status


async def _lock_running_run(db: AsyncSession, run_id: uuid.UUID) -> ToolRun:
    """Lock and refresh the run before a worker transaction writes results.

    Returns:
        The locked running `ToolRun` instance.

    Raises:
        _RunStoppedError: The run is no longer running or does not exist.
    """
    result = await db.execute(
        select(ToolRun)
        .where(ToolRun.id == run_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    run = result.scalar_one_or_none()
    if run is None or run.status != "running":
        raise _RunStoppedError(run.status if run is not None else "missing")
    return run


async def _fail_run(
    db: AsyncSession,
    run_uuid: uuid.UUID,
    tool_run: ToolRun,
    error_code: ErrorCode,
    message: str,
    error_params: dict[str, Any] | None = None,
    trace: dict[str, Any] | None = None,
) -> str | None:
    """Persist a terminal failure unless the run was already stopped.

    Args:
        db: Database session.
        run_uuid: Run identifier to lock and refresh.
        tool_run: Run instance to mutate.
        error_code: Stable error code to record.
        message: Human-readable failure message.
        error_params: Structured parameters for the failure.
        trace: Optional execution trace to persist with the failure.

    Returns:
        The observed terminal status when the run may not be written, else None.
    """
    await db.rollback()
    try:
        await _lock_running_run(db, run_uuid)
    except _RunStoppedError as stopped:
        await db.rollback()
        return stopped.status
    tool_run.status = "failed"
    tool_run.error_message = message
    tool_run.error_code = error_code
    tool_run.error_params = error_params or {}
    if trace is not None:
        tool_run.result_data = {**(tool_run.result_data or {}), "trace": trace}
    tool_run.finished_at = datetime.now(UTC)
    await db.commit()
    return None


@dataclass(slots=True)
class _WorkerContext:
    """Encapsulates context required for executing a single worker tool job."""

    db: AsyncSession
    storage: StorageService
    redis: aioredis.Redis
    provider: BaseVisionProvider
    session: EditSession
    doc: LayerDocument
    current_rev: Revision | None
    run_uuid: uuid.UUID
    session_id: str
    tool_run_id: str
    tool_name: str
    input_params: dict[str, Any]
    tool_run: ToolRun
    started_at: datetime
    provider_attempts: list[ProviderAttempt] = field(default_factory=list)
    provider_cost: float = 0.0
    provider_sources: list[str] = field(default_factory=list)
    fallback_reasons: list[str] = field(default_factory=list)
    produced_asset_ids: list[uuid.UUID] = field(default_factory=list)
    committed_revision_ids: list[uuid.UUID] = field(default_factory=list)
    cache_redis: aioredis.Redis | None = None

    async def run_provider(
        self,
        task: VisionTask,
        **kwargs: Any,  # ruff: ignore[any-type]
    ) -> TaskResult:
        """Release the DB connection, then call the provider under the user limit.

        Every call appends its attempt records and cost to this context so the
        finished run can persist one trace without touching hot-path I/O.

        Args:
            task: Visual task to execute.
            **kwargs: Task-specific provider arguments.

        Returns:
            Provider result with provenance.
        """
        await self.db.commit()
        result = await self.provider.run_task(
            task, user_id=self.session.user_id, **kwargs
        )
        self.provider_attempts.extend(result.attempts)
        self.provider_cost += result.cost
        self.provider_sources.append(result.source)
        if result.fallback_reason:
            self.fallback_reasons.append(result.fallback_reason)
        return result

    def trace_payload(self, finished_at: datetime) -> dict[str, Any]:
        """Build the persisted execution trace for this run.

        Args:
            finished_at: Timestamp when the run reached a terminal status.

        Returns:
            JSON-serializable trace summary with bounded attempt records.
        """
        attempts = self.provider_attempts[:MAX_TRACE_ATTEMPTS]
        return {
            "tool_run_id": self.tool_run_id,
            "tool_name": self.tool_name,
            "started_at": self.started_at.isoformat(),
            "finished_at": finished_at.isoformat(),
            "duration_ms": int((finished_at - self.started_at).total_seconds() * 1000),
            "cost": round(self.provider_cost, 6),
            "source": self.provider_sources[-1] if self.provider_sources else None,
            "sources": list(dict.fromkeys(self.provider_sources)),
            "fallback_reason": (
                self.fallback_reasons[-1] if self.fallback_reasons else None
            ),
            "attempts": [asdict(attempt) for attempt in attempts],
            "attempts_truncated": len(self.provider_attempts) > MAX_TRACE_ATTEMPTS,
        }


async def _update_progress(
    ctx: _WorkerContext,
    progress: int,
) -> None:
    """Record monotonic progress in the database and publish an SSE progress event.

    Args:
        ctx: Active worker execution context.
        progress: Progress percentage between 0 and 100.
    """
    await _lock_running_run(ctx.db, ctx.run_uuid)
    ctx.tool_run.progress = progress
    await ctx.db.commit()
    await publish_session_event(
        ctx.redis,
        ctx.session_id,
        {
            "event_type": "progress",
            "session_id": ctx.session_id,
            "tool_run_id": ctx.tool_run_id,
            "tool_name": ctx.tool_name,
            "progress": progress,
            "status": "running",
        },
    )


async def _commit_new_revision(
    ctx: _WorkerContext,
    action_summary: str,
) -> uuid.UUID:
    """Commit a new Revision only when the session still matches the task base.

    Args:
        ctx: Active worker execution context.
        action_summary: Human-readable revision action summary.

    Returns:
        UUID of the newly created Revision.

    Raises:
        RevisionConflictError: The session advanced past the task's base revision.
    """
    await _lock_running_run(ctx.db, ctx.run_uuid)
    base_revision_id = ctx.current_rev.id if ctx.current_rev is not None else None
    try:
        new_rev = await commit_revision(
            ctx.db,
            session_id=ctx.session.id,
            base_revision_id=base_revision_id,
            document=ctx.doc,
            action_summary=action_summary,
        )
    except RevisionConflictError:
        # Keep the produced asset rows even though the document result is stale.
        await ctx.db.commit()
        raise
    ctx.committed_revision_ids.append(new_rev.id)
    return new_rev.id


def _provenance(result: TaskResult) -> dict[str, Any]:
    """Extract provider provenance fields for a tool run result.

    Args:
        result: Provider task result.

    Returns:
        Source, fallback reason, and cost ready to merge into result metadata.
    """
    return {
        "source": result.source,
        "fallback_reason": result.fallback_reason,
        "cost": result.cost,
    }


async def _add_layer(
    ctx: _WorkerContext,
    *,
    name: str,
    role: Literal["base", "subject", "background", "object", "text"],
    asset_id: uuid.UUID,
    action_summary: str,
    provenance: dict[str, Any],
) -> uuid.UUID:
    """Append a raster layer, activate it, and commit the resulting revision.

    Args:
        ctx: Active worker execution context.
        name: Layer display name.
        role: Layer semantic role.
        asset_id: Asset mounted by the new layer.
        action_summary: Human-readable revision action summary.
        provenance: Provider provenance merged into the run result.

    Returns:
        UUID of the newly created Revision.
    """
    new_layer = LayerNode(
        name=name,
        kind="raster",
        role=role,
        asset_id=asset_id,
        z_index=len(ctx.doc.layers),
    )
    ctx.doc.layers.append(new_layer)
    ctx.doc.active_layer_id = new_layer.id
    new_rev_id = await _commit_new_revision(ctx, action_summary)
    ctx.tool_run.result_data = {
        "new_asset_id": str(asset_id),
        "new_revision_id": str(new_rev_id),
        **provenance,
    }
    return new_rev_id


def _resolve_document_layer(
    doc: LayerDocument, input_params: dict[str, Any]
) -> LayerNode | None:
    """Resolve the raster layer a tool should operate on.

    Args:
        doc: Current document snapshot.
        input_params: Tool arguments that may name a layer.

    Returns:
        The requested layer, the active layer, or the first raster layer.
    """
    layer_id = input_params.get("layer_id")
    if layer_id:
        for layer in doc.layers or []:
            if layer.id == layer_id and layer.asset_id:
                return layer
    source_asset_id = input_params.get("source_asset_id")
    if source_asset_id:
        for layer in doc.layers or []:
            if layer.asset_id and str(layer.asset_id) == str(source_asset_id):
                return layer
    if doc.active_layer_id:
        for layer in doc.layers or []:
            if layer.id == doc.active_layer_id and layer.asset_id:
                return layer
    for layer in doc.layers or []:
        if layer.asset_id:
            return layer
    return None


def _replace_decomposed_layers(
    doc: LayerDocument,
    source_layer: LayerNode | None,
    background: LayerNode,
    subject: LayerNode,
) -> None:
    """Replace only the decomposed source layer and preserve all others.

    Args:
        doc: Document to mutate.
        source_layer: Layer being decomposed, when it exists in the document.
        background: Repaired background layer to insert at the source position.
        subject: Subject layer to insert above the background.
    """
    ordered = sorted(doc.layers or [], key=lambda layer: layer.z_index or 0)
    source_index = next(
        (
            index
            for index, layer in enumerate(ordered)
            if source_layer is not None and layer.id == source_layer.id
        ),
        None,
    )
    remaining = [
        layer
        for layer in ordered
        if source_layer is None or layer.id != source_layer.id
    ]
    insert_at = source_index if source_index is not None else len(remaining)
    remaining[insert_at:insert_at] = [background, subject]
    for position, layer in enumerate(remaining):
        layer.z_index = position
    doc.layers = remaining
    doc.active_layer_id = subject.id


async def _run_generate_image(ctx: _WorkerContext) -> None:
    """Execute text-to-image synthesis saving candidates.

    Raises:
        ValueError: If image generation returns no candidates.
    """
    prompt = str(ctx.input_params.get("prompt", "AI generated visual"))
    count = int(ctx.input_params.get("count", 1))
    width = int(ctx.input_params.get("width", 1024))
    height = int(ctx.input_params.get("height", 1024))

    await _update_progress(ctx, 40)
    task_result = await ctx.run_provider(
        VisionTask.GENERATE,
        prompt=prompt,
        width=width,
        height=height,
        count=count,
        reference_images=await _load_reference_images(
            ctx, ctx.input_params.get("reference_layer_ids")
        ),
    )
    images = cast("list[bytes]", task_result.output)
    if not images:
        raise ValueError("Image generation returned no candidates")

    await _update_progress(ctx, 75)
    await _lock_running_run(ctx.db, ctx.run_uuid)
    generated_asset_ids: list[str] = []
    for img_data in images:
        asset = await _save_asset(ctx, img_data)
        generated_asset_ids.append(str(asset.id))

    existing = ctx.session.candidate_asset_ids or []
    ctx.session.candidate_asset_ids = existing + [
        uuid.UUID(aid) for aid in generated_asset_ids
    ]
    ctx.tool_run.result_data = {
        "generated_asset_ids": generated_asset_ids,
        **_provenance(task_result),
    }


async def _run_remove_background(ctx: _WorkerContext) -> None:
    """Execute background removal preserving foreground subject.

    Raises:
        LayerLockedError: When the source layer is locked.
    """
    source_layer = _resolve_document_layer(ctx.doc, ctx.input_params)
    if source_layer is not None and source_layer.locked:
        raise LayerLockedError(source_layer.id)
    base_bytes = await _get_base_image_bytes(
        ctx.db, ctx.storage, ctx.provider, ctx.session, ctx.doc, ctx.input_params
    )
    await _update_progress(ctx, 50)
    task_result = await ctx.run_provider(
        VisionTask.REMOVE_BACKGROUND, image_data=base_bytes
    )
    cutout_bytes = cast("bytes", task_result.output)

    await _update_progress(ctx, 80)
    await _lock_running_run(ctx.db, ctx.run_uuid)
    asset = await _save_asset(ctx, cutout_bytes)
    if source_layer is not None:
        source_layer.visible = False
    await _add_layer(
        ctx,
        name="Foreground Cutout",
        role="subject",
        asset_id=asset.id,
        action_summary="Removed background",
        provenance=_provenance(task_result),
    )


def _drop_ocr_text_layers(doc: LayerDocument) -> None:
    """Remove text layers produced by a previous OCR extraction.

    Args:
        doc: Document to mutate.
    """
    doc.layers = [
        layer
        for layer in doc.layers or []
        if not (layer.kind == "text" and is_ocr_source_hash(layer.source_hash))
    ]


def _ocr_text_layers(
    doc: LayerDocument,
    boxes: list[dict[str, Any]],
    source_width: int,
    source_height: int,
    revision_id: str | None,
    colors: list[str],
) -> list[LayerNode]:
    """Build editable text layers from source-pixel OCR boxes.

    Args:
        doc: Document whose canvas receives the layers.
        boxes: Normalized source-pixel text boxes.
        source_width: Source image width.
        source_height: Source image height.
        revision_id: Base revision used for the provenance hash.
        colors: Sampled text colors aligned with `boxes`.

    Returns:
        Text layers positioned in canvas coordinates.
    """
    scaled = scale_text_boxes(
        boxes,
        source_width,
        source_height,
        doc.canvas_width,
        doc.canvas_height,
    )
    layers: list[LayerNode] = []
    for index, box in enumerate(scaled):
        font_size = max(10, min(1000, round(float(box["height"]) * 0.8)))
        text = str(box["text"])
        layers.append(
            LayerNode(
                name=text[:12] or f"Text {index + 1}",
                kind="text",
                role="text",
                text_content=text,
                font_family="Inter",
                font_size=font_size,
                font_color=colors[index] if index < len(colors) else "#FFFFFF",
                transform=Transform2D(x=float(box["x"]), y=float(box["y"])),
                z_index=0,
                source_hash=ocr_source_hash(revision_id, box, index),
            )
        )
    return layers


async def _run_decompose_layers(ctx: _WorkerContext) -> None:
    """Execute semantic decomposition with optional editable text layers.

    Raises:
        OcrProviderUnavailableError: When text extraction has no real OCR provider.
        ProviderTimeoutError: When an upstream task exceeds its deadline.
        ProviderRateLimitedError: When every upstream attempt is rate limited.
    """
    include_text = bool(ctx.input_params.get("include_text", False))
    base_bytes = await _get_base_image_bytes(
        ctx.db, ctx.storage, ctx.provider, ctx.session, ctx.doc, ctx.input_params
    )
    source_width = 0
    source_height = 0
    await _update_progress(ctx, 15)
    task_result = await ctx.run_provider(
        VisionTask.DECOMPOSE_LAYERS, image_data=base_bytes
    )
    _reject_mock_in_strict(ctx.provider, task_result)
    layers_dict = cast("dict[str, bytes]", task_result.output)
    subject_bytes = layers_dict["subject"]
    background_bytes = layers_dict["background"]
    simulated = task_result.source == "mock"
    text_boxes: list[dict[str, Any]] = []
    ocr_result: TaskResult | None = None

    if include_text:
        source_meta, _ = inspect_image_bytes(base_bytes)
        source_width, source_height = source_meta.width, source_meta.height
        await _update_progress(ctx, 55)
        try:
            ocr_result = await ctx.run_provider(VisionTask.OCR, image_data=base_bytes)
        except (ProviderTimeoutError, ProviderRateLimitedError):
            raise
        except ProviderUnavailableError as exc:
            raise OcrProviderUnavailableError(exc.reason) from exc
        if ocr_result.source == "mock":
            raise OcrProviderUnavailableError("No real OCR provider is configured")
        raw_boxes = cast("list[dict[str, Any]]", ocr_result.output)
        text_boxes = sort_text_boxes(
            normalize_text_boxes(raw_boxes, source_width, source_height)
        )
        if text_boxes:
            await _update_progress(ctx, 70)
            text_mask = await asyncio.to_thread(
                text_mask_png, text_boxes, source_width, source_height
            )
            subject_bytes = await asyncio.to_thread(
                punch_alpha, subject_bytes, text_mask
            )
            inpaint_result = await ctx.run_provider(
                VisionTask.INPAINT,
                image_data=background_bytes,
                mask_data=text_mask,
                prompt="Remove the text and repair the background naturally.",
            )
            _reject_mock_in_strict(ctx.provider, inpaint_result)
            background_bytes = cast("bytes", inpaint_result.output)
            simulated = simulated or inpaint_result.source == "mock"
        await _update_progress(ctx, 85)

    await _lock_running_run(ctx.db, ctx.run_uuid)
    bg_asset = await _save_asset(
        ctx,
        background_bytes,
    )
    fg_asset = await _save_asset(
        ctx,
        subject_bytes,
    )

    bg_layer = LayerNode(
        name="Background",
        kind="raster",
        role="background",
        asset_id=bg_asset.id,
        z_index=0,
        simulated=simulated,
    )
    fg_layer = LayerNode(
        name="Subject",
        kind="raster",
        role="subject",
        asset_id=fg_asset.id,
        z_index=1,
        simulated=simulated,
    )
    if include_text:
        _drop_ocr_text_layers(ctx.doc)
    _replace_decomposed_layers(
        ctx.doc,
        _resolve_document_layer(ctx.doc, ctx.input_params),
        bg_layer,
        fg_layer,
    )
    text_layers: list[LayerNode] = []
    if text_boxes:
        colors = await asyncio.to_thread(sample_text_colors, base_bytes, text_boxes)
        text_layers = _ocr_text_layers(
            ctx.doc,
            text_boxes,
            source_width,
            source_height,
            str(ctx.current_rev.id) if ctx.current_rev else None,
            colors,
        )
        ctx.doc.layers.extend(text_layers)
        for position, layer in enumerate(ctx.doc.layers or []):
            layer.z_index = position

    new_rev_id = await _commit_new_revision(ctx, "Decomposed layers")
    ctx.tool_run.result_data = {
        "subject_asset_id": str(fg_asset.id),
        "background_asset_id": str(bg_asset.id),
        "new_revision_id": str(new_rev_id),
        "text_layer_ids": [layer.id for layer in text_layers],
        "text_count": len(text_layers),
        "ocr_source": ocr_result.source if ocr_result is not None else None,
        "ocr_fallback_reason": (
            ocr_result.fallback_reason if ocr_result is not None else None
        ),
        **_provenance(task_result),
    }


async def _segment_with_prompt(
    ctx: _WorkerContext,
    image_data: bytes,
    prompt_text: str,
) -> TaskResult:
    """Segment a described region, grounding the prompt for point-only providers.

    Args:
        ctx: Active worker execution context.
        image_data: Source image bytes.
        prompt_text: Text description of the region to isolate.

    Returns:
        Provider result carrying a non-empty mask requirement.

    Raises:
        SelectionGroundingFailedError: When the VLM cannot localize the target.
    """
    try:
        return await ctx.run_provider(
            VisionTask.SEGMENT,
            image_data=image_data,
            points=[],
            prompt=prompt_text,
        )
    except PromptUnsupportedError:
        bbox = await ground_region(image_data, prompt_text)
        if bbox is None:
            raise SelectionGroundingFailedError(prompt_text) from None
        meta, _ = await asyncio.to_thread(inspect_image_bytes, image_data)
        points = bbox_to_points(bbox, meta.width, meta.height)
        return await ctx.run_provider(
            VisionTask.SEGMENT,
            image_data=image_data,
            points=points,
            prompt=None,
        )


async def _run_select_region_by_prompt(ctx: _WorkerContext) -> None:
    """Execute text-guided segmentation, saving mask and updating active selection.

    Raises:
        ValueError: If prompt is empty.
        SelectionEmptyError: If the provider returns an all-zero mask.
    """
    base_bytes = await _get_base_image_bytes(
        ctx.db, ctx.storage, ctx.provider, ctx.session, ctx.doc, ctx.input_params
    )
    prompt_text = str(ctx.input_params.get("prompt", "")).strip()
    if not prompt_text:
        raise ValueError("Prompt must not be empty for select_region_by_prompt")

    await _update_progress(ctx, 40)
    task_result = await _segment_with_prompt(ctx, base_bytes, prompt_text)
    _reject_mock_in_strict(ctx.provider, task_result)
    mask_bytes = cast("bytes", task_result.output)
    if not await asyncio.to_thread(mask_has_selection, mask_bytes):
        raise SelectionEmptyError(prompt_text)

    await _update_progress(ctx, 75)
    await _lock_running_run(ctx.db, ctx.run_uuid)
    mask_asset = await _save_asset(
        ctx,
        mask_bytes,
        mime_type="image/png",
    )

    if ctx.current_rev:
        await SelectionService(ctx.cache_redis or ctx.redis).commit(
            ctx.session.id,
            ctx.current_rev.id,
            mask_asset.id,
            simulated=task_result.source == "mock",
        )

    ctx.tool_run.result_data = {
        "mask_asset_id": str(mask_asset.id),
        **_provenance(task_result),
    }


def _extraction_digest(layer_id: str, mask_id: uuid.UUID) -> str:
    """Compute the stable digest identifying one extraction.

    Returns:
        First 16 hex characters of the source layer and mask digest.
    """
    # Layer id stays stable when the source asset is replaced by its punched
    # version, so a repeat run resolves to the same digest.
    return hashlib.sha256(f"{layer_id}:{mask_id}".encode()).hexdigest()[:16]


async def _reuse_extracted_layer(ctx: _WorkerContext, source_hash: str) -> bool:
    """Return an existing extracted layer instead of creating a duplicate.

    Returns:
        Whether an existing layer satisfied the request.
    """
    existing = next(
        (layer for layer in ctx.doc.layers if layer.source_hash == source_hash),
        None,
    )
    if existing is None:
        return False
    await _lock_running_run(ctx.db, ctx.run_uuid)
    ctx.tool_run.result_data = {
        "new_layer_id": existing.id,
        "source_hash": source_hash,
        "new_revision_id": str(ctx.current_rev.id) if ctx.current_rev else None,
        "reused": True,
    }
    return True


async def _run_extract_object_to_layer(ctx: _WorkerContext) -> None:
    """Extract object to a new layer with appearance inheritance and idempotency.

    Raises:
        ValueError: If layer is missing, invalid, or mask resolution fails.
    """
    target_layer_id = ctx.input_params.get("layer_id")
    target_layer = next(
        (layer for layer in ctx.doc.layers if layer.id == target_layer_id), None
    )
    if not target_layer:
        raise ValueError(f"Target layer '{target_layer_id}' not found")

    if target_layer.kind != "raster" or not target_layer.asset_id:
        raise ValueError("Source layer must be a raster layer with an asset")

    if target_layer.role == "object":
        raise ValueError("Source layer is already an extracted object layer")

    # Resolve mask asset or prompt
    mask_id = await resolve_mask_asset_id(
        ctx.cache_redis or ctx.redis,
        ctx.session.id,
        ctx.current_rev.id if ctx.current_rev else None,
        ctx.input_params.get("mask_asset_id"),
    )

    # A resolved mask lets a repeated extraction short-circuit before reading
    # the (already punched) source pixels.
    if mask_id and await _reuse_extracted_layer(
        ctx, _extraction_digest(target_layer.id, mask_id)
    ):
        return

    src_asset = await ctx.db.get(Asset, target_layer.asset_id)
    if not src_asset or src_asset.user_id != ctx.session.user_id:
        raise ValueError("Source layer asset not found")
    src_storage_key = src_asset.storage_key
    await _commit_if_in_transaction(ctx.db)
    source_bytes = await ctx.storage.read_file_bytes(src_storage_key)

    mask_bytes: bytes | None = None
    task_result_source = "local"
    task_fallback = None
    task_cost = 0.0

    if mask_id:
        mask_asset = await ctx.db.get(Asset, mask_id)
        if mask_asset and mask_asset.user_id == ctx.session.user_id:
            mask_storage_key = mask_asset.storage_key
            await _commit_if_in_transaction(ctx.db)
            with contextlib.suppress(FileNotFoundError):
                mask_bytes = await ctx.storage.read_file_bytes(mask_storage_key)

    if not mask_bytes and ctx.input_params.get("prompt"):
        prompt_hint = str(ctx.input_params["prompt"]).strip()
        if prompt_hint:
            await _update_progress(ctx, 30)
            seg_result = await ctx.run_provider(
                VisionTask.SEGMENT,
                image_data=source_bytes,
                points=[],
                prompt=prompt_hint,
            )
            _reject_mock_in_strict(ctx.provider, seg_result)
            mask_bytes = cast("bytes", seg_result.output)
            task_result_source = seg_result.source
            task_fallback = seg_result.fallback_reason
            task_cost = seg_result.cost
            seg_asset = await _save_asset(
                ctx,
                mask_bytes,
                mime_type="image/png",
            )
            mask_id = seg_asset.id

    if not mask_bytes or not mask_id:
        raise ValueError("No mask provided or found for object extraction")

    source_hash = _extraction_digest(target_layer.id, mask_id)

    await _update_progress(ctx, 50)
    obj_bytes, punched_bytes = await asyncio.to_thread(
        _cut_and_punch_layer, source_bytes, mask_bytes
    )

    await _update_progress(ctx, 75)
    await _lock_running_run(ctx.db, ctx.run_uuid)
    obj_asset = await _save_asset(ctx, obj_bytes)
    punched_asset = await _save_asset(
        ctx,
        punched_bytes,
    )

    target_layer.asset_id = punched_asset.id

    new_layer = LayerNode(
        name=f"{target_layer.name} (Object)",
        kind="raster",
        role="object",
        asset_id=obj_asset.id,
        source_hash=source_hash,
        transform=target_layer.transform.model_copy(deep=True),
        opacity=target_layer.opacity,
        adjustments=target_layer.adjustments.model_copy(deep=True),
        z_index=target_layer.z_index + 1,
        simulated=task_result_source == "mock",
    )

    for layer in ctx.doc.layers:
        if layer.z_index > target_layer.z_index and layer.id != target_layer.id:
            layer.z_index += 1

    target_idx = ctx.doc.layers.index(target_layer)
    ctx.doc.layers.insert(target_idx + 1, new_layer)
    ctx.doc.active_layer_id = new_layer.id

    new_rev_id = await _commit_new_revision(ctx, "Extracted object to layer")
    ctx.tool_run.result_data = {
        "new_layer_id": str(new_layer.id),
        "object_asset_id": str(obj_asset.id),
        "punched_asset_id": str(punched_asset.id),
        "new_revision_id": str(new_rev_id),
        "source_hash": source_hash,
        "source": task_result_source,
        "fallback_reason": task_fallback,
        "cost": task_cost,
    }


async def _run_inpaint(ctx: _WorkerContext) -> None:
    """Execute generative inpainting inside masked selection.

    Raises:
        ValueError: If a selection-editing tool has no resolvable mask bytes.
        SelectionEmptyError: If the resolved mask selects no pixel.
    """
    base_bytes = await _get_base_image_bytes(
        ctx.db, ctx.storage, ctx.provider, ctx.session, ctx.doc, ctx.input_params
    )
    prompt = str(ctx.input_params.get("prompt") or "").strip()
    if not prompt:
        prompt = (
            "Remove the selected object and fill the area with a natural "
            "background that matches its surroundings."
        )
    mask_id = await resolve_mask_asset_id(
        ctx.cache_redis or ctx.redis,
        ctx.session.id,
        ctx.current_rev.id if ctx.current_rev else None,
        ctx.input_params.get("mask_asset_id"),
    )
    mask_bytes: bytes | None = None
    if mask_id:
        mask_asset = await ctx.db.get(Asset, mask_id)
        if mask_asset and mask_asset.user_id == ctx.session.user_id:
            mask_storage_key = mask_asset.storage_key
            await _commit_if_in_transaction(ctx.db)
            try:
                mask_bytes = await ctx.storage.read_file_bytes(mask_storage_key)
            except FileNotFoundError:
                mask_bytes = None

    if not mask_bytes:
        if ctx.tool_name in {"erase_selection", "replace_selection"}:
            raise ValueError(f"Tool '{ctx.tool_name}' requires a valid selection mask")
        raise SelectionEmptyError(prompt)
    if not await asyncio.to_thread(mask_has_selection, mask_bytes):
        raise SelectionEmptyError(prompt)

    await _update_progress(ctx, 50)

    task_result = await ctx.run_provider(
        VisionTask.INPAINT,
        image_data=base_bytes,
        mask_data=mask_bytes,
        prompt=prompt,
        reference_images=await _load_reference_images(
            ctx, ctx.input_params.get("reference_layer_ids")
        ),
    )
    out_bytes = cast("bytes", task_result.output)

    await _update_progress(ctx, 80)
    feathered_bytes, adjustments = await asyncio.to_thread(
        _prepare_inpaint_patch, base_bytes, out_bytes, mask_bytes
    )
    await _lock_running_run(ctx.db, ctx.run_uuid)
    asset = await _save_asset(ctx, out_bytes)
    mask_asset = await _save_asset(ctx, feathered_bytes)

    target_layer = _resolve_document_layer(ctx.doc, ctx.input_params)
    top_z = max((layer.z_index for layer in ctx.doc.layers), default=-1)
    patch_layer = LayerNode(
        name="Inpaint Patch",
        kind="raster",
        role="object",
        asset_id=asset.id,
        mask_asset_id=mask_asset.id,
        z_index=top_z + 1,
        transform=(
            target_layer.transform.model_copy(deep=True)
            if target_layer is not None
            else Transform2D()
        ),
        adjustments=adjustments,
        simulated=task_result.source == "mock",
    )
    ctx.doc.layers.append(patch_layer)
    ctx.doc.active_layer_id = patch_layer.id
    new_rev_id = await _commit_new_revision(ctx, "Inpainted selection patch")
    ctx.tool_run.result_data = {
        "new_asset_id": str(asset.id),
        "new_layer_id": str(patch_layer.id),
        "mask_asset_id": str(mask_asset.id),
        "new_revision_id": str(new_rev_id),
        **_provenance(task_result),
    }


async def _run_replace_background(ctx: _WorkerContext) -> None:
    """Execute background replacement with foreground cutout and generated backdrop.

    Raises:
        ValueError: If background scene generation returns no images.
    """
    target_layer = None
    target_id = ctx.input_params.get("layer_id")
    if target_id:
        target_layer = next(
            (layer for layer in ctx.doc.layers if layer.id == target_id), None
        )
    if not target_layer and ctx.doc.active_layer_id:
        target_layer = next(
            (layer for layer in ctx.doc.layers if layer.id == ctx.doc.active_layer_id),
            None,
        )
    if not target_layer:
        target_layer = next(
            (
                layer
                for layer in ctx.doc.layers
                if layer.kind == "raster" and layer.asset_id
            ),
            None,
        )

    base_bytes = await _get_base_image_bytes(
        ctx.db, ctx.storage, ctx.provider, ctx.session, ctx.doc, ctx.input_params
    )
    prompt = str(ctx.input_params.get("prompt", "scenic background"))

    await _update_progress(ctx, 30)

    # Step 1: Remove background from foreground
    cutout_result = await ctx.run_provider(
        VisionTask.REMOVE_BACKGROUND, image_data=base_bytes
    )
    cutout_bytes = cast("bytes", cutout_result.output)

    await _update_progress(ctx, 55)
    await _lock_running_run(ctx.db, ctx.run_uuid)
    fg_asset = await _save_asset(ctx, cutout_bytes)

    if target_layer:
        target_layer.asset_id = fg_asset.id
        target_layer.role = "subject"

    # Step 2: Generate new background scene with canvas bounds clamped to 4096
    bg_w = min(max(1, ctx.doc.canvas_width), 4096)
    bg_h = min(max(1, ctx.doc.canvas_height), 4096)
    gen_result = await ctx.run_provider(
        VisionTask.GENERATE,
        prompt=prompt,
        width=bg_w,
        height=bg_h,
        count=1,
        reference_images=await _load_reference_images(
            ctx, ctx.input_params.get("reference_layer_ids")
        ),
    )
    gen_images = cast("list[bytes]", gen_result.output)
    if not gen_images:
        raise ValueError("Background scene generation returned no images")
    bg_bytes = gen_images[0]
    bg_bytes = await asyncio.to_thread(
        _fit_canvas, bg_bytes, ctx.doc.canvas_width, ctx.doc.canvas_height
    )

    await _update_progress(ctx, 80)
    await _lock_running_run(ctx.db, ctx.run_uuid)
    bg_asset = await _save_asset(ctx, bg_bytes)

    for layer in ctx.doc.layers:
        layer.z_index += 1

    bg_layer = LayerNode(
        name="Generated Background",
        kind="raster",
        role="background",
        asset_id=bg_asset.id,
        z_index=0,
    )
    ctx.doc.layers.insert(0, bg_layer)

    new_rev_id = await _commit_new_revision(ctx, "Replaced background scene")
    sources = [s for s in (cutout_result.source, gen_result.source) if s]
    ctx.tool_run.result_data = {
        "foreground_asset_id": str(fg_asset.id),
        "background_asset_id": str(bg_asset.id),
        "new_revision_id": str(new_rev_id),
        "source": ",".join(sources) if sources else "cloud",
        "fallback_reason": (
            cutout_result.fallback_reason or gen_result.fallback_reason
        ),
        "cost": cutout_result.cost + gen_result.cost,
    }


async def _run_relight(ctx: _WorkerContext) -> None:
    """Execute ambient scene relighting."""
    base_bytes = await _get_base_image_bytes(
        ctx.db, ctx.storage, ctx.provider, ctx.session, ctx.doc, ctx.input_params
    )
    prompt = str(ctx.input_params.get("prompt", "studio lighting"))
    await _update_progress(ctx, 50)

    task_result = await ctx.run_provider(
        VisionTask.RELIGHT, image_data=base_bytes, prompt=prompt
    )
    out_bytes = cast("bytes", task_result.output)

    await _update_progress(ctx, 80)
    await _lock_running_run(ctx.db, ctx.run_uuid)
    asset = await _save_asset(ctx, out_bytes)

    await _add_layer(
        ctx,
        name="Relighted Layer",
        role="base",
        asset_id=asset.id,
        action_summary="Relighted scene",
        provenance=_provenance(task_result),
    )


async def _run_outpaint_and_upscale(ctx: _WorkerContext) -> None:
    """Execute canvas extension outpainting and optional upscaling.

    Raises:
        ValueError: If target dimensions scaled exceed maximum canvas size.
    """
    target_w = int(ctx.input_params.get("target_width", ctx.doc.canvas_width))
    target_h = int(ctx.input_params.get("target_height", ctx.doc.canvas_height))
    scale = float(ctx.input_params.get("scale", 1.0))
    prompt = ctx.input_params.get("prompt")
    inpaint_prompt = str(prompt) if prompt else "natural background scenery extension"

    if target_w * scale > 8192 or target_h * scale > 8192:
        raise ValueError("Target dimensions scaled exceed maximum canvas size of 8192")

    await _update_progress(ctx, 25)

    offset_x = max(0, (target_w - ctx.doc.canvas_width) // 2)
    offset_y = max(0, (target_h - ctx.doc.canvas_height) // 2)
    preserved_layers = sorted(
        (
            layer
            for layer in ctx.doc.layers
            if layer.role in {"subject", "object", "text"}
        ),
        key=lambda layer: layer.z_index,
    )
    preserved_ids = {layer.id for layer in preserved_layers}
    base_layers = [layer for layer in ctx.doc.layers if layer.id not in preserved_ids]
    if not base_layers:
        base_layers = list(ctx.doc.layers)
        preserved_layers = []
    render_doc = LayerDocument(
        canvas_width=ctx.doc.canvas_width,
        canvas_height=ctx.doc.canvas_height,
        layers=base_layers,
    )

    asset_bytes_map = await _load_all_asset_bytes(
        ctx.db, ctx.storage, render_doc, ctx.session.user_id
    )
    # Release the pooled connection before rendering and provider calls.
    await ctx.db.commit()
    flattened_bytes = await asyncio.to_thread(
        render_document, render_doc, asset_bytes_map, scale=1.0
    )

    extended_bytes, mask_bytes = await asyncio.to_thread(
        _expand_canvas_with_mask,
        flattened_bytes,
        ctx.doc.canvas_width,
        ctx.doc.canvas_height,
        target_w,
        target_h,
    )

    await _update_progress(ctx, 50)
    inpaint_result = await ctx.run_provider(
        VisionTask.INPAINT,
        image_data=extended_bytes,
        mask_data=mask_bytes,
        prompt=inpaint_prompt,
    )
    inpainted_bytes = cast("bytes", inpaint_result.output)
    final_bytes = inpainted_bytes
    total_cost = inpaint_result.cost
    sources = [inpaint_result.source]
    fallback = inpaint_result.fallback_reason

    if scale > 1.0:
        await _update_progress(ctx, 75)
        upscale_result = await ctx.run_provider(
            VisionTask.UPSCALE,
            image_data=inpainted_bytes,
            scale=scale,
        )
        final_bytes = cast("bytes", upscale_result.output)
        total_cost += upscale_result.cost
        sources.append(upscale_result.source)
        if upscale_result.fallback_reason:
            fallback = upscale_result.fallback_reason

    final_w = round(target_w * scale)
    final_h = round(target_h * scale)

    await _update_progress(ctx, 90)
    await _lock_running_run(ctx.db, ctx.run_uuid)
    final_asset = await _save_asset(ctx, final_bytes)

    ctx.doc.canvas_width = final_w
    ctx.doc.canvas_height = final_h
    base_layer = LayerNode(
        name="Outpainted Base",
        kind="raster",
        role="base",
        asset_id=final_asset.id,
        z_index=0,
    )
    for index, layer in enumerate(preserved_layers, start=1):
        layer.transform.x = (layer.transform.x + offset_x) * scale
        layer.transform.y = (layer.transform.y + offset_y) * scale
        layer.transform.scale_x = min(20.0, layer.transform.scale_x * scale)
        layer.transform.scale_y = min(20.0, layer.transform.scale_y * scale)
        layer.z_index = index
    ctx.doc.layers = [base_layer, *preserved_layers]
    ctx.doc.active_layer_id = base_layer.id

    new_rev_id = await _commit_new_revision(ctx, "Outpainted and upscaled canvas")
    ctx.tool_run.result_data = {
        "new_asset_id": str(final_asset.id),
        "new_revision_id": str(new_rev_id),
        "preserved_layer_ids": [layer.id for layer in preserved_layers],
        "source": ",".join(s for s in sources if s),
        "fallback_reason": fallback,
        "cost": total_cost,
    }


_UPSCALE_SOURCE_MISSING_ERROR = "Upscale requires a raster layer with an image asset"


def _resolve_upscale_target_layer(
    doc: LayerDocument, input_params: dict[str, Any]
) -> LayerNode:
    """Resolve the raster layer to upscale or fail with a stable error.

    Args:
        doc: Current document snapshot.
        input_params: Tool arguments that may specify `layer_id`.

    Returns:
        Target raster layer carrying an asset UUID.

    Raises:
        ValueError: If no matching raster layer with an asset exists.
    """
    raw_layer_id = input_params.get("layer_id")
    if (
        isinstance(raw_layer_id, str)
        and raw_layer_id
        and raw_layer_id != "active_layer"
    ):
        explicit = next(
            (layer for layer in doc.layers or [] if layer.id == raw_layer_id),
            None,
        )
        if explicit is None or explicit.kind != "raster" or explicit.asset_id is None:
            raise ValueError(_UPSCALE_SOURCE_MISSING_ERROR)
        return explicit

    resolved = _resolve_document_layer(doc, input_params)
    if resolved is None or resolved.kind != "raster" or resolved.asset_id is None:
        raise ValueError(_UPSCALE_SOURCE_MISSING_ERROR)
    return resolved


def _apply_upscale_to_document(
    doc: LayerDocument,
    target_layer: LayerNode,
    *,
    new_asset_id: uuid.UUID,
    scale: float,
    simulated: bool = False,
) -> None:
    """Rewrite canvas and layer geometry in place after upscaling one raster layer.

    Args:
        doc: Document snapshot to mutate in place.
        target_layer: Resolved raster layer whose asset was upscaled.
        new_asset_id: Newly saved upscaled asset UUID.
        scale: Upscale multiplier applied to the canvas and target asset.
        simulated: Whether the upscaled asset came from the mock provider.

    Raises:
        ValueError: If the scaled canvas dimensions exceed valid bounds.
    """
    new_width = round(doc.canvas_width * scale)
    new_height = round(doc.canvas_height * scale)
    if new_width <= 0 or new_height <= 0 or new_width > 8192 or new_height > 8192:
        raise ValueError("Scaled canvas dimensions exceed maximum canvas size of 8192")

    doc.canvas_width = new_width
    doc.canvas_height = new_height

    for layer in doc.layers or []:
        layer.transform.x *= scale
        layer.transform.y *= scale
        if layer.id == target_layer.id:
            layer.asset_id = new_asset_id
            layer.simulated = simulated
            if layer.transform.crop is not None:
                layer.transform.crop.x *= scale
                layer.transform.crop.y *= scale
                layer.transform.crop.width *= scale
                layer.transform.crop.height *= scale
        elif layer.kind == "text":
            layer.font_size = max(1, min(1000, round(layer.font_size * scale)))
        else:
            layer.transform.scale_x = min(20.0, layer.transform.scale_x * scale)
            layer.transform.scale_y = min(20.0, layer.transform.scale_y * scale)


async def _run_upscale(ctx: _WorkerContext) -> None:
    """Execute high-resolution super-resolution upscaling preserving composition.

    Raises:
        ValueError: If no raster source asset exists or scaled bounds exceed 8192.
    """
    scale = float(ctx.input_params.get("scale", 2.0))
    new_width = round(ctx.doc.canvas_width * scale)
    new_height = round(ctx.doc.canvas_height * scale)
    if new_width <= 0 or new_height <= 0 or new_width > 8192 or new_height > 8192:
        raise ValueError("Scaled canvas dimensions exceed maximum canvas size of 8192")

    target_layer = _resolve_upscale_target_layer(ctx.doc, ctx.input_params)
    assert target_layer.asset_id is not None
    src_asset = await ctx.db.get(Asset, target_layer.asset_id)
    if src_asset is None or src_asset.user_id != ctx.session.user_id:
        raise ValueError(_UPSCALE_SOURCE_MISSING_ERROR)
    src_storage_key = src_asset.storage_key
    await _commit_if_in_transaction(ctx.db)
    try:
        base_bytes = await ctx.storage.read_file_bytes(src_storage_key)
    except FileNotFoundError as exc:
        raise ValueError(_UPSCALE_SOURCE_MISSING_ERROR) from exc

    await _update_progress(ctx, 50)

    task_result = await ctx.run_provider(
        VisionTask.UPSCALE, image_data=base_bytes, scale=scale
    )
    _reject_mock_in_strict(ctx.provider, task_result)
    out_bytes = cast("bytes", task_result.output)

    await _update_progress(ctx, 80)
    await _lock_running_run(ctx.db, ctx.run_uuid)
    asset = await _save_asset(ctx, out_bytes)

    _apply_upscale_to_document(
        ctx.doc,
        target_layer,
        new_asset_id=asset.id,
        scale=scale,
        simulated=task_result.source == "mock",
    )
    scale_label = f"{scale:g}x"
    new_rev_id = await _commit_new_revision(
        ctx, f"Upscaled layer '{target_layer.name}' by {scale_label}"
    )
    ctx.tool_run.result_data = {
        "layer_id": target_layer.id,
        "new_asset_id": str(asset.id),
        "new_revision_id": str(new_rev_id),
        **_provenance(task_result),
    }


def _mask_bounding_box(
    mask_bytes: bytes,
    src_w: int,
    src_h: int,
) -> dict[str, Any] | None:
    """Compute the tight [x, y, width, height] box of selected pixels in a mask.

    Args:
        mask_bytes: Binary mask PNG bytes.
        src_w: Target source image width.
        src_h: Target source image height.

    Returns:
        Box dictionary with `x`, `y`, `width`, `height`, or None when empty.
    """
    import pyvips

    mask = pyvips.Image.new_from_buffer(mask_bytes, "")
    if mask.width != src_w or mask.height != src_h:
        mask = mask.thumbnail_image(src_w, height=src_h, size=pyvips.enums.Size.FORCE)
    if mask.hasalpha():
        alpha_band = mask.extract_band(mask.bands - 1)
        if alpha_band.min() == 255:
            # Fully opaque RGBA mask encodes selection in RGB luminance.
            rgb = mask.extract_band(0, n=3) if mask.bands >= 4 else mask.extract_band(0)
            band = rgb.colourspace("b-w") if rgb.bands >= 3 else rgb
        else:
            band = alpha_band
    else:
        band = mask.extract_band(0)
    binary = (band > 128).cast("uchar")
    if binary.max() == 0:
        return None
    left, top, width, height = binary.find_trim(threshold=0, background=[0])
    if width <= 0 or height <= 0:
        return None
    return {
        "text": "",
        "x": int(left),
        "y": int(top),
        "width": int(width),
        "height": int(height),
    }


async def _execute_replace_text_region(ctx: _WorkerContext) -> None:
    """Erase a localized text region via inpainting and insert an editable text layer.

    Localization priority:
    1. Explicit `bbox` (`[x, y, width, height]`)
    2. Explicit `mask_asset_id`
    3. `VisionTask.OCR` -> `extract_text_boxes` / `normalize_text_boxes` matched
       by case-insensitive substring against `target_text` (no synthetic fallback).

    Raises:
        TextRegionNotFoundError: When localization yields no matching region.
    """
    base_bytes = await _get_base_image_bytes(
        ctx.db, ctx.storage, ctx.provider, ctx.session, ctx.doc, ctx.input_params
    )
    source_meta, _ = await asyncio.to_thread(inspect_image_bytes, base_bytes)
    src_w, src_h = source_meta.width, source_meta.height

    replacement_text = str(ctx.input_params.get("replacement_text") or "").strip()
    target_text_raw = ctx.input_params.get("target_text")
    target_text = str(target_text_raw).strip() if target_text_raw is not None else None
    raw_bbox = ctx.input_params.get("bbox")
    raw_mask_id = ctx.input_params.get("mask_asset_id")
    preserve_style = bool(ctx.input_params.get("preserve_style", True))

    matched_box: dict[str, Any] | None = None
    mask_bytes: bytes | None = None

    if isinstance(raw_bbox, (list, tuple)) and len(raw_bbox) == 4:
        bx = max(0, min(src_w - 1, int(raw_bbox[0])))
        by = max(0, min(src_h - 1, int(raw_bbox[1])))
        bw = max(1, min(src_w - bx, int(raw_bbox[2])))
        bh = max(1, min(src_h - by, int(raw_bbox[3])))
        matched_box = {
            "text": target_text or "",
            "x": bx,
            "y": by,
            "width": bw,
            "height": bh,
        }
        mask_bytes = await asyncio.to_thread(text_mask_png, [matched_box], src_w, src_h)
    elif isinstance(raw_mask_id, str) and raw_mask_id.strip():
        try:
            parsed_mask_id = uuid.UUID(raw_mask_id.strip())
        except ValueError as exc:
            raise TextRegionNotFoundError(target_text) from exc
        mask_asset = await ctx.db.get(Asset, parsed_mask_id)
        if mask_asset is None or mask_asset.user_id != ctx.session.user_id:
            raise TextRegionNotFoundError(target_text)
        mask_storage_key = mask_asset.storage_key
        await _commit_if_in_transaction(ctx.db)
        try:
            mask_bytes = await ctx.storage.read_file_bytes(mask_storage_key)
        except FileNotFoundError as exc:
            raise TextRegionNotFoundError(target_text) from exc
        matched_box = await asyncio.to_thread(
            _mask_bounding_box, mask_bytes, src_w, src_h
        )
        if matched_box is None:
            raise TextRegionNotFoundError(target_text)
    else:
        await _update_progress(ctx, 25)
        ocr_result = await ctx.run_provider(VisionTask.OCR, image_data=base_bytes)
        raw_boxes = extract_text_boxes(ocr_result.output, src_w, src_h)
        normalized = normalize_text_boxes(raw_boxes, src_w, src_h)
        needle = (target_text or "").lower()
        for box in normalized:
            if needle and needle in str(box.get("text", "")).lower():
                matched_box = box
                break
        if matched_box is None:
            raise TextRegionNotFoundError(target_text)
        mask_bytes = await asyncio.to_thread(text_mask_png, [matched_box], src_w, src_h)

    await _update_progress(ctx, 45)

    sampled_color = "#FFFFFF"
    if preserve_style:
        sampled_colors = await asyncio.to_thread(
            sample_text_colors, base_bytes, [matched_box]
        )
        if sampled_colors:
            sampled_color = sampled_colors[0]

    font_color = str(ctx.input_params.get("font_color") or sampled_color)
    font_family = str(ctx.input_params.get("font_family") or "Inter")
    explicit_font_size = ctx.input_params.get("font_size")

    inpaint_result = await ctx.run_provider(
        VisionTask.INPAINT,
        image_data=base_bytes,
        mask_data=mask_bytes,
        prompt="Remove the text cleanly and reconstruct the background naturally.",
    )
    _reject_mock_in_strict(ctx.provider, inpaint_result)
    out_bytes = cast("bytes", inpaint_result.output)

    await _update_progress(ctx, 80)
    feathered_bytes, adjustments = await asyncio.to_thread(
        _prepare_inpaint_patch, base_bytes, out_bytes, mask_bytes
    )
    await _lock_running_run(ctx.db, ctx.run_uuid)
    patch_asset = await _save_asset(ctx, out_bytes)
    patch_mask_asset = await _save_asset(ctx, feathered_bytes)

    target_layer = _resolve_document_layer(ctx.doc, ctx.input_params)
    top_z = max((layer.z_index for layer in ctx.doc.layers), default=-1)
    patch_layer = LayerNode(
        name="Text Erase Patch",
        kind="raster",
        role="object",
        asset_id=patch_asset.id,
        mask_asset_id=patch_mask_asset.id,
        z_index=top_z + 1,
        transform=(
            target_layer.transform.model_copy(deep=True)
            if target_layer is not None
            else Transform2D()
        ),
        adjustments=adjustments,
        simulated=inpaint_result.source == "mock",
    )

    if target_layer is not None:
        layer_tx = target_layer.transform.x
        layer_ty = target_layer.transform.y
        eff_sx = abs(target_layer.transform.scale_x)
        eff_sy = abs(target_layer.transform.scale_y)
    else:
        layer_tx = 0.0
        layer_ty = 0.0
        eff_sx = ctx.doc.canvas_width / max(1, src_w)
        eff_sy = ctx.doc.canvas_height / max(1, src_h)
    canvas_x = layer_tx + float(matched_box["x"]) * eff_sx
    canvas_y = layer_ty + float(matched_box["y"]) * eff_sy
    canvas_h = float(matched_box["height"]) * eff_sy
    resolved_font_size = (
        int(explicit_font_size)
        if explicit_font_size is not None
        else max(14, min(240, round(canvas_h * 0.78)))
    )

    text_layer = LayerNode(
        name=f"Text: {replacement_text[:24]}",
        kind="text",
        role="text",
        text_content=replacement_text,
        font_family=font_family,
        font_size=resolved_font_size,
        font_color=font_color,
        transform=Transform2D(x=canvas_x, y=canvas_y),
        z_index=top_z + 2,
    )
    ctx.doc.layers.extend([patch_layer, text_layer])
    ctx.doc.active_layer_id = text_layer.id

    new_rev_id = await _commit_new_revision(
        ctx, f"Replaced text region with '{replacement_text[:40]}'"
    )
    ctx.tool_run.result_data = {
        "patch_layer_id": patch_layer.id,
        "text_layer_id": text_layer.id,
        "new_asset_id": str(patch_asset.id),
        "new_revision_id": str(new_rev_id),
        "matched_box": matched_box,
        **_provenance(inpaint_result),
    }


ASYNC_TOOL_HANDLERS: dict[str, Callable[[_WorkerContext], Awaitable[None]]] = {
    "generate_image": _run_generate_image,
    "remove_background": _run_remove_background,
    "decompose_layers": _run_decompose_layers,
    "select_region_by_prompt": _run_select_region_by_prompt,
    "extract_object_to_layer": _run_extract_object_to_layer,
    "erase_selection": _run_inpaint,
    "replace_selection": _run_inpaint,
    "inpaint": _run_inpaint,
    "replace_background": _run_replace_background,
    "relight": _run_relight,
    "outpaint_and_upscale": _run_outpaint_and_upscale,
    "upscale": _run_upscale,
    "replace_text_region": _execute_replace_text_region,
}


async def execute_tool_job(
    ctx: dict[Any, Any],
    session_id: str,
    tool_run_id: str,
    tool_name: str,
    input_params: dict[str, Any],
) -> dict[str, Any]:
    """Execute an asynchronous vision AI tool run within ARQ worker.

    Args:
        ctx: ARQ worker context containing redis, db, and provider instances.
        session_id: UUID string of the session.
        tool_run_id: UUID string matching the ToolRun entity and ARQ job_id.
        tool_name: Registered identifier of the tool (e.g. 'generate_image').
        input_params: Dictionary of input parameters for the tool.

    Returns:
        Execution summary dictionary with output references.

    Raises:
        ValueError: If generation returns no images or the session is missing.
        RuntimeError: If a repeated delivery targets an already claimed run.
        TimeoutError: If the tool exceeds its configured deadline.
        ProviderRateLimitedError: If the final provider attempt was rate limited.
        RevisionConflictError: If the session advanced while the task ran.
    """
    redis_client: aioredis.Redis = ctx["redis"]
    session_factory: async_sessionmaker[AsyncSession] = ctx["db_session_factory"]
    provider: BaseVisionProvider = ctx["vision_provider"]

    run_uuid = uuid.UUID(tool_run_id)
    sess_uuid = uuid.UUID(session_id)

    enqueue_time = ctx.get("enqueue_time")
    if isinstance(enqueue_time, datetime):
        wait_seconds = max(0.0, (datetime.now(UTC) - enqueue_time).total_seconds())
        queue_label = str(ctx.get("worker_queue_name") or QUEUE_IO_CLOUD)
        record_arq_queue_wait(queue_label, wait_seconds)

    async with session_factory() as db:
        stmt = select(ToolRun).where(ToolRun.id == run_uuid).with_for_update()
        result = await db.execute(stmt)
        tool_run = result.scalar_one_or_none()

        if not tool_run:
            logger.error("ToolRun %s not found for execution", tool_run_id)
            return {"error": "ToolRun not found"}

        if tool_run.status != "queued":
            observed = tool_run.status
            await db.commit()
            if observed in TERMINAL_RUN_STATUSES:
                await _advance_parent_plan(db, tool_run)
                await _resume_session_plans(db, sess_uuid)
                return {"status": observed, "executed": False}
            logger.warning(
                "Duplicate delivery for ToolRun %s in status %s; not executing",
                tool_run_id,
                observed,
            )
            raise RuntimeError(
                f"ToolRun {tool_run_id} is already claimed by another attempt"
            )

        # 1. Update to running state (preserve first started_at across continuations)
        tool_run.status = "running"
        if tool_run.started_at is None:
            tool_run.started_at = datetime.now(UTC)
        tool_run.progress = 10
        await db.commit()

        await publish_session_event(
            redis_client,
            session_id,
            {
                "event_type": "progress",
                "session_id": session_id,
                "tool_run_id": tool_run_id,
                "tool_name": tool_name,
                "progress": 10,
                "status": "running",
            },
        )

        deadline = tool_deadline_seconds(tool_name)
        worker_ctx: _WorkerContext | None = None

        def failure_trace() -> dict[str, Any] | None:
            """Build a failure trace when the worker context was created.

            Returns:
                Trace payload, or None before the context exists.
            """
            return (
                worker_ctx.trace_payload(datetime.now(UTC))
                if worker_ctx is not None
                else None
            )

        lease_redis: aioredis.Redis | None = ctx.get("cache_redis") or redis_client
        try:
            async with heartbeat_lease(lease_redis, f"run:lease:{tool_run_id}"):
                storage: StorageService = ctx.get("storage") or StorageService()
                edit_session = await db.get(EditSession, sess_uuid)
                if edit_session is None:
                    raise ValueError("Session not found")
                # Load active revision and LayerDocument
                current_rev: Revision | None = None
                if edit_session.current_revision_id:
                    current_rev = await db.get(
                        Revision, edit_session.current_revision_id
                    )
                doc: LayerDocument
                if current_rev and isinstance(
                    getattr(current_rev, "document", None), dict
                ):
                    doc = LayerDocument.model_validate(current_rev.document)
                else:
                    doc = LayerDocument(canvas_width=1080, canvas_height=1080)

                user_config = await load_user_config(db, edit_session.user_id)
                if isinstance(user_config, UserProviderConfig):
                    provider = await CloudAPIProvider.for_user(
                        db,
                        edit_session.user_id,
                        http_client=ctx.get("http_client"),
                        redis_client=ctx.get("cache_redis"),
                    )

                await _commit_if_in_transaction(db)

                worker_ctx = _WorkerContext(
                    db=db,
                    storage=storage,
                    redis=redis_client,
                    provider=provider,
                    session=edit_session,
                    doc=doc,
                    current_rev=current_rev,
                    run_uuid=run_uuid,
                    session_id=session_id,
                    tool_run_id=tool_run_id,
                    tool_name=tool_name,
                    input_params=input_params,
                    tool_run=tool_run,
                    started_at=tool_run.started_at or datetime.now(UTC),
                    cache_redis=ctx.get("cache_redis"),
                )

                # 2. Execute tool logic
                handler = ASYNC_TOOL_HANDLERS.get(tool_name)
                if handler is None:
                    raise ValueError(f"Unhandled asynchronous tool: {tool_name}")
                runtime_data = (tool_run.result_data or {}).get("_runtime")
                upstream_async = (
                    runtime_data.get("upstream_async")
                    if isinstance(runtime_data, dict)
                    else None
                )
                async_token = set_active_upstream_async(
                    upstream_async if isinstance(upstream_async, dict) else None
                )
                try:
                    await asyncio.wait_for(handler(worker_ctx), timeout=deadline)
                finally:
                    reset_active_upstream_async(async_token)

                await _lock_running_run(db, run_uuid)
                tool_run.status = "succeeded"
                tool_run.progress = 100
                tool_run.finished_at = datetime.now(UTC)
                final_result_data = dict(tool_run.result_data or {})
                if isinstance(final_result_data.get("_runtime"), dict):
                    cleaned_runtime = dict(final_result_data["_runtime"])
                    cleaned_runtime.pop("upstream_async", None)
                    final_result_data["_runtime"] = cleaned_runtime
                tool_run.result_data = {
                    **final_result_data,
                    "trace": worker_ctx.trace_payload(tool_run.finished_at),
                }
                await db.commit()
                for revision_id in worker_ctx.committed_revision_ids:
                    revision = await db.get(Revision, revision_id)
                    if isinstance(revision, Revision):
                        await publish_revision_updated(
                            redis_client, session_id, revision
                        )

                completion_data = {
                    "event_type": "step_completed",
                    "session_id": session_id,
                    "tool_run_id": tool_run_id,
                    "tool_name": tool_name,
                    "progress": 100,
                    "status": "succeeded",
                    "data": tool_run.result_data or {},
                }
        except _RunStoppedError as stopped:
            await db.rollback()
            await _resume_session_plans(db, sess_uuid)
            return {"status": stopped.status}
        except RevisionConflictError as conflict:
            logger.warning("Revision conflict for ToolRun %s", tool_run_id)
            stopped_status = await _fail_run(
                db,
                run_uuid,
                tool_run,
                ErrorCode.JOB_REVISION_CONFLICT,
                "Session changed while the task was running; please retry",
                {
                    "expected_revision_id": (
                        str(conflict.expected_revision_id)
                        if conflict.expected_revision_id is not None
                        else None
                    ),
                    "current_revision_id": (
                        str(conflict.current_revision_id)
                        if conflict.current_revision_id is not None
                        else None
                    ),
                    "produced_asset_ids": (
                        [str(asset_id) for asset_id in worker_ctx.produced_asset_ids]
                        if worker_ctx is not None
                        else []
                    ),
                },
                trace=failure_trace(),
            )
            if stopped_status is not None:
                return {"status": stopped_status}

            error_data = {
                "event_type": "error",
                "session_id": session_id,
                "tool_run_id": tool_run_id,
                "tool_name": tool_name,
                "progress": tool_run.progress,
                "status": "failed",
                "error": tool_run.error_message,
                "error_code": tool_run.error_code,
                "params": tool_run.error_params or {},
            }
            await publish_session_event(redis_client, session_id, error_data)
            await _advance_parent_plan(db, tool_run)
            await _resume_session_plans(db, sess_uuid)
            raise
        except TimeoutError:
            logger.error("Task deadline exceeded for ToolRun %s", tool_run_id)
            stopped_status = await _fail_run(
                db,
                run_uuid,
                tool_run,
                ErrorCode.JOB_TIMEOUT,
                "Task exceeded its deadline; please retry",
                {"task": tool_name, "deadline_seconds": deadline},
                trace=failure_trace(),
            )
            if stopped_status is not None:
                return {"status": stopped_status}

            error_data = {
                "event_type": "error",
                "session_id": session_id,
                "tool_run_id": tool_run_id,
                "tool_name": tool_name,
                "progress": tool_run.progress,
                "status": "failed",
                "error": tool_run.error_message,
                "error_code": tool_run.error_code,
                "params": tool_run.error_params or {},
            }
            await publish_session_event(redis_client, session_id, error_data)
            await _advance_parent_plan(db, tool_run)
            await _resume_session_plans(db, sess_uuid)
            raise
        except UpstreamAsyncPendingError as pending:
            max_polls = max(20, int(deadline // 2))
            started_anchor = tool_run.started_at or datetime.now(UTC)
            elapsed_seconds = (datetime.now(UTC) - started_anchor).total_seconds()
            if pending.poll_count > max_polls or elapsed_seconds >= deadline:
                logger.error(
                    "Upstream async polling exceeded deadline for ToolRun %s "
                    "(polls=%d, elapsed=%.1fs)",
                    tool_run_id,
                    pending.poll_count,
                    elapsed_seconds,
                )
                stopped_status = await _fail_run(
                    db,
                    run_uuid,
                    tool_run,
                    ErrorCode.JOB_TIMEOUT,
                    "Upstream async task exceeded its deadline; please retry",
                    {
                        "task": tool_name,
                        "poll_count": pending.poll_count,
                        "deadline_seconds": deadline,
                    },
                    trace=failure_trace(),
                )
                if stopped_status is not None:
                    return {"status": stopped_status}
                error_data = {
                    "event_type": "error",
                    "session_id": session_id,
                    "tool_run_id": tool_run_id,
                    "tool_name": tool_name,
                    "progress": tool_run.progress,
                    "status": "failed",
                    "error": tool_run.error_message,
                    "error_code": tool_run.error_code,
                    "params": tool_run.error_params or {},
                }
                await publish_session_event(redis_client, session_id, error_data)
                await _advance_parent_plan(db, tool_run)
                await _resume_session_plans(db, sess_uuid)
                return {"status": "failed", "polling_timeout": True}

            await db.rollback()
            try:
                tool_run = await _lock_running_run(db, run_uuid)
            except _RunStoppedError as stopped:
                await db.rollback()
                return {"status": stopped.status}
            runtime_meta = dict((tool_run.result_data or {}).get("_runtime") or {})
            runtime_meta["upstream_async"] = {
                "provider": pending.provider,
                "task_id": pending.task_id,
                "status_url": pending.status_url,
                "response_url": pending.response_url,
                "poll_count": pending.poll_count,
            }
            tool_run.result_data = {
                **(tool_run.result_data or {}),
                "_runtime": runtime_meta,
            }
            tool_run.status = "queued"
            await db.commit()
            pool = await queue_svc.get_arq_pool()
            poll_kwargs: dict[str, Any] = {
                "_job_id": f"{tool_run_id}:poll:{pending.poll_count}",
                "_defer_by": timedelta(seconds=pending.poll_interval_seconds),
            }
            target_queue = _resolve_continuation_queue(ctx, tool_name)
            if target_queue is not None:
                poll_kwargs["_queue_name"] = target_queue
            await pool.enqueue_job(
                "execute_tool_job",
                session_id,
                tool_run_id,
                tool_name,
                input_params,
                **poll_kwargs,
            )
            return {
                "status": "queued",
                "polling": True,
                "poll_count": pending.poll_count,
                "task_id": pending.task_id,
            }
        except ProviderDeferredRetryError as deferred:
            runtime_meta = dict((tool_run.result_data or {}).get("_runtime") or {})
            defer_count = int(runtime_meta.get("defer_count", 0)) + 1
            delay = max(1.0, float(deferred.retry_after or 15.0))
            if defer_count <= 3:
                await db.rollback()
                try:
                    tool_run = await _lock_running_run(db, run_uuid)
                except _RunStoppedError as stopped:
                    await db.rollback()
                    return {"status": stopped.status}
                runtime_meta = dict((tool_run.result_data or {}).get("_runtime") or {})
                runtime_meta["defer_count"] = defer_count
                runtime_meta["retry_after"] = delay
                tool_run.result_data = {
                    **(tool_run.result_data or {}),
                    "_runtime": runtime_meta,
                }
                tool_run.status = "queued"
                tool_run.progress = 0
                await db.commit()
                pool = await queue_svc.get_arq_pool()
                defer_kwargs: dict[str, Any] = {
                    "_job_id": f"{tool_run_id}:defer:{defer_count}",
                    "_defer_by": timedelta(seconds=delay),
                }
                target_queue = _resolve_continuation_queue(ctx, tool_name)
                if target_queue is not None:
                    defer_kwargs["_queue_name"] = target_queue
                await pool.enqueue_job(
                    "execute_tool_job",
                    session_id,
                    tool_run_id,
                    tool_name,
                    input_params,
                    **defer_kwargs,
                )
                return {
                    "status": "queued",
                    "deferred": True,
                    "defer_count": defer_count,
                    "retry_after": delay,
                }
            logger.error(
                "Provider deferred retries exhausted for ToolRun %s", tool_run_id
            )
            stopped_status = await _fail_run(
                db,
                run_uuid,
                tool_run,
                ErrorCode.PROVIDER_RATE_LIMITED,
                "Provider rate limit reached; please retry later",
                {
                    "task": tool_name,
                    "retry_after_seconds": deferred.retry_after,
                },
                trace=failure_trace(),
            )
            if stopped_status is not None:
                return {"status": stopped_status}
            error_data = {
                "event_type": "error",
                "session_id": session_id,
                "tool_run_id": tool_run_id,
                "tool_name": tool_name,
                "progress": tool_run.progress,
                "status": "failed",
                "error": tool_run.error_message,
                "error_code": tool_run.error_code,
                "params": tool_run.error_params or {},
            }
            await publish_session_event(redis_client, session_id, error_data)
            await _advance_parent_plan(db, tool_run)
            await _resume_session_plans(db, sess_uuid)
            raise
        except ProviderRateLimitedError as rate_limited:
            logger.error("Provider rate limited for ToolRun %s", tool_run_id)
            stopped_status = await _fail_run(
                db,
                run_uuid,
                tool_run,
                ErrorCode.PROVIDER_RATE_LIMITED,
                "Provider rate limit reached; please retry later",
                {
                    "task": tool_name,
                    "retry_after_seconds": rate_limited.retry_after,
                },
                trace=failure_trace(),
            )
            if stopped_status is not None:
                return {"status": stopped_status}

            error_data = {
                "event_type": "error",
                "session_id": session_id,
                "tool_run_id": tool_run_id,
                "tool_name": tool_name,
                "progress": tool_run.progress,
                "status": "failed",
                "error": tool_run.error_message,
                "error_code": tool_run.error_code,
                "params": tool_run.error_params or {},
            }
            await publish_session_event(redis_client, session_id, error_data)
            await _advance_parent_plan(db, tool_run)
            await _resume_session_plans(db, sess_uuid)
            raise
        except Exception as exc:
            logger.error("Task execution failed for ToolRun %s", tool_run_id)
            mock_rejected = isinstance(exc, MockSourceRejectedError)
            if isinstance(exc, ProviderTimeoutError):
                error_code = ErrorCode.TASK_TIMEOUT
                message = "Task timed out; please retry"
                error_params = None
            elif isinstance(exc, MultiReferenceUnsupportedError):
                error_code = ErrorCode.PROVIDER_MULTI_REFERENCE_UNSUPPORTED
                message = (
                    "No configured provider supports reference images for this "
                    "task; remove the references or configure a capable provider"
                )
                error_params = {"task": tool_name}
            elif isinstance(exc, OcrProviderUnavailableError):
                error_code = ErrorCode.OCR_PROVIDER_UNAVAILABLE
                message = (
                    "OCR provider unavailable; configure a real OCR provider "
                    "or disable text extraction"
                )
                error_params = {"task": tool_name}
            elif isinstance(exc, TextRegionNotFoundError):
                error_code = ErrorCode.TEXT_REGION_NOT_FOUND
                message = (
                    "Could not locate the specified text region; verify target_text "
                    "or provide an explicit bounding box or mask"
                )
                error_params = {"task": tool_name}
                if exc.target_text:
                    error_params["target_text"] = exc.target_text
            elif isinstance(exc, LayerLockedError):
                error_code = ErrorCode.LAYER_LOCKED
                message = f"Layer '{exc.layer_id}' is locked"
                error_params = {"task": tool_name, "layer_id": exc.layer_id}
            elif isinstance(exc, SelectionEmptyError):
                error_code = ErrorCode.SELECTION_EMPTY
                message = (
                    "Selection contains no editable area; select the object "
                    "manually or rephrase the request"
                )
                error_params = {"task": tool_name}
                if exc.prompt:
                    error_params["prompt"] = exc.prompt
            elif isinstance(exc, SelectionGroundingFailedError):
                error_code = ErrorCode.SELECTION_GROUNDING_FAILED
                message = (
                    "Could not locate the described target; select it manually "
                    "or rephrase the request"
                )
                error_params = {"task": tool_name, "prompt": exc.prompt}
            elif mock_rejected:
                error_code = ErrorCode.TASK_MOCK_SOURCE_REJECTED
                message = "Mock provider output rejected in strict mode"
                error_params = {"task": tool_name}
            else:
                error_code = ErrorCode.TASK_EXECUTION_FAILED
                message = "Task execution failed; please retry"
                error_params = None
            stopped_status = await _fail_run(
                db,
                run_uuid,
                tool_run,
                error_code,
                message,
                error_params,
                trace=failure_trace(),
            )
            if stopped_status is not None:
                return {"status": stopped_status}

            error_data = {
                "event_type": "error",
                "session_id": session_id,
                "tool_run_id": tool_run_id,
                "tool_name": tool_name,
                "progress": tool_run.progress,
                "status": "failed",
                "error": tool_run.error_message,
                "error_code": tool_run.error_code,
                "params": tool_run.error_params or {},
            }
            await publish_session_event(redis_client, session_id, error_data)
            await _advance_parent_plan(db, tool_run)
            await _resume_session_plans(db, sess_uuid)
            raise

        await publish_session_event(redis_client, session_id, completion_data)
        await _advance_parent_plan(db, tool_run)
        await _resume_session_plans(db, sess_uuid)
        return completion_data


async def verify_plan_job(
    ctx: dict[Any, Any],
    session_id: str,
    plan_id: str,
) -> dict[str, Any]:
    """Run bounded post-completion visual verification for an execution plan.

    The import is local because `verify_svc` imports this module's event helper.

    Args:
        ctx: ARQ worker context containing redis and db_session_factory.
        session_id: Target editing session UUID string.
        plan_id: Completed ExecutionPlan UUID string.

    Returns:
        Verification outcome summary dictionary.
    """
    from app.services.verify_svc import run_plan_verification

    redis_client: aioredis.Redis = ctx["redis"]
    session_factory: async_sessionmaker[AsyncSession] = ctx["db_session_factory"]
    return await run_plan_verification(
        session_factory,
        redis_client,
        session_id=uuid.UUID(session_id),
        plan_id=uuid.UUID(plan_id),
    )


async def startup(ctx: dict[Any, Any]) -> None:
    """Initialize persistent DB, Redis, HTTP/2 pool, storage, and vision provider."""
    configure_pyvips = getattr(image_svc, "configure_pyvips_runtime", None)
    if callable(configure_pyvips):
        configure_pyvips()

    engine = create_async_engine(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
    )
    attach_sqlalchemy_metrics(engine, pool_name="worker")
    session_factory = async_sessionmaker(
        engine, expire_on_commit=False, class_=AsyncSession
    )
    redis_client = aioredis.from_url(settings.redis_url, decode_responses=True)
    await redis_client.ping()

    cache_redis_getter = getattr(
        queue_svc, "get_cache_redis_client", queue_svc.get_redis_client
    )
    cache_redis = cache_redis_getter()

    storage = StorageService()
    storage_startup = getattr(storage, "startup", None)
    if callable(storage_startup):
        startup_result = storage_startup()
        if inspect.isawaitable(startup_result):
            await startup_result

    http_client = httpx.AsyncClient(
        http2=importlib.util.find_spec("h2") is not None,
        limits=httpx.Limits(max_connections=200, max_keepalive_connections=50),
    )

    ctx["engine"] = engine
    ctx["db_session_factory"] = session_factory
    ctx["redis"] = redis_client
    ctx["cache_redis"] = cache_redis
    ctx["storage"] = storage
    ctx["http_client"] = http_client
    ctx["vision_provider"] = CloudAPIProvider(
        http_client=http_client,
        redis_client=cache_redis,
    )
    metrics_sampler = BackgroundMetricsSampler(
        process_role="worker",
        redis_client_getter=lambda: ctx.get("redis"),
    )
    metrics_sampler.start()
    ctx["metrics_sampler"] = metrics_sampler


async def shutdown(ctx: dict[Any, Any]) -> None:
    """Gracefully dispose HTTP pool, storage, database, and redis connections."""
    relay_task = ctx.pop("unified_queue_relay_task", None)
    if isinstance(relay_task, asyncio.Task):
        relay_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await relay_task
    metrics_sampler = ctx.get("metrics_sampler")
    if isinstance(metrics_sampler, BackgroundMetricsSampler):
        try:
            await metrics_sampler.stop()
        except Exception:
            logger.warning("Failed to stop worker metrics sampler", exc_info=True)
    if "http_client" in ctx:
        try:
            await ctx["http_client"].aclose()
        except Exception:
            logger.warning("Failed to close shared HTTP client", exc_info=True)
    if "storage" in ctx:
        storage_shutdown = getattr(ctx["storage"], "shutdown", None)
        if callable(storage_shutdown):
            try:
                shutdown_result = storage_shutdown()
                if inspect.isawaitable(shutdown_result):
                    await shutdown_result
            except Exception:
                logger.warning("Failed to shut down storage service", exc_info=True)
    if "engine" in ctx:
        try:
            await ctx["engine"].dispose()
        except Exception:
            logger.warning("Failed to dispose database engine", exc_info=True)
    if "redis" in ctx:
        try:
            await ctx["redis"].close()
        except Exception:
            logger.warning("Failed to close Redis client", exc_info=True)


_LOCAL_CV_QUEUE_TOOLS: frozenset[str] = frozenset(
    {"remove_background", "segment", "ocr"}
)


def _resolve_continuation_queue(ctx: dict[Any, Any], tool_name: str) -> str | None:
    """Resolve the target ARQ queue for deferred/poll continuations.

    Returns:
        Dedicated queue name in 4-queue mode (or via Wave 2 router), else None.
    """
    queue_router = getattr(queue_svc, "queue_name_for_tool", None)
    if callable(queue_router):
        routed = queue_router(tool_name)
        if isinstance(routed, str) and routed:
            return routed
    worker_queue = ctx.get("worker_queue_name")
    if isinstance(worker_queue, str) and worker_queue:
        return QUEUE_LOCAL_CV if tool_name in _LOCAL_CV_QUEUE_TOOLS else QUEUE_IO_CLOUD
    return None


_UNIFIED_QUEUE_RELAY_LUA = """
if redis.call('EXISTS', KEYS[2]) == 1 then
  return 0
end
local items = redis.call('ZRANGE', KEYS[1], 0, -1, 'WITHSCORES')
if #items == 0 then
  return 0
end
for i = 1, #items, 2 do
  redis.call('ZADD', KEYS[3], 'NX', items[i + 1], items[i])
end
redis.call('DEL', KEYS[1])
return #items / 2
"""


async def _relay_split_queues_for_unified_worker(
    redis_client: aioredis.Redis,
) -> None:
    """Relay split 4-queue jobs into `arq:queue` when no split worker is live.

    Args:
        redis_client: Queue Redis client connected to the ARQ broker.

    Raises:
        asyncio.CancelledError: Propagated when the worker shuts down.
    """
    split_queues = (
        QUEUE_IO_CLOUD,
        QUEUE_LOCAL_CV,
        QUEUE_BATCH_ITEM,
        QUEUE_CONTROL,
    )
    while True:
        for queue_name in split_queues:
            try:
                await cast("Any", redis_client).eval(
                    _UNIFIED_QUEUE_RELAY_LUA,
                    3,
                    queue_name,
                    f"{queue_name}:health-check",
                    "arq:queue",
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug(
                    "Unified worker queue relay skipped %s", queue_name, exc_info=True
                )
        await asyncio.sleep(0.15)


async def _startup_unified(ctx: dict[Any, Any]) -> None:
    """Initialize unified single-process dev worker and start 4-queue relay."""
    await startup(ctx)
    redis_client = ctx.get("redis")
    if redis_client is not None and callable(getattr(redis_client, "eval", None)):
        ctx["unified_queue_relay_task"] = asyncio.create_task(
            _relay_split_queues_for_unified_worker(cast("aioredis.Redis", redis_client))
        )


async def _startup_io_cloud(ctx: dict[Any, Any]) -> None:
    await startup(ctx)
    ctx["worker_queue_name"] = QUEUE_IO_CLOUD


async def _startup_local_cv(ctx: dict[Any, Any]) -> None:
    await startup(ctx)
    ctx["worker_queue_name"] = QUEUE_LOCAL_CV


async def _startup_batch_item(ctx: dict[Any, Any]) -> None:
    await startup(ctx)
    ctx["worker_queue_name"] = QUEUE_BATCH_ITEM


async def _startup_control(ctx: dict[Any, Any]) -> None:
    await startup(ctx)
    ctx["worker_queue_name"] = QUEUE_CONTROL


async def recover_plans(ctx: dict[Any, Any]) -> None:
    """Run plan reconciliation without importing plan services at module load."""
    from app.services.plan_recovery import recover_plans as reconcile_plans

    await reconcile_plans(ctx)


async def _write_export_job_status(
    redis_client: aioredis.Redis | None,
    job_id: str,
    payload: dict[str, Any],
) -> None:
    """Persist export job status JSON in Redis with a 1-hour TTL.

    Args:
        redis_client: Redis client used for export status caching.
        job_id: Export job UUID string.
        payload: Status dictionary following the Wave 2 export schema.
    """
    if redis_client is None:
        return
    enriched = {
        **payload,
        "updated_at": datetime.now(UTC).isoformat(),
    }
    await redis_client.set(
        f"export:job:{job_id}",
        json.dumps(enriched, default=str),
        ex=EXPORT_JOB_TTL_SECONDS,
    )


def _export_archive_member_name(index: int, source_filename: str) -> str:
    """Build a bounded-length ZIP archive member name for a batch output image.

    Args:
        index: Zero-based item index.
        source_filename: Original uploaded filename.

    Returns:
        Sanitized member name <= 255 characters ending in `.png`.
    """
    raw_stem = Path(source_filename or f"image_{index + 1:02d}").stem
    safe_stem = (
        "".join(
            ch if ch.isalnum() or ch in ("-", "_", ".") else "_" for ch in raw_stem
        ).strip("._")
        or f"image_{index + 1:02d}"
    )
    prefix = f"{index + 1:02d}_"
    suffix = ".png"
    max_stem = max(1, 255 - len(prefix) - len(suffix))
    return f"{prefix}{safe_stem[:max_stem]}{suffix}"


async def execute_export_composite_job(
    ctx: dict[Any, Any],
    job_id: str,
    user_id: str,
    session_id: str,
    revision_id: str,
    export_options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Composite a session revision off the event loop and upload to storage.

    Args:
        ctx: ARQ worker context containing db_session_factory, storage, and redis.
        job_id: Export job UUID string.
        user_id: Owner user UUID string.
        session_id: Target editing session UUID string.
        revision_id: Target revision UUID string.
        export_options: Optional format (`png`/`jpeg`/`webp`), quality, and scale.

    Returns:
        Terminal export job status dictionary.

    Raises:
        ValueError: Handled internally when the target session or revision is missing.
    """
    opts = export_options or {}
    raw_format = str(opts.get("format", "png")).lower()
    fmt = "jpeg" if raw_format == "jpg" else raw_format
    if fmt not in {"png", "jpeg", "webp"}:
        fmt = "png"
    quality = max(1, min(100, int(opts.get("quality", 90))))
    scale = max(0.1, min(4.0, float(opts.get("scale", 1.0))))
    ext = "jpg" if fmt == "jpeg" else fmt
    mime_type = f"image/{fmt}"
    storage_key = f"users/{user_id}/exports/{job_id}.{ext}"

    status_redis: aioredis.Redis | None = ctx.get("cache_redis") or ctx.get("redis")
    session_factory: async_sessionmaker[AsyncSession] = ctx["db_session_factory"]
    storage: StorageService = ctx.get("storage") or StorageService()

    base_payload: dict[str, Any] = {
        "job_id": job_id,
        "kind": "composite",
        "user_id": user_id,
        "status": "running",
        "progress": 10,
        "storage_key": storage_key,
        "mime_type": mime_type,
        "file_size": 0,
        "error_code": None,
        "error_message": None,
    }
    await _write_export_job_status(status_redis, job_id, base_payload)

    try:
        owner_uuid = uuid.UUID(user_id)
        sess_uuid = uuid.UUID(session_id)
        rev_uuid = uuid.UUID(revision_id)

        # Short read-only DB transaction; release before storage I/O and rendering.
        async with session_factory() as db:
            edit_session = await db.get(EditSession, sess_uuid)
            if edit_session is None or edit_session.user_id != owner_uuid:
                raise ValueError("Session not found or inaccessible")
            revision = await db.get(Revision, rev_uuid)
            if revision is None or revision.session_id != sess_uuid:
                raise ValueError("Revision not found for session")
            doc = LayerDocument.model_validate(revision.document)
            keys_by_id: dict[uuid.UUID, str] = {}
            for layer in doc.layers:
                for asset_id in (layer.asset_id, layer.mask_asset_id):
                    if asset_id is None or asset_id in keys_by_id:
                        continue
                    asset = await db.get(Asset, asset_id)
                    if asset is not None and asset.user_id == owner_uuid:
                        keys_by_id[asset_id] = asset.storage_key
            await db.commit()

        asset_bytes: dict[uuid.UUID, bytes] = {}
        for asset_id, asset_key in keys_by_id.items():
            with contextlib.suppress(FileNotFoundError):
                asset_bytes[asset_id] = await storage.read_file_bytes(asset_key)

        await _write_export_job_status(
            status_redis, job_id, {**base_payload, "progress": 40}
        )
        rendered = await asyncio.to_thread(
            render_document,
            doc,
            asset_bytes,
            scale=scale,
            format=fmt,
            quality=quality,
        )
        await _write_export_job_status(
            status_redis, job_id, {**base_payload, "progress": 80}
        )
        await storage.save_file_bytes(storage_key, rendered, mime_type)

        completed_payload = {
            **base_payload,
            "status": "completed",
            "progress": 100,
            "file_size": len(rendered),
        }
        await _write_export_job_status(status_redis, job_id, completed_payload)
        return completed_payload
    except Exception as exc:
        logger.exception("Composite export job %s failed", job_id)
        failed_payload = {
            **base_payload,
            "status": "failed",
            "error_code": str(ErrorCode.TASK_EXECUTION_FAILED),
            "error_message": str(exc)[:300],
        }
        await _write_export_job_status(status_redis, job_id, failed_payload)
        return failed_payload


async def execute_export_batch_zip_job(
    ctx: dict[Any, Any],
    job_id: str,
    user_id: str,
    batch_id: str,
    export_options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Stream succeeded batch outputs into a ZIP archive in object storage.

    Args:
        ctx: ARQ worker context containing db_session_factory, storage, and redis.
        job_id: Export job UUID string.
        user_id: Owner user UUID string.
        batch_id: Target BatchJob UUID string.
        export_options: Optional export configuration dictionary.

    Returns:
        Terminal export job status dictionary.

    Raises:
        ValueError: Handled internally when the target batch job is missing.
    """
    opts = export_options or {}
    is_session_batch = "asset_ids" in opts or "revision_numbers" in opts
    storage_key = (
        f"users/{user_id}/exports/sessions/{batch_id}/{job_id}.zip"
        if is_session_batch
        else f"users/{user_id}/exports/batches/{batch_id}/{job_id}.zip"
    )
    mime_type = "application/zip"
    status_redis: aioredis.Redis | None = ctx.get("cache_redis") or ctx.get("redis")
    queue_redis: aioredis.Redis | None = ctx.get("redis")
    session_factory: async_sessionmaker[AsyncSession] = ctx["db_session_factory"]
    storage: StorageService = ctx.get("storage") or StorageService()

    base_payload: dict[str, Any] = {
        "job_id": job_id,
        "kind": "batch_zip",
        "user_id": user_id,
        "status": "running",
        "progress": 5,
        "storage_key": storage_key,
        "mime_type": mime_type,
        "file_size": 0,
        "failed_count": 0,
        "error_code": None,
        "error_message": None,
    }
    await _write_export_job_status(status_redis, job_id, base_payload)

    tmp_path: str | None = None
    try:
        owner_uuid = uuid.UUID(user_id)
        batch_uuid = uuid.UUID(batch_id)

        if is_session_batch:
            from app.api.export import build_session_batch_zip
            from app.schemas.export import BatchExportRequest

            batch_req = BatchExportRequest.model_validate(opts)
            async with session_factory() as db:
                zip_bytes, failed_count = await build_session_batch_zip(
                    db,
                    session_id=batch_uuid,
                    user_id=owner_uuid,
                    payload=batch_req,
                    storage=storage,
                )
            await storage.save_file_bytes(storage_key, zip_bytes, mime_type)
            completed_payload = {
                **base_payload,
                "status": "completed",
                "progress": 100,
                "file_size": len(zip_bytes),
                "failed_count": failed_count,
            }
            await _write_export_job_status(status_redis, job_id, completed_payload)
            if queue_redis is not None:
                with contextlib.suppress(Exception):
                    await queue_svc.publish_sse_event(
                        f"session:{batch_id}:events",
                        {
                            "event_type": "export_completed",
                            "job_id": job_id,
                            "kind": "batch_zip",
                            "status": "completed",
                            "failed_count": failed_count,
                            "download_url": f"/api/export/jobs/{job_id}/download",
                        },
                        redis_client=queue_redis,
                    )
            return completed_payload

        # Short read-only DB transaction; release before storage I/O and archiving.
        async with session_factory() as db:
            result = await db.execute(
                select(BatchJob)
                .where(BatchJob.id == batch_uuid)
                .options(selectinload(BatchJob.items))
            )
            batch_job = result.scalar_one_or_none()
            if batch_job is None or batch_job.user_id != owner_uuid:
                raise ValueError("Batch job not found or inaccessible")

            item_records: list[dict[str, Any]] = []
            for item in sorted(batch_job.items, key=lambda entry: entry.item_index):
                output_key: str | None = None
                if item.status == "succeeded" and item.output_asset_id is not None:
                    asset = await db.get(Asset, item.output_asset_id)
                    if asset is not None and asset.user_id == owner_uuid:
                        output_key = asset.storage_key
                item_records.append(
                    {
                        "item_index": item.item_index,
                        "source_filename": item.source_filename,
                        "status": item.status,
                        "output_key": output_key,
                        "error_code": item.error_code,
                        "error_message": item.error_message,
                    }
                )
            await db.commit()

        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp_file:
            tmp_path = tmp_file.name

        exported_count = 0
        failed_count = 0
        manifest_items: list[dict[str, Any]] = []
        total_records = max(1, len(item_records))

        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_STORED) as zf:
            for idx, record in enumerate(item_records):
                output_key = record["output_key"]
                if record["status"] == "succeeded" and isinstance(output_key, str):
                    try:
                        data = await storage.read_file_bytes(output_key)
                        member_name = _export_archive_member_name(
                            int(record["item_index"]), str(record["source_filename"])
                        )
                        await asyncio.to_thread(zf.writestr, member_name, data)
                        exported_count += 1
                        manifest_items.append(
                            {
                                "item_index": record["item_index"],
                                "source_filename": record["source_filename"],
                                "archive_filename": member_name,
                                "status": "succeeded",
                            }
                        )
                    except Exception as exc:
                        failed_count += 1
                        manifest_items.append(
                            {
                                "item_index": record["item_index"],
                                "source_filename": record["source_filename"],
                                "status": "failed",
                                "error_message": str(exc)[:300],
                            }
                        )
                else:
                    failed_count += 1
                    manifest_items.append(
                        {
                            "item_index": record["item_index"],
                            "source_filename": record["source_filename"],
                            "status": record["status"],
                            "error_code": record["error_code"],
                            "error_message": record["error_message"],
                        }
                    )
                progress = min(85, 10 + int(((idx + 1) / total_records) * 75))
                await _write_export_job_status(
                    status_redis, job_id, {**base_payload, "progress": progress}
                )

            manifest_bytes = json.dumps(
                {
                    "batch_id": batch_id,
                    "exported_count": exported_count,
                    "failed_count": failed_count,
                    "items": manifest_items,
                },
                indent=2,
            ).encode("utf-8")
            await asyncio.to_thread(zf.writestr, "manifest.json", manifest_bytes)

        file_size = await asyncio.to_thread(os.path.getsize, tmp_path)
        save_from_path = getattr(storage, "save_file_from_path", None)
        if callable(save_from_path):
            save_result = save_from_path(storage_key, tmp_path, mime_type)
            if inspect.isawaitable(save_result):
                await save_result
        else:
            zip_bytes = await asyncio.to_thread(Path(tmp_path).read_bytes)
            await storage.save_file_bytes(storage_key, zip_bytes, mime_type)

        completed_payload = {
            **base_payload,
            "status": "completed",
            "progress": 100,
            "file_size": file_size,
            "failed_count": failed_count,
        }
        await _write_export_job_status(status_redis, job_id, completed_payload)
        return completed_payload
    except Exception as exc:
        logger.exception("Batch ZIP export job %s failed", job_id)
        failed_payload = {
            **base_payload,
            "status": "failed",
            "error_code": str(ErrorCode.TASK_EXECUTION_FAILED),
            "error_message": str(exc)[:300],
        }
        await _write_export_job_status(status_redis, job_id, failed_payload)
        return failed_payload
    finally:
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)


async def execute_batch_job(
    ctx: dict[Any, Any],
    batch_id: str,
) -> dict[str, Any]:
    """Fan out a multi-image batch job into per-item ARQ tasks.

    Args:
        ctx: ARQ worker context containing redis, db_session_factory, and provider.
        batch_id: Target BatchJob UUID string.

    Returns:
        Batch coordinator dispatch or terminal summary dictionary.
    """
    from app.services.batch_svc import run_batch_job

    redis_client: aioredis.Redis = ctx["redis"]
    session_factory: async_sessionmaker[AsyncSession] = ctx["db_session_factory"]
    provider: BaseVisionProvider = ctx["vision_provider"]
    return await run_batch_job(
        session_factory,
        redis_client,
        provider,
        uuid.UUID(batch_id),
        storage=ctx.get("storage"),
        http_client=ctx.get("http_client"),
        cache_redis=ctx.get("cache_redis"),
        queue_name=QUEUE_BATCH_ITEM if ctx.get("worker_queue_name") else None,
    )


async def execute_batch_item_job(
    ctx: dict[Any, Any],
    batch_id: str,
    item_id: str,
) -> dict[str, Any]:
    """Execute one BatchJobItem on the isolated batch-item queue.

    Args:
        ctx: ARQ worker context containing redis, db_session_factory, and provider.
        batch_id: Parent BatchJob UUID string.
        item_id: Target BatchJobItem UUID string.

    Returns:
        Per-item execution outcome dictionary.
    """
    from app.services.batch_svc import run_batch_item_job

    enqueue_time = ctx.get("enqueue_time")
    if isinstance(enqueue_time, datetime):
        wait_seconds = max(0.0, (datetime.now(UTC) - enqueue_time).total_seconds())
        queue_label = str(ctx.get("worker_queue_name") or QUEUE_BATCH_ITEM)
        record_arq_queue_wait(queue_label, wait_seconds)

    redis_client: aioredis.Redis = ctx["redis"]
    session_factory: async_sessionmaker[AsyncSession] = ctx["db_session_factory"]
    provider: BaseVisionProvider = ctx["vision_provider"]
    return await run_batch_item_job(
        session_factory,
        redis_client,
        provider,
        uuid.UUID(batch_id),
        uuid.UUID(item_id),
        storage=ctx.get("storage"),
        http_client=ctx.get("http_client"),
        cache_redis=ctx.get("cache_redis"),
    )


class CloudIOWorkerSettings:
    """High-concurrency ARQ worker for cloud AI APIs and composite exports."""

    queue_name: str = QUEUE_IO_CLOUD
    functions: ClassVar[list[Any]] = [
        func(execute_tool_job, timeout=settings.worker_job_timeout_seconds),
        func(verify_plan_job, timeout=settings.worker_job_timeout_seconds),
        func(execute_export_composite_job, timeout=settings.worker_job_timeout_seconds),
    ]
    on_startup = _startup_io_cloud
    on_shutdown = shutdown
    redis_settings: ClassVar[RedisSettings] = RedisSettings.from_dsn(settings.redis_url)
    job_timeout: int = settings.worker_job_timeout_seconds
    max_tries: int = 1
    max_jobs: int = int(getattr(settings, "worker_cloud_max_jobs", 100))
    poll_delay: float = 0.5
    health_check_interval: int = 60


class LocalCVWorkerSettings:
    """Low-concurrency ARQ worker isolated for CPU/ONNX local CV tools."""

    queue_name: str = QUEUE_LOCAL_CV
    functions: ClassVar[list[Any]] = [
        func(execute_tool_job, timeout=settings.worker_job_timeout_seconds),
        func(
            execute_export_batch_zip_job,
            timeout=settings.worker_job_timeout_seconds * 2,
        ),
    ]
    on_startup = _startup_local_cv
    on_shutdown = shutdown
    redis_settings: ClassVar[RedisSettings] = RedisSettings.from_dsn(settings.redis_url)
    job_timeout: int = settings.worker_job_timeout_seconds
    max_tries: int = 1
    max_jobs: int = int(getattr(settings, "worker_local_cv_max_jobs", 2))
    poll_delay: float = 0.5
    health_check_interval: int = 60


class BatchItemWorkerSettings:
    """Isolated ARQ worker for fanned-out batch items and batch ZIP exports."""

    queue_name: str = QUEUE_BATCH_ITEM
    functions: ClassVar[list[Any]] = [
        func(execute_batch_job, timeout=settings.worker_job_timeout_seconds),
        func(execute_batch_item_job, timeout=settings.worker_job_timeout_seconds),
        func(
            execute_export_batch_zip_job,
            timeout=settings.worker_job_timeout_seconds * 2,
        ),
    ]
    on_startup = _startup_batch_item
    on_shutdown = shutdown
    redis_settings: ClassVar[RedisSettings] = RedisSettings.from_dsn(settings.redis_url)
    job_timeout: int = settings.worker_job_timeout_seconds
    max_tries: int = 1
    max_jobs: int = int(getattr(settings, "worker_batch_item_max_jobs", 20))
    poll_delay: float = 0.5
    health_check_interval: int = 60


class ControlWorkerSettings:
    """Dedicated ARQ worker for plan recovery cron, verification, and batch fan-out."""

    queue_name: str = QUEUE_CONTROL
    functions: ClassVar[list[Any]] = [
        func(verify_plan_job, timeout=settings.worker_job_timeout_seconds),
        func(execute_batch_job, timeout=settings.worker_job_timeout_seconds),
    ]
    cron_jobs: ClassVar[list[Any]] = [
        cron(recover_plans, second=0, run_at_startup=True)
    ]
    on_startup = _startup_control
    on_shutdown = shutdown
    redis_settings: ClassVar[RedisSettings] = RedisSettings.from_dsn(settings.redis_url)
    job_timeout: int = settings.worker_job_timeout_seconds
    max_tries: int = 1
    max_jobs: int = int(getattr(settings, "worker_control_max_jobs", 10))
    poll_delay: float = 0.5
    health_check_interval: int = 60


class WorkerSettings:
    """Backward-compatible unified ARQ Worker configuration for single-process dev."""

    functions: ClassVar[list[Any]] = [
        func(execute_tool_job, timeout=settings.worker_job_timeout_seconds),
        func(verify_plan_job, timeout=settings.worker_job_timeout_seconds),
        func(execute_batch_job, timeout=settings.worker_job_timeout_seconds * 4),
        func(execute_batch_item_job, timeout=settings.worker_job_timeout_seconds),
        func(execute_export_composite_job, timeout=settings.worker_job_timeout_seconds),
        func(
            execute_export_batch_zip_job,
            timeout=settings.worker_job_timeout_seconds * 2,
        ),
    ]
    cron_jobs: ClassVar[list[Any]] = [
        cron(recover_plans, second=0, run_at_startup=True)
    ]
    on_startup = _startup_unified
    on_shutdown = shutdown
    redis_settings: ClassVar[RedisSettings] = RedisSettings.from_dsn(settings.redis_url)
    job_timeout: int = settings.worker_job_timeout_seconds
    max_tries: int = 1
    max_jobs: int = settings.worker_max_jobs
    poll_delay: float = 0.5
    health_check_interval: int = 60
