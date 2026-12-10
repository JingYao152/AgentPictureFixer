"""Server-Sent Events (SSE) streaming router for live task progress."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime, timedelta
import json
import logging
from typing import TYPE_CHECKING, Any
import uuid

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import and_, or_, select

from app.api.auth import load_user_from_request
from app.api.deps import require_owned_session
from app.core.config import settings
from app.core.database import async_session_factory
from app.core.metrics import decrement_sse_connections, increment_sse_connections
from app.models.tool_run import ToolRun
from app.schemas.errors import ERROR_RESPONSES
from app.services import queue_svc
from app.services.queue_svc import (
    SSEFrame,
    SSEPubSubMultiplexer,
    get_redis_client,
    get_sse_multiplexer,
    is_event_id_newer,
    replay_sse_stream,
)

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models.user import User

router = APIRouter(prefix="/sessions", tags=["Events"], responses=ERROR_RESPONSES)
logger = logging.getLogger(__name__)

_ACTIVE_STATUSES = ("queued", "running")
_TERMINAL_EVENT_TYPES = {
    "succeeded": "step_completed",
    "failed": "error",
    "cancelled": "cancelled",
}
_SLOW_CONSUMER_RECONNECT_FRAME = (
    'event: reconnect\ndata: {"reason":"slow_consumer"}\n\n'
)


def resolve_last_event_id(
    request: Request,
    query_last_event_id: str | None = None,
) -> str | None:
    """Resolve effective SSE resume ID with strict Header > Query precedence.

    Args:
        request: Incoming HTTP request.
        query_last_event_id: Optional `last_event_id` query parameter fallback.

    Returns:
        Trimmed event ID string or None if neither source was provided.
    """
    header_id = (request.headers.get("last-event-id") or "").strip()
    if header_id:
        return header_id
    query_id = (query_last_event_id or "").strip()
    return query_id or None


async def get_stream_user(request: Request) -> User:
    """Authenticate a stream with a session that closes before streaming starts.

    Args:
        request: Incoming HTTP request carrying the auth cookie.

    Returns:
        The authenticated user.
    """
    async with async_session_factory() as db:
        return await load_user_from_request(request, db)


def _snapshot_event(session_id: uuid.UUID, run: ToolRun) -> dict[str, Any]:
    """Serialize one persisted run into an SSE snapshot payload.

    Args:
        session_id: Session that owns the run.
        run: Persisted run to replay.

    Returns:
        Event payload matching live event shapes.
    """
    return {
        "event_type": _TERMINAL_EVENT_TYPES.get(run.status, "progress"),
        "session_id": str(session_id),
        "tool_run_id": str(run.id),
        "tool_name": run.tool_name,
        "progress": run.progress,
        "status": run.status,
        "data": run.result_data or {},
        "error": run.error_message,
        "error_code": run.error_code,
        "params": run.error_params or {},
    }


async def _load_snapshot_in_tx(
    db: AsyncSession,
    session_id: uuid.UUID,
) -> list[dict[str, Any]]:
    """Read the bounded replay snapshot inside an existing database transaction.

    Args:
        db: Active database session.
        session_id: Session whose runs should be replayed.

    Returns:
        Event payloads for active runs and recently finished runs.
    """
    cutoff = datetime.now(UTC) - timedelta(seconds=settings.sse_replay_window_seconds)
    stmt = (
        select(ToolRun)
        .where(
            ToolRun.session_id == session_id,
            or_(
                ToolRun.status.in_(_ACTIVE_STATUSES),
                and_(
                    ToolRun.status.in_(tuple(_TERMINAL_EVENT_TYPES)),
                    ToolRun.finished_at >= cutoff,
                ),
            ),
        )
        .order_by(ToolRun.created_at.asc())
    )
    result = await db.execute(stmt)
    return [_snapshot_event(session_id, run) for run in result.scalars().all()]


async def _load_snapshot(session_id: uuid.UUID) -> list[dict[str, Any]]:
    """Read the bounded replay snapshot with a short-lived database session.

    Args:
        session_id: Session whose runs should be replayed.

    Returns:
        Event payloads for active runs and recently finished runs.
    """
    async with async_session_factory() as db:
        return await _load_snapshot_in_tx(db, session_id)


async def wait_for_sse_frame(
    queue: asyncio.Queue[SSEFrame | None],
    *,
    shutdown_event: asyncio.Event | None,
    timeout: float,
) -> tuple[str, SSEFrame | None]:
    """Wait for the next multiplexed frame, shutdown signal, or heartbeat timeout.

    Always cancels any unfinished waiter tasks to prevent task leaks on
    `asyncio.CancelledError`.

    Args:
        queue: Subscriber bounded queue from `SSEPubSubMultiplexer`.
        shutdown_event: Optional process shutdown event.
        timeout: Heartbeat timeout in seconds.

    Returns:
        Tuple of `("shutdown", None)`, `("evicted", None)`, `("frame", frame)`,
        or `("timeout", None)`.

    Raises:
        asyncio.CancelledError: Propagated after cancelling pending waiter tasks.
    """
    if shutdown_event is not None and shutdown_event.is_set():
        return ("shutdown", None)

    get_task: asyncio.Task[SSEFrame | None] = asyncio.create_task(queue.get())
    stop_task: asyncio.Task[bool] | None = (
        asyncio.create_task(shutdown_event.wait())
        if shutdown_event is not None
        else None
    )
    wait_set: set[asyncio.Task[Any]] = {get_task}
    if stop_task is not None:
        wait_set.add(stop_task)

    try:
        done, pending = await asyncio.wait(
            wait_set,
            timeout=timeout,
            return_when=asyncio.FIRST_COMPLETED,
        )
    except asyncio.CancelledError:
        for task in wait_set:
            if not task.done():
                task.cancel()
        for task in wait_set:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        raise

    for task in pending:
        task.cancel()
    for task in pending:
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task

    if stop_task is not None and stop_task in done:
        return ("shutdown", None)
    if get_task in done:
        frame = get_task.result()
        if frame is None:
            if shutdown_event is not None and shutdown_event.is_set():
                return ("shutdown", None)
            return ("evicted", None)
        return ("frame", frame)
    return ("timeout", None)


async def session_event_generator(
    session_id: uuid.UUID,
    *,
    initial_snapshot: list[dict[str, Any]] | None = None,
    last_event_id: str | None = None,
    shutdown_event: asyncio.Event | None = None,
    multiplexer: SSEPubSubMultiplexer | None = None,
    heartbeat_seconds: float = 15.0,
) -> AsyncGenerator[str]:
    """Stream session events via `SSEPubSubMultiplexer` with stream replay.

    Subscribes to the shared multiplexer first to avoid race gaps, replays
    missed Redis Stream events (or DB snapshot fallback), deduplicates across
    the replay/live boundary, and drains immediately on `shutdown_event`.

    Args:
        session_id: Target editing session UUID.
        initial_snapshot: Preloaded DB snapshot from the single handshake tx.
        last_event_id: Optional `Last-Event-ID` / `last_event_id` cursor.
        shutdown_event: Optional process lifespan shutdown signal.
        multiplexer: Optional `SSEPubSubMultiplexer` override for tests.
        heartbeat_seconds: Keepalive ping interval in seconds.

    Yields:
        Formatted SSE text chunk strings.
    """
    channel = f"session:{session_id}:events"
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
        else:
            snapshots = (
                initial_snapshot
                if initial_snapshot is not None
                else await _load_snapshot(session_id)
            )
            for snapshot in snapshots:
                yield (
                    f"event: {snapshot['event_type']}\ndata: {json.dumps(snapshot)}\n\n"
                )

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
    finally:
        decrement_sse_connections()
        with contextlib.suppress(Exception):
            await mux.unsubscribe(channel, queue)
        if ephemeral_mux:
            with contextlib.suppress(Exception):
                await mux.stop()


@router.get(
    "/{session_id}/events",
    summary="Subscribe to session real-time task progress SSE stream",
    response_class=StreamingResponse,
)
async def stream_session_events(
    request: Request,
    session_id: uuid.UUID,
    last_event_id: str | None = Query(default=None),
) -> StreamingResponse:
    """Stream live task execution progress and snapshot replay via SSE.

    Consolidates authentication, session ownership verification, and initial
    snapshot loading into a single short database transaction that closes
    before streaming starts.

    Args:
        request: Incoming HTTP request.
        session_id: Target session UUID.
        last_event_id: Optional query-param resume cursor (`Last-Event-ID`
            header takes precedence when both are present).

    Returns:
        StreamingResponse carrying text/event-stream chunks.
    """
    effective_last_id = resolve_last_event_id(request, last_event_id)
    async with async_session_factory() as db:
        current_user = await load_user_from_request(request, db)
        await require_owned_session(
            db, session_id, current_user.id, detail="Session not found"
        )
        initial_snapshot = await _load_snapshot_in_tx(db, session_id)

    shutdown_event = getattr(request.app.state, "shutdown_event", None)
    return StreamingResponse(
        session_event_generator(
            session_id,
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
