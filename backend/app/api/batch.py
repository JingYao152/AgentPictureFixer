"""Multi-image batch processing pipeline API endpoints."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime
import io
import json
import logging
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, Any
import uuid
import zipfile

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.assets import open_short_db_session
from app.api.auth import get_current_user, load_user_from_request
from app.api.events import (
    _SLOW_CONSUMER_RECONNECT_FRAME,
    resolve_last_event_id,
    wait_for_sse_frame,
)
from app.core.database import async_session_factory, get_db_session
from app.core.errors import AppError, ErrorCode
from app.core.metrics import decrement_sse_connections, increment_sse_connections
from app.models.asset import Asset
from app.models.batch_job import BatchJob, BatchJobItem
from app.models.user import User
from app.schemas.batch import (
    MAX_BATCH_ITEMS,
    BatchJobDetailResponse,
    BatchJobItemResponse,
    BatchJobResponse,
    BatchStepSpec,
    CreateBatchJobRequest,
)
from app.schemas.errors import ERROR_RESPONSES
from app.services import queue_svc
from app.services.batch_svc import TERMINAL_BATCH_STATUSES, publish_batch_event
from app.services.brand_kit_svc import require_owned_brand_kit
from app.services.queue_svc import (
    QueueService,
    SSEFrame,
    SSEPubSubMultiplexer,
    get_redis_client,
    get_sse_multiplexer,
    is_event_id_newer,
    replay_sse_stream,
)
from app.services.quota_svc import QueueFullError, ensure_batch_queue_slot
from app.services.storage_svc import storage_service

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

router = APIRouter(prefix="/batch-jobs", tags=["Batch Jobs"], responses=ERROR_RESPONSES)
logger = logging.getLogger(__name__)
_UNSAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def _sanitize_batch_filename(raw_name: str, fallback: str) -> str:
    """Strip directory segments (POSIX and Windows) and unsafe filename chars.

    Args:
        raw_name: Client-supplied source filename.
        fallback: Default filename when `raw_name` sanitizes to empty.

    Returns:
        Safe single-segment filename capped at 255 characters.
    """
    normalized = raw_name.strip().replace("\\", "/")
    base = PurePosixPath(normalized).name if normalized else ""
    cleaned = _UNSAFE_FILENAME_RE.sub("_", base).strip(" .")
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    return cleaned[:255]


def _build_batch_zip_bytes(
    archive_entries: list[tuple[str, bytes]],
    manifest: dict[str, Any],
) -> bytes:
    """Compress exported PNG outputs and manifest.json into an in-memory ZIP.

    Args:
        archive_entries: List of `(archive_filename, png_bytes)` pairs.
        manifest: JSON-serializable batch export manifest.

    Returns:
        Compressed ZIP archive bytes.
    """
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_STORED) as zf:
        for out_name, data in archive_entries:
            zf.writestr(out_name, data)
        zf.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
    return zip_buffer.getvalue()


def _serialize_batch_job(job: BatchJob) -> BatchJobResponse:
    """Serialize a BatchJob ORM row to its summary response schema.

    Args:
        job: Persisted BatchJob row.

    Returns:
        BatchJobResponse instance.
    """
    return BatchJobResponse(
        id=job.id,
        title=job.title,
        status=job.status,
        pipeline_steps=[BatchStepSpec.model_validate(s) for s in job.pipeline_steps],
        brand_kit_id=job.brand_kit_id,
        apply_brand_logo=job.apply_brand_logo,
        total_items=job.total_items,
        completed_items=job.completed_items,
        failed_items=job.failed_items,
        created_at=job.created_at,
        updated_at=job.updated_at,
        finished_at=job.finished_at,
    )


def _serialize_batch_detail(
    job: BatchJob,
    *,
    items: list[BatchJobItem] | None = None,
) -> BatchJobDetailResponse:
    """Serialize a BatchJob ORM row along with its ordered items.

    Args:
        job: Persisted BatchJob row with loaded items.
        items: Optional explicit item list to avoid lazy relationship access.

    Returns:
        BatchJobDetailResponse instance.
    """
    resolved_items = job.items if items is None else items
    return BatchJobDetailResponse(
        id=job.id,
        title=job.title,
        status=job.status,
        pipeline_steps=[BatchStepSpec.model_validate(s) for s in job.pipeline_steps],
        brand_kit_id=job.brand_kit_id,
        apply_brand_logo=job.apply_brand_logo,
        total_items=job.total_items,
        completed_items=job.completed_items,
        failed_items=job.failed_items,
        created_at=job.created_at,
        updated_at=job.updated_at,
        finished_at=job.finished_at,
        items=[BatchJobItemResponse.model_validate(item) for item in resolved_items],
    )


async def _require_owned_batch(
    db: AsyncSession,
    batch_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    with_items: bool = False,
) -> BatchJob:
    """Load an owned BatchJob or raise 404 batch.not_found.

    Args:
        db: Active database session.
        batch_id: Target BatchJob UUID.
        user_id: Authenticated user UUID.
        with_items: Whether to eager-load `items`.

    Returns:
        Owned BatchJob instance.

    Raises:
        AppError: If the batch job does not exist or belongs to another user.
    """
    stmt = select(BatchJob).where(BatchJob.id == batch_id, BatchJob.user_id == user_id)
    if with_items:
        stmt = stmt.options(selectinload(BatchJob.items))
    result = await db.execute(stmt)
    job = result.scalar_one_or_none()
    if job is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.BATCH_NOT_FOUND,
            detail="Batch job not found",
        )
    return job


@router.post(
    "",
    response_model=BatchJobDetailResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Create and enqueue a multi-image batch processing job",
)
async def create_batch_job(
    payload: CreateBatchJobRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> BatchJobDetailResponse:
    """Validate up to 20 owned source assets, persist a BatchJob, and enqueue it.

    Args:
        payload: Batch title, source asset IDs, and ordered pipeline steps.
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        Created batch job details with all items in `queued` state.

    Raises:
        AppError: If the batch is empty, exceeds 20 items, or references missing assets.
    """
    if len(payload.asset_ids) == 0:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.BATCH_EMPTY,
            detail="Batch processing requires at least one image",
        )
    if len(payload.asset_ids) > MAX_BATCH_ITEMS:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.BATCH_TOO_LARGE,
            detail=(
                f"Batch processing is limited to a maximum of {MAX_BATCH_ITEMS} images"
            ),
            params={"limit": MAX_BATCH_ITEMS},
        )

    unique_ids = set(payload.asset_ids)
    asset_result = await db.execute(
        select(Asset).where(
            Asset.id.in_(unique_ids),
            Asset.user_id == current_user.id,
        )
    )
    owned_assets = {asset.id: asset for asset in asset_result.scalars().all()}
    for asset_id in payload.asset_ids:
        if asset_id not in owned_assets:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                error_code=ErrorCode.ASSET_NOT_FOUND,
                detail="One or more source assets were not found",
            )

    if payload.brand_kit_id is not None:
        await require_owned_brand_kit(db, current_user.id, payload.brand_kit_id)

    try:
        await ensure_batch_queue_slot(db, current_user.id)
    except QueueFullError as exc:
        raise AppError(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            error_code=ErrorCode.JOB_QUEUE_FULL,
            detail=str(exc),
            params={"limit": exc.limit},
        ) from exc

    job = BatchJob(
        user_id=current_user.id,
        title=payload.title.strip() or "Batch Job",
        status="queued",
        pipeline_steps=[
            step.model_dump(mode="json", exclude_none=True) for step in payload.steps
        ],
        brand_kit_id=payload.brand_kit_id,
        apply_brand_logo=payload.apply_brand_logo,
        total_items=len(payload.asset_ids),
        completed_items=0,
        failed_items=0,
    )
    db.add(job)
    await db.flush()

    created_items: list[BatchJobItem] = []
    for index, asset_id in enumerate(payload.asset_ids):
        raw_name = payload.filenames.get(str(asset_id), "")
        fallback_name = f"image_{index + 1:02d}.png"
        filename = _sanitize_batch_filename(raw_name, fallback_name)
        item = BatchJobItem(
            batch_job_id=job.id,
            item_index=index,
            source_asset_id=asset_id,
            source_filename=filename,
            status="queued",
            progress=0,
        )
        db.add(item)
        created_items.append(item)

    await db.commit()
    await db.refresh(job)
    for item in created_items:
        await db.refresh(item)

    try:
        await QueueService.enqueue_batch_job(job.id)
    except Exception as exc:
        logger.exception("Failed to enqueue batch job %s", job.id)
        now = datetime.now(UTC)
        job.status = "failed"
        job.failed_items = len(created_items)
        job.finished_at = now
        job.updated_at = now
        for item in created_items:
            item.status = "failed"
            item.error_code = str(ErrorCode.TASK_EXECUTION_FAILED)
            item.error_message = "Failed to enqueue batch job"
            item.finished_at = now
        await db.commit()
        raise AppError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code=ErrorCode.TASK_EXECUTION_FAILED,
            detail="Failed to enqueue batch job",
        ) from exc
    return _serialize_batch_detail(job, items=created_items)


@router.get(
    "",
    response_model=list[BatchJobResponse],
    summary="List batch processing jobs owned by the current user",
)
async def list_batch_jobs(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> list[BatchJobResponse]:
    """Return recent batch jobs for the authenticated user ordered newest first.

    Args:
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        List of batch job summaries.
    """
    result = await db.execute(
        select(BatchJob)
        .where(BatchJob.user_id == current_user.id)
        .order_by(BatchJob.created_at.desc())
        .limit(50)
    )
    return [_serialize_batch_job(job) for job in result.scalars().all()]


@router.get(
    "/{batch_id}",
    response_model=BatchJobDetailResponse,
    summary="Get full batch job status and per-item progress details",
)
async def get_batch_job(
    batch_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> BatchJobDetailResponse:
    """Fetch a batch job and all of its ordered item statuses.

    Args:
        batch_id: Target BatchJob UUID.
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        Full batch job detail payload.
    """
    job = await _require_owned_batch(db, batch_id, current_user.id, with_items=True)
    return _serialize_batch_detail(job)


@router.post(
    "/{batch_id}/cancel",
    response_model=BatchJobDetailResponse,
    summary="Cancel a queued or running batch processing job",
)
async def cancel_batch_job(
    batch_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> BatchJobDetailResponse:
    """Mark remaining queued items and the batch job itself as cancelled.

    Args:
        batch_id: Target BatchJob UUID.
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        Updated batch job detail payload.
    """
    job = await _require_owned_batch(db, batch_id, current_user.id, with_items=True)
    if job.status not in TERMINAL_BATCH_STATUSES:
        now = datetime.now(UTC)
        job.status = "cancelled"
        job.finished_at = now
        job.updated_at = now
        for item in job.items:
            if item.status == "queued":
                item.status = "cancelled"
                item.finished_at = now
        await db.commit()
        await db.refresh(job)
        try:
            await publish_batch_event(
                get_redis_client(),
                job.id,
                {
                    "event_type": "batch_cancelled",
                    "batch_id": str(job.id),
                    "status": "cancelled",
                    "total_items": job.total_items,
                    "completed_items": job.completed_items,
                    "failed_items": job.failed_items,
                },
            )
        except Exception:
            logger.warning("Failed to publish cancel event for batch %s", job.id)

    return _serialize_batch_detail(job)


@router.get(
    "/{batch_id}/assets/{asset_id}",
    response_class=Response,
    summary="Serve a source or output image asset belonging to a batch job",
)
async def get_batch_asset(
    batch_id: uuid.UUID,
    asset_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    """Serve an image asset referenced by an owned batch job.

    Args:
        batch_id: Target BatchJob UUID.
        asset_id: Source or output Asset UUID.
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        Raw image response bytes.

    Raises:
        AppError: If the batch or asset is missing or inaccessible.
    """
    job = await _require_owned_batch(db, batch_id, current_user.id, with_items=True)
    allowed_ids = {item.source_asset_id for item in job.items} | {
        item.output_asset_id for item in job.items if item.output_asset_id is not None
    }
    if asset_id not in allowed_ids:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_NOT_FOUND,
            detail="Asset not found",
        )
    asset = await db.get(Asset, asset_id)
    if asset is None or asset.user_id != current_user.id:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_NOT_FOUND,
            detail="Asset not found",
        )
    try:
        contents = await storage_service.read_file_bytes(asset.storage_key)
    except FileNotFoundError as exc:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_FILE_MISSING,
            detail="Asset file not found",
        ) from exc
    return Response(content=contents, media_type=asset.mime_type)


@router.get(
    "/{batch_id}/export-zip",
    response_class=Response,
    summary="Download a ZIP archive of all succeeded batch outputs plus manifest.json",
)
async def export_batch_job_zip(
    batch_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
) -> Response:
    """Bundle succeeded batch item outputs and a manifest.json into a ZIP archive.

    Loads batch metadata and output `Asset` rows in one short DB transaction
    (`IN (...)`), releases the DB session, then reads storage objects
    concurrently with `Semaphore(8)` and packages them with `ZIP_STORED`.

    Args:
        batch_id: Target BatchJob UUID.
        request: Incoming FastAPI request.
        current_user: Authenticated user identity.

    Returns:
        Binary `application/zip` response.

    Raises:
        AppError: If the batch does not exist or has zero succeeded outputs.
    """
    async with open_short_db_session(request) as db:
        job = await _require_owned_batch(db, batch_id, current_user.id, with_items=True)
        succeeded_items = [
            item
            for item in job.items
            if item.status == "succeeded" and item.output_asset_id is not None
        ]
        if not succeeded_items:
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code=ErrorCode.BATCH_NO_OUTPUTS,
                detail="Batch job has no succeeded outputs available to export",
            )

        output_ids = list(
            dict.fromkeys(
                item.output_asset_id
                for item in succeeded_items
                if item.output_asset_id is not None
            )
        )
        keys_by_asset_id: dict[uuid.UUID, str] = {}
        if output_ids:
            with contextlib.suppress(Exception):
                asset_res = await db.execute(
                    select(Asset).where(
                        Asset.id.in_(output_ids),
                        Asset.user_id == current_user.id,
                    )
                )
                for row in asset_res.scalars().all():
                    if isinstance(row, Asset) and row.user_id == current_user.id:
                        keys_by_asset_id[row.id] = row.storage_key
            if not keys_by_asset_id:
                for aid in output_ids:
                    row = await db.get(Asset, aid)
                    if isinstance(row, Asset) and row.user_id == current_user.id:
                        keys_by_asset_id[aid] = row.storage_key

        job_id = job.id
        job_title = job.title
        job_status = job.status
        job_total_items = job.total_items
        job_failed_items = job.failed_items
        item_snapshots = [
            {
                "item_index": item.item_index,
                "source_filename": item.source_filename,
                "status": item.status,
                "output_asset_id": item.output_asset_id,
                "error_code": item.error_code,
                "error_message": item.error_message,
            }
            for item in job.items
        ]

    semaphore = asyncio.Semaphore(8)

    async def _read_output(
        asset_id: uuid.UUID, storage_key: str
    ) -> tuple[uuid.UUID, bytes | None]:
        async with semaphore:
            try:
                return asset_id, await storage_service.read_file_bytes(storage_key)
            except FileNotFoundError:
                return asset_id, None

    fetched_pairs = await asyncio.gather(
        *(_read_output(aid, key) for aid, key in keys_by_asset_id.items())
    )
    fetched_bytes: dict[uuid.UUID, bytes | None] = dict(fetched_pairs)

    archive_entries: list[tuple[str, bytes]] = []
    manifest_items: list[dict[str, Any]] = []
    exported_count = 0

    for snap in item_snapshots:
        item_index = int(snap["item_index"])
        safe_source = _sanitize_batch_filename(
            str(snap["source_filename"]), f"image_{item_index + 1:02d}.png"
        )
        entry: dict[str, Any] = {
            "index": item_index,
            "source_filename": safe_source,
            "status": snap["status"],
            "output_filename": None,
            "error_code": snap["error_code"],
            "error_message": snap["error_message"],
        }
        output_asset_id = snap["output_asset_id"]
        if (
            snap["status"] == "succeeded"
            and output_asset_id is not None
            and output_asset_id in fetched_bytes
        ):
            data = fetched_bytes[output_asset_id]
            if data is not None:
                raw_stem = (
                    PurePosixPath(safe_source).stem or f"image_{item_index + 1:02d}"
                )
                stem = raw_stem[:240]
                out_name = f"{item_index + 1:02d}_{stem}.png"
                archive_entries.append((out_name, data))
                entry["output_filename"] = out_name
                exported_count += 1
            else:
                entry["status"] = "failed"
                entry["error_message"] = "Output asset file missing from storage"
        manifest_items.append(entry)

    manifest = {
        "batch_id": str(job_id),
        "title": job_title,
        "status": job_status,
        "total_items": job_total_items,
        "exported_count": exported_count,
        "failed_count": job_failed_items,
        "items": manifest_items,
    }
    zip_bytes = await asyncio.to_thread(
        _build_batch_zip_bytes, archive_entries, manifest
    )

    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="batch_{job_id}.zip"',
            "X-Batch-Exported-Count": str(exported_count),
            "X-Batch-Failed-Count": str(job_failed_items),
        },
    )


def _serialize_batch_snapshot(job: BatchJob) -> dict[str, Any]:
    """Serialize a loaded BatchJob (with items) into an SSE snapshot payload.

    Args:
        job: Loaded BatchJob ORM entity with `items` populated.

    Returns:
        Snapshot event payload dictionary.
    """
    return {
        "event_type": "snapshot",
        "batch_id": str(job.id),
        "status": job.status,
        "total_items": job.total_items,
        "completed_items": job.completed_items,
        "failed_items": job.failed_items,
        "items": [
            BatchJobItemResponse.model_validate(item).model_dump(mode="json")
            for item in job.items
        ],
    }


async def _load_batch_snapshot(batch_id: uuid.UUID) -> dict[str, Any] | None:
    """Load the current BatchJob snapshot with a short-lived DB session.

    Args:
        batch_id: Target BatchJob UUID.

    Returns:
        Snapshot event payload or None if the batch was deleted.
    """
    async with async_session_factory() as db:
        result = await db.execute(
            select(BatchJob)
            .where(BatchJob.id == batch_id)
            .options(selectinload(BatchJob.items))
        )
        job = result.scalar_one_or_none()
        if job is None:
            return None
        return _serialize_batch_snapshot(job)


async def _batch_event_generator(
    batch_id: uuid.UUID,
    *,
    initial_snapshot: dict[str, Any] | None = None,
    last_event_id: str | None = None,
    shutdown_event: asyncio.Event | None = None,
    multiplexer: SSEPubSubMultiplexer | None = None,
    heartbeat_seconds: float = 15.0,
) -> AsyncGenerator[str]:
    """Stream live batch job progress via `SSEPubSubMultiplexer` with replay.

    Args:
        batch_id: Target BatchJob UUID.
        initial_snapshot: Preloaded batch snapshot from the handshake tx.
        last_event_id: Optional `Last-Event-ID` / `last_event_id` resume cursor.
        shutdown_event: Optional process lifespan shutdown signal.
        multiplexer: Optional `SSEPubSubMultiplexer` override for tests.
        heartbeat_seconds: Keepalive ping interval in seconds.

    Yields:
        SSE-formatted event chunks.
    """
    channel = f"batch:{batch_id}:events"
    ephemeral_mux = False
    if multiplexer is not None:
        mux = multiplexer
    elif get_redis_client is not queue_svc.get_redis_client:
        mux = SSEPubSubMultiplexer(
            shard_count=1,
            redis_factory=get_redis_client,
            shutdown_event=shutdown_event,
        )
        await mux.start()
        ephemeral_mux = True
    else:
        mux = get_sse_multiplexer()

    queue = await mux.subscribe(channel)
    last_sent_id: str | None = last_event_id
    increment_sse_connections()

    try:
        replayed_frames: list[SSEFrame] | None = None
        if last_event_id:
            replayed_frames = await replay_sse_stream(
                channel,
                last_event_id,
                redis_client=get_redis_client(),
            )

        if replayed_frames is not None:
            for frame in replayed_frames:
                if is_event_id_newer(frame.event_id, last_sent_id):
                    if frame.event_id:
                        last_sent_id = frame.event_id
                    yield frame.format_sse()
                    if frame.event_type in {"batch_completed", "batch_cancelled"}:
                        return
        else:
            snapshot = (
                initial_snapshot
                if initial_snapshot is not None
                else await _load_batch_snapshot(batch_id)
            )
            if snapshot is not None:
                yield f"event: snapshot\ndata: {json.dumps(snapshot)}\n\n"
                if snapshot["status"] in TERMINAL_BATCH_STATUSES:
                    return

        while True:
            try:
                status_kind, frame = await wait_for_sse_frame(
                    queue,
                    shutdown_event=shutdown_event,
                    timeout=heartbeat_seconds,
                )
            except asyncio.CancelledError:
                break

            if status_kind == "shutdown":
                break
            if status_kind == "evicted":
                yield _SLOW_CONSUMER_RECONNECT_FRAME
                break
            if status_kind == "timeout":
                yield ": ping\n\n"
                continue
            if frame is not None and is_event_id_newer(frame.event_id, last_sent_id):
                if frame.event_id:
                    last_sent_id = frame.event_id
                yield frame.format_sse()
                if frame.event_type in {"batch_completed", "batch_cancelled"}:
                    break
    finally:
        decrement_sse_connections()
        with contextlib.suppress(Exception):
            await mux.unsubscribe(channel, queue)
        if ephemeral_mux:
            with contextlib.suppress(Exception):
                await mux.stop()


@router.get(
    "/{batch_id}/events",
    summary="Subscribe to live batch processing progress via SSE",
    response_class=StreamingResponse,
)
async def stream_batch_events(
    request: Request,
    batch_id: uuid.UUID,
    last_event_id: str | None = Query(default=None),
) -> StreamingResponse:
    """Stream real-time per-item and batch completion events over SSE.

    Consolidates authentication, batch ownership verification, and initial
    snapshot loading into a single short database transaction.

    Args:
        request: Incoming HTTP request.
        batch_id: Target BatchJob UUID.
        last_event_id: Optional query-param resume cursor (`Last-Event-ID`
            header takes precedence when both are present).

    Returns:
        StreamingResponse carrying `text/event-stream`.
    """
    effective_last_id = resolve_last_event_id(request, last_event_id)
    async with async_session_factory() as db:
        current_user = await load_user_from_request(request, db)
        job = await _require_owned_batch(db, batch_id, current_user.id, with_items=True)
        initial_snapshot = _serialize_batch_snapshot(job)

    shutdown_event = getattr(request.app.state, "shutdown_event", None)
    return StreamingResponse(
        _batch_event_generator(
            batch_id,
            initial_snapshot=initial_snapshot,
            last_event_id=effective_last_id,
            shutdown_event=shutdown_event,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
