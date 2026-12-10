"""Fault-isolated batch image processing pipeline runner."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import json
import logging
from typing import TYPE_CHECKING, Any, cast
import uuid

from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from app.core.errors import ErrorCode
from app.models.asset import Asset
from app.models.batch_job import BatchJob, BatchJobItem
from app.models.provider_config import UserProviderConfig
from app.providers.cloud_provider import CloudAPIProvider
from app.providers.tasks import VisionTask
from app.schemas.batch import (
    BATCH_ASPECT_DIMENSIONS,
    BatchStepSpec,
)
from app.schemas.layer_doc import ColorAdjustments, LayerDocument, LayerNode
from app.schemas.style_preset import STYLE_PRESETS, preset_patch
from app.services import queue_svc
from app.services.brand_kit_svc import resolve_runtime_brand_kit
from app.services.image_svc import inspect_image_bytes
from app.services.provider_settings_svc import load_user_config
from app.services.render_svc import render_document
from app.services.storage_svc import StorageService

if TYPE_CHECKING:
    from arq.connections import ArqRedis
    import httpx
    import redis.asyncio as aioredis
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.providers.base import BaseVisionProvider

logger = logging.getLogger(__name__)

QUEUE_BATCH_ITEM = "q:batch_item"

TERMINAL_BATCH_STATUSES = frozenset(
    {"completed", "partial_failed", "failed", "cancelled"}
)
_PRESET_MAP = {preset.id: preset for preset in STYLE_PRESETS}


async def publish_batch_event(
    redis_client: aioredis.Redis,
    batch_id: uuid.UUID | str,
    payload: dict[str, Any],
) -> None:
    """Publish a structured progress or terminal event for a batch job.

    Args:
        redis_client: Active async Redis client.
        batch_id: Target BatchJob UUID.
        payload: JSON-serializable event dictionary.
    """
    channel = f"batch:{batch_id}:events"
    await redis_client.publish(channel, json.dumps(payload, default=str))


def _resize_aspect_bytes(image_bytes: bytes, target_w: int, target_h: int) -> bytes:
    """Smart-crop and resize an image to exact target dimensions using pyvips.

    Args:
        image_bytes: Encoded input image bytes.
        target_w: Desired output width in pixels.
        target_h: Desired output height in pixels.

    Returns:
        PNG-encoded resized image bytes.
    """
    import pyvips

    img = pyvips.Image.new_from_buffer(image_bytes, "")
    scale = max(target_w / max(1, img.width), target_h / max(1, img.height))
    resized = img.resize(scale)
    if resized.width < target_w or resized.height < target_h:
        resized = img.resize(
            max(
                (target_w + 1) / max(1, img.width),
                (target_h + 1) / max(1, img.height),
            )
        )
    if resized.width < target_w or resized.height < target_h:
        resized = resized.embed(
            0,
            0,
            max(resized.width, target_w),
            max(resized.height, target_h),
            extend=pyvips.enums.Extend.COPY,
        )
    cropped = resized.smartcrop(
        target_w,
        target_h,
        interesting=pyvips.enums.Interesting.CENTRE,
    )
    return bytes(cropped.write_to_buffer(".png"))


def _composite_subject_over_bg(subject_bytes: bytes, bg_bytes: bytes) -> bytes:
    """Composite an RGBA foreground subject centered over a generated backdrop.

    Args:
        subject_bytes: Cutout foreground image bytes (RGBA).
        bg_bytes: Background image bytes.

    Returns:
        PNG-encoded composited image bytes.
    """
    import pyvips

    fg = pyvips.Image.new_from_buffer(subject_bytes, "")
    bg = pyvips.Image.new_from_buffer(bg_bytes, "")
    if bg.width != fg.width or bg.height != fg.height:
        bg = bg.thumbnail_image(
            fg.width, height=fg.height, size=pyvips.enums.Size.FORCE
        )
    if not fg.hasalpha():
        fg = fg.bandjoin(255)
    if not bg.hasalpha():
        bg = bg.bandjoin(255)
    composited = bg.composite2(fg, pyvips.enums.BlendMode.OVER)
    return bytes(composited.write_to_buffer(".png"))


def _composite_brand_logo_bytes(base_bytes: bytes, logo_bytes: bytes) -> bytes:
    """Composite a brand logo within 12% width/height bounds in bottom-right corner.

    Args:
        base_bytes: Encoded base image bytes.
        logo_bytes: Encoded brand logo image bytes.

    Returns:
        PNG-encoded image bytes with the brand logo composited.
    """
    import pyvips

    base = (
        pyvips.Image.new_from_buffer(base_bytes, "").colourspace("srgb").cast("uchar")
    )
    logo = (
        pyvips.Image.new_from_buffer(logo_bytes, "").colourspace("srgb").cast("uchar")
    )
    max_w = max(16, round(base.width * 0.12))
    max_h = max(16, round(base.height * 0.12))
    scale = min(max_w / max(1, logo.width), max_h / max(1, logo.height))
    resized_logo = logo.resize(scale)
    if not base.hasalpha():
        base = base.bandjoin(255)
    if not resized_logo.hasalpha():
        resized_logo = resized_logo.bandjoin(255)
    margin_x = round(base.width * 0.04)
    margin_y = round(base.height * 0.04)
    pos_x = max(0, base.width - resized_logo.width - margin_x)
    pos_y = max(0, base.height - resized_logo.height - margin_y)
    composited = base.composite2(
        resized_logo,
        pyvips.enums.BlendMode.OVER,
        x=pos_x,
        y=pos_y,
    )
    return bytes(composited.write_to_buffer(".png"))


def _apply_color_bytes(image_bytes: bytes, adjustments: ColorAdjustments) -> bytes:
    """Apply non-destructive ColorAdjustments via the shared document renderer.

    Args:
        image_bytes: Encoded input image bytes.
        adjustments: ColorAdjustments parameters to render.

    Returns:
        PNG-encoded color-adjusted image bytes.
    """
    meta, _ = inspect_image_bytes(image_bytes)
    temp_asset_id = uuid.uuid4()
    doc = LayerDocument(
        canvas_width=meta.width,
        canvas_height=meta.height,
        layers=[
            LayerNode(
                name="Batch Layer",
                kind="raster",
                role="base",
                asset_id=temp_asset_id,
                adjustments=adjustments,
                z_index=0,
            )
        ],
    )
    return render_document(doc, {temp_asset_id: image_bytes}, scale=1.0)


async def apply_batch_step(
    image_bytes: bytes,
    step: BatchStepSpec,
    *,
    provider: BaseVisionProvider,
    user_id: uuid.UUID,
) -> bytes:
    """Execute one validated pipeline step on an image byte buffer.

    Args:
        image_bytes: Current image bytes.
        step: Validated BatchStepSpec to apply.
        provider: Vision provider for async model steps.
        user_id: Owner UUID for provider quota tracking.

    Returns:
        Transformed image bytes.

    Raises:
        ValueError: If a step configuration or provider output is invalid.
    """
    if step.step_type == "remove_background":
        result = await provider.run_task(
            VisionTask.REMOVE_BACKGROUND,
            user_id=user_id,
            image_data=image_bytes,
        )
        return cast("bytes", result.output)

    if step.step_type == "replace_background":
        cutout_res = await provider.run_task(
            VisionTask.REMOVE_BACKGROUND,
            user_id=user_id,
            image_data=image_bytes,
        )
        cutout_bytes = cast("bytes", cutout_res.output)
        meta, _ = await asyncio.to_thread(inspect_image_bytes, cutout_bytes)
        bg_w = min(max(64, (meta.width // 64) * 64 or 1024), 2048)
        bg_h = min(max(64, (meta.height // 64) * 64 or 1024), 2048)
        gen_res = await provider.run_task(
            VisionTask.GENERATE,
            user_id=user_id,
            prompt=(step.prompt or "clean studio background").strip(),
            width=bg_w,
            height=bg_h,
            count=1,
        )
        generated = cast("list[bytes]", gen_res.output)
        if not generated:
            raise ValueError("Background generation returned no images")
        return await asyncio.to_thread(
            _composite_subject_over_bg, cutout_bytes, generated[0]
        )

    if step.step_type == "apply_style_preset":
        preset = _PRESET_MAP.get(step.preset_id or "")
        if preset is None:
            raise ValueError(f"Unknown style preset: {step.preset_id}")
        adjustments = ColorAdjustments(**preset_patch(preset))
        return await asyncio.to_thread(_apply_color_bytes, image_bytes, adjustments)

    if step.step_type == "adjust_color":
        if step.adjustments is None:
            raise ValueError("adjust_color requires adjustments")
        return await asyncio.to_thread(
            _apply_color_bytes, image_bytes, step.adjustments
        )

    if step.step_type == "resize_aspect":
        if step.aspect_ratio is None:
            raise ValueError("resize_aspect requires aspect_ratio")
        target_w, target_h = BATCH_ASPECT_DIMENSIONS[step.aspect_ratio]
        return await asyncio.to_thread(
            _resize_aspect_bytes, image_bytes, target_w, target_h
        )

    if step.step_type == "upscale":
        scale = float(step.scale or 2.0)
        result = await provider.run_task(
            VisionTask.UPSCALE,
            user_id=user_id,
            image_data=image_bytes,
            scale=scale,
        )
        return cast("bytes", result.output)

    raise ValueError(f"Unsupported batch step type: {step.step_type}")


def _compute_terminal_batch_status(completed_items: int, failed_items: int) -> str:
    """Derive terminal BatchJob status from final item counts.

    Args:
        completed_items: Number of succeeded items.
        failed_items: Number of failed items.

    Returns:
        Terminal status string (`completed`, `partial_failed`, or `failed`).
    """
    if failed_items == 0:
        return "completed"
    if completed_items > 0:
        return "partial_failed"
    return "failed"


async def _cas_settle_batch_if_done(
    db: AsyncSession,
    batch_id: uuid.UUID,
    *,
    total_items: int,
    completed_items: int,
    failed_items: int,
    current_status: str,
    now: datetime,
) -> str | None:
    """Atomically settle a running BatchJob when all items have reached terminal state.

    Args:
        db: Active database session.
        batch_id: Target BatchJob UUID.
        total_items: Total items belonging to the batch.
        completed_items: Updated succeeded item count.
        failed_items: Updated failed item count.
        current_status: Observed BatchJob status from the atomic increment.
        now: Settlement timestamp.

    Returns:
        Final terminal status if this transaction won the CAS transition, else None.
    """
    if current_status != "running" or completed_items + failed_items < total_items:
        return None
    final_status = _compute_terminal_batch_status(completed_items, failed_items)
    cas = await db.execute(
        update(BatchJob)
        .where(BatchJob.id == batch_id, BatchJob.status == "running")
        .values(status=final_status, finished_at=now, updated_at=now)
        .returning(BatchJob.id)
    )
    if cas.scalar_one_or_none() is not None:
        return final_status
    return None


async def dispatch_batch_items(
    session_factory: async_sessionmaker[AsyncSession],
    redis_client: aioredis.Redis,
    batch_id: uuid.UUID,
    *,
    arq_pool: ArqRedis | None = None,
    queue_name: str | None = QUEUE_BATCH_ITEM,
) -> dict[str, Any]:
    """Mark a BatchJob running and fan out queued items onto `q:batch_item`.

    Args:
        session_factory: Async SQLAlchemy session maker.
        redis_client: Async Redis client for SSE event publication.
        batch_id: Target BatchJob UUID.
        arq_pool: Optional ARQ Redis pool override for tests.
        queue_name: Target ARQ queue name (None for default single-process queue).

    Returns:
        Dispatch or terminal summary dictionary.
    """
    now = datetime.now(UTC)
    async with session_factory() as db:
        stmt = (
            select(BatchJob)
            .where(BatchJob.id == batch_id)
            .options(selectinload(BatchJob.items))
        )
        result = await db.execute(stmt)
        job = result.scalar_one_or_none()
        if job is None:
            logger.error("BatchJob %s not found", batch_id)
            return {"error": "BatchJob not found"}

        if job.status in TERMINAL_BATCH_STATUSES:
            return {"batch_id": str(batch_id), "status": job.status}

        job.status = "running"
        job.updated_at = now
        total_items = job.total_items
        completed_items = job.completed_items
        failed_items = job.failed_items
        queued_item_ids = [item.id for item in job.items if item.status == "queued"]

        settled_status: str | None = None
        if not queued_item_ids and completed_items + failed_items >= total_items:
            settled_status = await _cas_settle_batch_if_done(
                db,
                batch_id,
                total_items=total_items,
                completed_items=completed_items,
                failed_items=failed_items,
                current_status="running",
                now=now,
            )
        await db.commit()

    await publish_batch_event(
        redis_client,
        batch_id,
        {
            "event_type": "batch_started",
            "batch_id": str(batch_id),
            "status": "running",
            "total_items": total_items,
            "completed_items": completed_items,
            "failed_items": failed_items,
        },
    )

    if settled_status is not None:
        summary = {
            "event_type": "batch_completed",
            "batch_id": str(batch_id),
            "status": settled_status,
            "total_items": total_items,
            "completed_items": completed_items,
            "failed_items": failed_items,
        }
        await publish_batch_event(redis_client, batch_id, summary)
        return summary

    pool = arq_pool or await queue_svc.get_arq_pool()
    for item_id in queued_item_ids:
        enqueue_kwargs: dict[str, Any] = {"_job_id": f"batch_item:{item_id}"}
        if queue_name is not None:
            enqueue_kwargs["_queue_name"] = queue_name
        await pool.enqueue_job(
            "execute_batch_item_job",
            str(batch_id),
            str(item_id),
            **enqueue_kwargs,
        )

    return {
        "event_type": "batch_dispatched",
        "batch_id": str(batch_id),
        "status": "running",
        "total_items": total_items,
        "dispatched_items": len(queued_item_ids),
    }


async def run_batch_job(
    session_factory: async_sessionmaker[AsyncSession],
    redis_client: aioredis.Redis,
    provider: BaseVisionProvider,
    batch_id: uuid.UUID,
    *,
    storage: StorageService | None = None,
    http_client: httpx.AsyncClient | None = None,
    cache_redis: aioredis.Redis | None = None,
    arq_pool: ArqRedis | None = None,
    queue_name: str | None = QUEUE_BATCH_ITEM,
) -> dict[str, Any]:
    """Coordinate a BatchJob by fanning out queued items onto `q:batch_item`.

    Args:
        session_factory: Async SQLAlchemy session maker.
        redis_client: Async Redis client for SSE event publication.
        provider: Default vision provider instance (retained for signature compat).
        batch_id: Target BatchJob UUID.
        storage: Optional StorageService override (retained for signature compat).
        http_client: Optional shared HTTP client (retained for signature compat).
        cache_redis: Optional cache Redis client (retained for signature compat).
        arq_pool: Optional ARQ pool override for tests.
        queue_name: Target ARQ queue name (None for single-process default queue).

    Returns:
        Dispatch or terminal batch summary dictionary.
    """
    _ = (provider, storage, http_client, cache_redis)
    return await dispatch_batch_items(
        session_factory,
        redis_client,
        batch_id,
        arq_pool=arq_pool,
        queue_name=queue_name,
    )


async def run_batch_item_job(
    session_factory: async_sessionmaker[AsyncSession],
    redis_client: aioredis.Redis,
    provider: BaseVisionProvider,
    batch_id: uuid.UUID,
    item_id: uuid.UUID,
    *,
    storage: StorageService | None = None,
    http_client: httpx.AsyncClient | None = None,
    cache_redis: aioredis.Redis | None = None,
) -> dict[str, Any]:
    """Execute one BatchJobItem with short DB transactions, heartbeat lease, and CAS.

    Args:
        session_factory: Async SQLAlchemy session maker.
        redis_client: Async Redis client for SSE events and heartbeat leases.
        provider: Default vision provider instance.
        batch_id: Parent BatchJob UUID.
        item_id: Target BatchJobItem UUID.
        storage: Optional StorageService singleton.
        http_client: Optional shared HTTP/2 client for BYOK provider construction.
        cache_redis: Optional cache Redis client for distributed rate limiting.

    Returns:
        Per-item execution outcome dictionary.

    Raises:
        FileNotFoundError: Handled internally when the source asset is missing.
    """
    from app.worker.worker import heartbeat_lease

    storage_svc = storage or StorageService()
    active_provider = provider
    logo_storage_key: str | None = None
    src_storage_key: str | None = None
    brand_kit_id: uuid.UUID | None = None

    # 1. Short DB transaction: claim item and load immutable metadata.
    async with session_factory() as db:
        item_res = await db.execute(
            select(BatchJobItem)
            .where(
                BatchJobItem.id == item_id,
                BatchJobItem.batch_job_id == batch_id,
            )
            .with_for_update()
        )
        item = item_res.scalar_one_or_none()
        if item is None:
            return {"status": "missing", "item_id": str(item_id)}

        job = await db.get(BatchJob, batch_id)
        if job is None:
            return {"status": "missing", "batch_id": str(batch_id)}

        if job.status == "cancelled" or job.status in TERMINAL_BATCH_STATUSES:
            await db.commit()
            return {"status": job.status, "skipped": True, "item_id": str(item_id)}

        if item.status != "queued":
            await db.commit()
            return {"status": item.status, "skipped": True, "item_id": str(item_id)}

        user_id = job.user_id
        item_index = item.item_index
        brand_kit_id = job.brand_kit_id
        steps = [BatchStepSpec.model_validate(raw) for raw in job.pipeline_steps]

        if job.brand_kit_id is not None:
            resolved_kit = await resolve_runtime_brand_kit(
                db, user_id, job.brand_kit_id
            )
            if resolved_kit is not None:
                brand_style = resolved_kit.brand_kit.style_prompt.strip()
                if brand_style:
                    steps = [
                        step.model_copy(
                            update={
                                "prompt": (
                                    f"{(step.prompt or '').strip()}, {brand_style}"
                                ).strip(", ")
                            }
                        )
                        if step.step_type == "replace_background"
                        else step
                        for step in steps
                    ]
                if job.apply_brand_logo and resolved_kit.logo_asset is not None:
                    logo_storage_key = resolved_kit.logo_asset.storage_key

        user_config = await load_user_config(db, user_id)
        if isinstance(user_config, UserProviderConfig):
            active_provider = await CloudAPIProvider.for_user(
                db,
                user_id,
                http_client=http_client,
                redis_client=cache_redis,
            )

        src_asset = await db.get(Asset, item.source_asset_id)
        if src_asset is not None and src_asset.user_id == user_id:
            src_storage_key = src_asset.storage_key

        item.status = "running"
        item.progress = 10
        item.started_at = datetime.now(UTC)
        await db.commit()

    # 2. Execute external storage/provider/CPU work outside DB transactions
    #    while maintaining a 30s Redis heartbeat lease.
    lease_key = f"batch:lease:{batch_id}:{item_id}"
    parent_lease_key = f"batch:lease:{batch_id}"
    lease_redis = cache_redis or redis_client
    async with heartbeat_lease(
        lease_redis,
        lease_key,
        extra_refresh_keys=(parent_lease_key,),
    ):
        await publish_batch_event(
            redis_client,
            batch_id,
            {
                "event_type": "item_progress",
                "batch_id": str(batch_id),
                "item_id": str(item_id),
                "item_index": item_index,
                "status": "running",
                "progress": 10,
            },
        )

        try:
            if src_storage_key is None:
                raise FileNotFoundError("Source asset missing or inaccessible")

            current_bytes = await storage_svc.read_file_bytes(src_storage_key)

            brand_logo_bytes: bytes | None = None
            if logo_storage_key is not None:
                try:
                    candidate_logo = await storage_svc.read_file_bytes(logo_storage_key)
                    await asyncio.to_thread(inspect_image_bytes, candidate_logo)
                    brand_logo_bytes = candidate_logo
                except Exception:
                    logger.warning(
                        "Brand kit %s logo file missing or unreadable; "
                        "skipping logo composite",
                        brand_kit_id,
                        exc_info=True,
                    )
                    brand_logo_bytes = None

            step_count = max(1, len(steps))
            for idx, step in enumerate(steps):
                # Short read check for mid-run cancellation.
                async with session_factory() as check_db:
                    status_res = await check_db.execute(
                        select(BatchJob.status).where(BatchJob.id == batch_id)
                    )
                    if status_res.scalar_one_or_none() == "cancelled":
                        await check_db.execute(
                            update(BatchJobItem)
                            .where(
                                BatchJobItem.id == item_id,
                                BatchJobItem.status == "running",
                            )
                            .values(status="cancelled", finished_at=datetime.now(UTC))
                        )
                        await check_db.commit()
                        return {
                            "status": "cancelled",
                            "batch_id": str(batch_id),
                            "item_id": str(item_id),
                        }

                current_bytes = await apply_batch_step(
                    current_bytes,
                    step,
                    provider=active_provider,
                    user_id=user_id,
                )
                progress = min(90, 10 + int(((idx + 1) / step_count) * 80))
                async with session_factory() as prog_db:
                    await prog_db.execute(
                        update(BatchJobItem)
                        .where(
                            BatchJobItem.id == item_id,
                            BatchJobItem.status == "running",
                        )
                        .values(progress=progress)
                    )
                    await prog_db.commit()
                await publish_batch_event(
                    redis_client,
                    batch_id,
                    {
                        "event_type": "item_progress",
                        "batch_id": str(batch_id),
                        "item_id": str(item_id),
                        "item_index": item_index,
                        "status": "running",
                        "progress": progress,
                    },
                )

            if brand_logo_bytes is not None:
                current_bytes = await asyncio.to_thread(
                    _composite_brand_logo_bytes, current_bytes, brand_logo_bytes
                )

            meta, blurhash = await asyncio.to_thread(inspect_image_bytes, current_bytes)
            out_asset_id = uuid.uuid4()
            key = f"users/{user_id}/batches/{batch_id}/{out_asset_id}.png"
            await storage_svc.save_file_bytes(key, current_bytes, "image/png")

            # 3. Short final DB transaction: insert Asset, settle item, atomic counter.
            now = datetime.now(UTC)
            settled_status: str | None = None
            total_items = 0
            completed_items = 0
            failed_items = 0
            async with session_factory() as db:
                out_asset = Asset(
                    id=out_asset_id,
                    user_id=user_id,
                    storage_key=key,
                    mime_type="image/png",
                    width=meta.width,
                    height=meta.height,
                    file_size=len(current_bytes),
                    has_alpha=meta.has_alpha,
                    blurhash=blurhash,
                )
                db.add(out_asset)
                item_upd = await db.execute(
                    update(BatchJobItem)
                    .where(
                        BatchJobItem.id == item_id,
                        BatchJobItem.status == "running",
                    )
                    .values(
                        output_asset_id=out_asset_id,
                        status="succeeded",
                        progress=100,
                        finished_at=now,
                    )
                    .returning(BatchJobItem.id)
                )
                if item_upd.scalar_one_or_none() is None:
                    await db.rollback()
                    return {"status": "skipped", "item_id": str(item_id)}

                counter_res = await db.execute(
                    update(BatchJob)
                    .where(BatchJob.id == batch_id)
                    .values(
                        completed_items=BatchJob.completed_items + 1,
                        updated_at=now,
                    )
                    .returning(
                        BatchJob.total_items,
                        BatchJob.completed_items,
                        BatchJob.failed_items,
                        BatchJob.status,
                    )
                )
                row = counter_res.one()
                total_items, completed_items, failed_items, current_status = (
                    int(row[0]),
                    int(row[1]),
                    int(row[2]),
                    str(row[3]),
                )
                settled_status = await _cas_settle_batch_if_done(
                    db,
                    batch_id,
                    total_items=total_items,
                    completed_items=completed_items,
                    failed_items=failed_items,
                    current_status=current_status,
                    now=now,
                )
                await db.commit()

            await publish_batch_event(
                redis_client,
                batch_id,
                {
                    "event_type": "item_completed",
                    "batch_id": str(batch_id),
                    "item_id": str(item_id),
                    "item_index": item_index,
                    "status": "succeeded",
                    "progress": 100,
                    "output_asset_id": str(out_asset_id),
                    "completed_items": completed_items,
                    "failed_items": failed_items,
                },
            )
            if settled_status is not None:
                await publish_batch_event(
                    redis_client,
                    batch_id,
                    {
                        "event_type": "batch_completed",
                        "batch_id": str(batch_id),
                        "status": settled_status,
                        "total_items": total_items,
                        "completed_items": completed_items,
                        "failed_items": failed_items,
                    },
                )
            return {
                "status": "succeeded",
                "batch_id": str(batch_id),
                "item_id": str(item_id),
                "output_asset_id": str(out_asset_id),
                "completed_items": completed_items,
                "failed_items": failed_items,
                "batch_status": settled_status or "running",
            }
        except Exception as exc:
            logger.warning("Batch %s item %s failed: %s", batch_id, item_id, exc)
            now = datetime.now(UTC)
            error_code = str(ErrorCode.TASK_EXECUTION_FAILED)
            error_message = str(exc)[:500]
            settled_status = None
            total_items = 0
            completed_items = 0
            failed_items = 0
            observed_progress = 10
            async with session_factory() as db:
                item_upd = await db.execute(
                    update(BatchJobItem)
                    .where(
                        BatchJobItem.id == item_id,
                        BatchJobItem.status == "running",
                    )
                    .values(
                        status="failed",
                        error_code=error_code,
                        error_message=error_message,
                        finished_at=now,
                    )
                    .returning(BatchJobItem.progress)
                )
                prog_val = item_upd.scalar_one_or_none()
                if prog_val is None:
                    await db.commit()
                    return {"status": "skipped", "item_id": str(item_id)}
                observed_progress = int(prog_val)

                counter_res = await db.execute(
                    update(BatchJob)
                    .where(BatchJob.id == batch_id)
                    .values(
                        failed_items=BatchJob.failed_items + 1,
                        updated_at=now,
                    )
                    .returning(
                        BatchJob.total_items,
                        BatchJob.completed_items,
                        BatchJob.failed_items,
                        BatchJob.status,
                    )
                )
                row = counter_res.one()
                total_items, completed_items, failed_items, current_status = (
                    int(row[0]),
                    int(row[1]),
                    int(row[2]),
                    str(row[3]),
                )
                settled_status = await _cas_settle_batch_if_done(
                    db,
                    batch_id,
                    total_items=total_items,
                    completed_items=completed_items,
                    failed_items=failed_items,
                    current_status=current_status,
                    now=now,
                )
                await db.commit()

            await publish_batch_event(
                redis_client,
                batch_id,
                {
                    "event_type": "item_failed",
                    "batch_id": str(batch_id),
                    "item_id": str(item_id),
                    "item_index": item_index,
                    "status": "failed",
                    "progress": observed_progress,
                    "error_code": error_code,
                    "error_message": error_message,
                    "completed_items": completed_items,
                    "failed_items": failed_items,
                },
            )
            if settled_status is not None:
                await publish_batch_event(
                    redis_client,
                    batch_id,
                    {
                        "event_type": "batch_completed",
                        "batch_id": str(batch_id),
                        "status": settled_status,
                        "total_items": total_items,
                        "completed_items": completed_items,
                        "failed_items": failed_items,
                    },
                )
            return {
                "status": "failed",
                "batch_id": str(batch_id),
                "item_id": str(item_id),
                "error_code": error_code,
                "completed_items": completed_items,
                "failed_items": failed_items,
                "batch_status": settled_status or "running",
            }
