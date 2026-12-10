"""Redis and ARQ queue connection management, 4-queue routing, and SSE publishing."""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass
import json
import logging
from typing import TYPE_CHECKING, Any
import zlib

import arq
from arq.connections import ArqRedis, RedisSettings
from arq.jobs import Job
import redis.asyncio as aioredis

from app.core.config import settings
from app.core.metrics import set_redis_pubsub_connections

if TYPE_CHECKING:
    from collections.abc import Callable
    import uuid

logger = logging.getLogger(__name__)

QUEUE_IO_CLOUD = "q:io_cloud"
QUEUE_LOCAL_CV = "q:local_cv"
QUEUE_BATCH_ITEM = "q:batch_item"
QUEUE_CONTROL = "q:control"
ALL_ARQ_QUEUES: tuple[str, ...] = (
    QUEUE_IO_CLOUD,
    QUEUE_LOCAL_CV,
    QUEUE_BATCH_ITEM,
    QUEUE_CONTROL,
)
LOCAL_CV_TOOLS: frozenset[str] = frozenset(
    {
        "remove_background",
        "decompose_layers",
        "extract_object_to_layer",
    }
)
SSE_STREAM_KEY_PREFIX = "sse:stream:"
SSE_STREAM_MAXLEN = 500
SSE_SUBSCRIBER_QUEUE_MAXSIZE = 64
_SHARD_RECONNECT_BASE_SECONDS = 0.5
_SHARD_RECONNECT_CAP_SECONDS = 5.0

_arq_pool: ArqRedis | None = None
_arq_pool_lock = asyncio.Lock()
_redis_client: aioredis.Redis | None = None
_cache_redis_client: aioredis.Redis | None = None
_cache_binary_redis_client: aioredis.Redis | None = None
_sse_multiplexer: SSEPubSubMultiplexer | None = None


def resolve_tool_queue_name(tool_name: str) -> str:
    """Resolve the dedicated ARQ queue name for a tool invocation.

    Args:
        tool_name: Registered tool identifier string.

    Returns:
        Target ARQ queue name (`q:local_cv` or `q:io_cloud`).
    """
    if tool_name in LOCAL_CV_TOOLS:
        return QUEUE_LOCAL_CV
    return QUEUE_IO_CLOUD


def _redis_pool_kwargs(*, decode_responses: bool) -> dict[str, Any]:
    """Build bounded Redis connection-pool keyword arguments.

    Args:
        decode_responses: Whether Redis should decode responses as UTF-8 strings.

    Returns:
        Keyword arguments for `aioredis.from_url`.
    """
    return {
        "decode_responses": decode_responses,
        "max_connections": settings.redis_max_connections,
        "socket_timeout": settings.redis_socket_timeout,
        "socket_connect_timeout": settings.redis_socket_connect_timeout,
        "health_check_interval": settings.redis_health_check_interval,
    }


def get_redis_client() -> aioredis.Redis:
    """Get or create singleton asynchronous Queue Redis client.

    Returns:
        Configured aioredis.Redis connection instance for queues and SSE.
    """
    global _redis_client
    if _redis_client is None:
        _redis_client = aioredis.from_url(
            settings.redis_url,
            **_redis_pool_kwargs(decode_responses=True),
        )
    return _redis_client


def get_cache_redis_client(*, decode_responses: bool = True) -> aioredis.Redis:
    """Get or create singleton asynchronous Cache Redis client.

    Uses `settings.cache_redis_url` when configured, falling back to
    `settings.redis_url` in single-Redis local development.

    Args:
        decode_responses: When False, returns a binary-safe Redis client for
            compressed blobs such as SAM float16 embeddings.

    Returns:
        Configured aioredis.Redis connection instance for cache workloads.
    """
    global _cache_redis_client, _cache_binary_redis_client
    cache_url = settings.resolved_cache_redis_url()
    if decode_responses:
        if _cache_redis_client is None:
            _cache_redis_client = aioredis.from_url(
                cache_url,
                **_redis_pool_kwargs(decode_responses=True),
            )
        return _cache_redis_client
    if _cache_binary_redis_client is None:
        _cache_binary_redis_client = aioredis.from_url(
            cache_url,
            **_redis_pool_kwargs(decode_responses=False),
        )
    return _cache_binary_redis_client


async def get_arq_pool() -> ArqRedis:
    """Get or create singleton ARQ Redis connection pool with lock protection.

    Returns:
        Active ArqRedis client pool.
    """
    global _arq_pool
    if _arq_pool is not None:
        return _arq_pool
    async with _arq_pool_lock:
        if _arq_pool is None:
            redis_settings = RedisSettings.from_dsn(settings.redis_url)
            _arq_pool = await arq.create_pool(redis_settings)
    return _arq_pool


async def close_queue_connections() -> None:
    """Close active Queue Redis, Cache Redis, and ARQ connection pools."""
    global _arq_pool, _redis_client, _cache_redis_client, _cache_binary_redis_client
    for client in (
        _arq_pool,
        _redis_client,
        _cache_redis_client,
        _cache_binary_redis_client,
    ):
        if client is not None:
            with contextlib.suppress(RuntimeError):
                await client.close()
    _arq_pool = None
    _redis_client = None
    _cache_redis_client = None
    _cache_binary_redis_client = None


def sse_stream_key(channel: str) -> str:
    """Build the Redis Stream replay key for a given SSE Pub/Sub channel.

    Args:
        channel: Logical SSE Pub/Sub channel name.

    Returns:
        Namespaced Redis Stream key (`sse:stream:{channel}`).
    """
    return f"{SSE_STREAM_KEY_PREFIX}{channel}"


async def publish_sse_event(
    channel: str,
    payload: dict[str, Any],
    *,
    redis_client: aioredis.Redis | None = None,
    replay_window_seconds: int | None = None,
) -> str:
    """Persist an SSE event in a bounded Redis Stream and publish via Pub/Sub.

    Writes the event to `sse:stream:{channel}` (`XADD ... MAXLEN ~ 500` + TTL)
    to obtain a monotonic `<ms>-<seq>` event ID, injects `"id"` into the
    published JSON envelope, and broadcasts it via `PUBLISH channel`.

    Args:
        channel: Target SSE Pub/Sub channel (e.g., `session:{id}:events`).
        payload: JSON-serializable event payload dictionary.
        redis_client: Optional Queue Redis client override (defaults to singleton).
        replay_window_seconds: Optional stream TTL override in seconds.

    Returns:
        Monotonic Redis Stream event ID string (`<ms>-<seq>`).
    """
    client = redis_client or get_redis_client()
    stream_key = sse_stream_key(channel)
    ttl = (
        settings.sse_replay_window_seconds
        if replay_window_seconds is None
        else replay_window_seconds
    )

    envelope = dict(payload)
    raw_without_id = json.dumps(envelope, separators=(",", ":"), default=str)
    raw_event_id = await client.xadd(
        stream_key,
        {"data": raw_without_id},
        maxlen=SSE_STREAM_MAXLEN,
        approximate=True,
    )
    event_id = (
        raw_event_id.decode("utf-8")
        if isinstance(raw_event_id, bytes)
        else str(raw_event_id)
    )
    if ttl > 0:
        await client.expire(stream_key, ttl)

    envelope["id"] = event_id
    serialized = json.dumps(envelope, separators=(",", ":"), default=str)
    await client.publish(channel, serialized)
    return event_id


@dataclass(frozen=True, slots=True)
class SSEFrame:
    """One parsed Server-Sent Events frame ready for wire formatting."""

    event_id: str | None
    event_type: str
    data: str

    def format_sse(self) -> str:
        """Render the frame in standard SSE wire format.

        Returns:
            Formatted SSE block ending with a double newline.
        """
        if self.event_id:
            return (
                f"id: {self.event_id}\nevent: {self.event_type}\ndata: {self.data}\n\n"
            )
        return f"event: {self.event_type}\ndata: {self.data}\n\n"


def parse_sse_event_id(event_id: str | None) -> tuple[int, int] | None:
    """Parse a Redis Stream monotonic ID (`<ms>-<seq>`) into a comparable tuple.

    Args:
        event_id: Candidate event ID string.

    Returns:
        `(ms, seq)` tuple when valid, or None for malformed/absent IDs.
    """
    if not event_id or "-" not in event_id:
        return None
    ms_part, sep, seq_part = event_id.partition("-")
    if not sep or not ms_part.isdigit() or not seq_part.isdigit():
        return None
    return (int(ms_part), int(seq_part))


def is_event_id_newer(candidate: str | None, last_sent: str | None) -> bool:
    """Check whether `candidate` is strictly newer than `last_sent`.

    Args:
        candidate: Incoming frame event ID.
        last_sent: Last event ID already delivered to the subscriber.

    Returns:
        True if the frame should be emitted; False if it is a duplicate or older.
    """
    if last_sent is None or candidate is None:
        return True
    cand_parsed = parse_sse_event_id(candidate)
    last_parsed = parse_sse_event_id(last_sent)
    if cand_parsed is not None and last_parsed is not None:
        return cand_parsed > last_parsed
    return candidate != last_sent


def parse_raw_sse_payload(
    raw_data: str | bytes,
    *,
    fallback_event_id: str | None = None,
) -> SSEFrame:
    """Parse raw JSON message text into an `SSEFrame`.

    Args:
        raw_data: Serialized JSON string or UTF-8 bytes from Pub/Sub or Stream.
        fallback_event_id: Optional stream entry ID when payload lacks `"id"`.

    Returns:
        Normalized `SSEFrame` instance.
    """
    text = (
        raw_data.decode("utf-8", errors="replace")
        if isinstance(raw_data, bytes)
        else str(raw_data)
    )
    event_type = "progress"
    event_id = fallback_event_id
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            raw_type = parsed.get("event_type")
            if isinstance(raw_type, str) and raw_type:
                event_type = raw_type
            raw_id = parsed.get("id")
            if isinstance(raw_id, str) and raw_id:
                event_id = raw_id
            elif fallback_event_id:
                parsed["id"] = fallback_event_id
                text = json.dumps(parsed, separators=(",", ":"), default=str)
    except Exception:
        pass
    return SSEFrame(event_id=event_id, event_type=event_type, data=text)


async def replay_sse_stream(
    channel: str,
    last_event_id: str,
    *,
    redis_client: aioredis.Redis | None = None,
    count: int = SSE_STREAM_MAXLEN,
) -> list[SSEFrame] | None:
    """Replay SSE frames strictly after `last_event_id` from Redis Streams.

    Args:
        channel: Logical SSE channel name.
        last_event_id: Last event ID received by the reconnecting client.
        redis_client: Optional Queue Redis client override.
        count: Maximum number of missed frames to fetch.

    Returns:
        List of missed `SSEFrame` objects (empty if caught up), or `None` when
        the stream does not exist/expired or `last_event_id` is malformed so the
        caller should fall back to a database snapshot.
    """
    if parse_sse_event_id(last_event_id) is None:
        return None
    client = redis_client or get_redis_client()
    stream_key = sse_stream_key(channel)
    try:
        exists = await client.exists(stream_key)
        if not exists:
            return None
        entries = await client.xrange(
            stream_key,
            min=f"({last_event_id}",
            max="+",
            count=count,
        )
    except Exception:
        logger.warning(
            "Failed to replay SSE stream %s from %s",
            stream_key,
            last_event_id,
            exc_info=True,
        )
        return None

    frames: list[SSEFrame] = []
    for entry_id, fields in entries:
        entry_id_str = (
            entry_id.decode("utf-8") if isinstance(entry_id, bytes) else str(entry_id)
        )
        raw_payload: str | bytes = ""
        if isinstance(fields, dict):
            raw_payload = fields.get("data") or fields.get(b"data") or ""
        frames.append(
            parse_raw_sse_payload(raw_payload, fallback_event_id=entry_id_str)
        )
    return frames


class _PubSubShard:
    """Single Redis Pub/Sub connection shard fanning out to local SSE queues."""

    def __init__(
        self,
        shard_id: int,
        *,
        redis_factory: Callable[[], aioredis.Redis],
        shutdown_event: asyncio.Event | None = None,
        reconnect_base_seconds: float = _SHARD_RECONNECT_BASE_SECONDS,
        reconnect_cap_seconds: float = _SHARD_RECONNECT_CAP_SECONDS,
    ) -> None:
        self.shard_id = shard_id
        self._redis_factory = redis_factory
        self._shutdown_event = shutdown_event
        self._reconnect_base = reconnect_base_seconds
        self._reconnect_cap = reconnect_cap_seconds
        self.subscribers: dict[str, set[asyncio.Queue[SSEFrame | None]]] = {}
        self.lock = asyncio.Lock()
        self.pubsub: Any = None
        self.reader_task: asyncio.Task[None] | None = None
        self.pubsub_connections_created: int = 0
        self._stopped = False

    def _is_stopping(self) -> bool:
        return self._stopped or (
            self._shutdown_event is not None and self._shutdown_event.is_set()
        )

    async def _ensure_pubsub_locked(
        self,
    ) -> Any:  # ruff: ignore[any-type] - redis PubSub or test stand-in
        if self.pubsub is None:
            redis_client = self._redis_factory()
            self.pubsub = redis_client.pubsub()
            self.pubsub_connections_created += 1
        return self.pubsub

    def _ensure_reader_locked(self) -> None:
        if self.reader_task is None or self.reader_task.done():
            self.reader_task = asyncio.create_task(
                self._reader_loop(),
                name=f"sse-pubsub-shard-{self.shard_id}",
            )

    async def subscribe(
        self,
        channel: str,
        queue: asyncio.Queue[SSEFrame | None],
    ) -> None:
        """Register a local subscriber queue and subscribe on first listener."""
        async with self.lock:
            listeners = self.subscribers.get(channel)
            is_first = listeners is None or len(listeners) == 0
            if listeners is None:
                listeners = set()
                self.subscribers[channel] = listeners
            listeners.add(queue)
            if is_first:
                pubsub = await self._ensure_pubsub_locked()
                await pubsub.subscribe(channel)
            self._ensure_reader_locked()

    async def unsubscribe(
        self,
        channel: str,
        queue: asyncio.Queue[SSEFrame | None],
    ) -> None:
        """Remove a subscriber queue and unsubscribe when no listeners remain."""
        async with self.lock:
            listeners = self.subscribers.get(channel)
            if listeners is None:
                return
            listeners.discard(queue)
            if not listeners:
                self.subscribers.pop(channel, None)
                if self.pubsub is not None:
                    with contextlib.suppress(Exception):
                        await self.pubsub.unsubscribe(channel)

    async def _evict_slow_consumer(
        self,
        channel: str,
        queue: asyncio.Queue[SSEFrame | None],
    ) -> None:
        """Remove a stalled queue and enqueue the eviction sentinel (`None`)."""
        async with self.lock:
            listeners = self.subscribers.get(channel)
            if listeners is not None:
                listeners.discard(queue)
                if not listeners:
                    self.subscribers.pop(channel, None)
                    if self.pubsub is not None:
                        with contextlib.suppress(Exception):
                            await self.pubsub.unsubscribe(channel)
        while not queue.empty():
            with contextlib.suppress(asyncio.QueueEmpty):
                queue.get_nowait()
        with contextlib.suppress(asyncio.QueueFull):
            queue.put_nowait(None)

    async def dispatch_message(self, channel: str, raw_data: str | bytes) -> None:
        """Fan out one incoming Pub/Sub message to all channel subscribers."""
        frame = parse_raw_sse_payload(raw_data)
        async with self.lock:
            targets = list(self.subscribers.get(channel, ()))
        if not targets:
            return
        slow_queues: list[asyncio.Queue[SSEFrame | None]] = []
        for queue in targets:
            try:
                queue.put_nowait(frame)
            except asyncio.QueueFull:
                slow_queues.append(queue)
        for slow_queue in slow_queues:
            logger.warning(
                "Evicting slow SSE consumer on channel %s (shard %d)",
                channel,
                self.shard_id,
            )
            await self._evict_slow_consumer(channel, slow_queue)

    async def _reconnect(self, delay: float) -> None:
        """Close broken pubsub connection, back off, and re-subscribe channels."""
        async with self.lock:
            old_pubsub = self.pubsub
            self.pubsub = None
        if old_pubsub is not None:
            with contextlib.suppress(Exception):
                await old_pubsub.close()

        await asyncio.sleep(delay)
        if self._is_stopping():
            return

        async with self.lock:
            channels = list(self.subscribers.keys())
            if not channels:
                return
            pubsub = await self._ensure_pubsub_locked()
            for channel in channels:
                await pubsub.subscribe(channel)

    async def _reader_loop(self) -> None:
        """Read Pub/Sub frames for this shard with exponential-backoff reconnect.

        Raises:
            asyncio.CancelledError: Propagated when the shard task is cancelled.
        """
        backoff = self._reconnect_base
        try:
            while not self._is_stopping():
                async with self.lock:
                    pubsub = self.pubsub
                    has_channels = bool(self.subscribers)
                if pubsub is None or not has_channels:
                    await asyncio.sleep(0.05)
                    continue
                try:
                    message = await pubsub.get_message(
                        ignore_subscribe_messages=True,
                        timeout=0.5,
                    )
                    backoff = self._reconnect_base
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    if self._is_stopping():
                        break
                    logger.warning(
                        "SSE Pub/Sub shard %d error (%s); reconnecting in %.2fs",
                        self.shard_id,
                        exc,
                        backoff,
                    )
                    try:
                        await self._reconnect(backoff)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.warning(
                            "SSE Pub/Sub shard %d reconnect failed",
                            self.shard_id,
                            exc_info=True,
                        )
                    backoff = min(self._reconnect_cap, backoff * 2.0)
                    continue

                if message and message.get("type") == "message":
                    raw_channel = message.get("channel", "")
                    channel = (
                        raw_channel.decode("utf-8")
                        if isinstance(raw_channel, bytes)
                        else str(raw_channel)
                    )
                    if not channel:
                        async with self.lock:
                            if len(self.subscribers) == 1:
                                channel = next(iter(self.subscribers.keys()))
                    raw_data = message.get("data", "")
                    if channel:
                        await self.dispatch_message(channel, raw_data)
        except asyncio.CancelledError:
            raise
        finally:
            async with self.lock:
                pubsub = self.pubsub
                self.pubsub = None
            if pubsub is not None:
                with contextlib.suppress(Exception):
                    await pubsub.close()

    async def stop(self) -> None:
        """Stop the shard reader loop, wake all queues, and close Pub/Sub."""
        self._stopped = True
        async with self.lock:
            task = self.reader_task
            self.reader_task = None
            all_queues = [
                q for listeners in self.subscribers.values() for q in listeners
            ]
            self.subscribers.clear()
        for queue in all_queues:
            while not queue.empty():
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(None)
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        async with self.lock:
            pubsub = self.pubsub
            self.pubsub = None
        if pubsub is not None:
            with contextlib.suppress(Exception):
                await pubsub.close()


class SSEPubSubMultiplexer:
    """Process-level sharded Redis Pub/Sub fan-out multiplexer for SSE streams."""

    def __init__(
        self,
        *,
        shard_count: int | None = None,
        queue_maxsize: int = SSE_SUBSCRIBER_QUEUE_MAXSIZE,
        redis_factory: Callable[[], aioredis.Redis] | None = None,
        shutdown_event: asyncio.Event | None = None,
        reconnect_base_seconds: float = _SHARD_RECONNECT_BASE_SECONDS,
        reconnect_cap_seconds: float = _SHARD_RECONNECT_CAP_SECONDS,
    ) -> None:
        """Initialize the sharded SSE Pub/Sub multiplexer.

        Args:
            shard_count: Number of Redis Pub/Sub shards (clamped to 1..4).
            queue_maxsize: Bounded per-subscriber queue capacity.
            redis_factory: Factory returning an async Redis client.
            shutdown_event: Optional shared shutdown signal.
            reconnect_base_seconds: Initial reconnect backoff in seconds.
            reconnect_cap_seconds: Maximum reconnect backoff in seconds.
        """
        raw_shards = settings.sse_pubsub_shards if shard_count is None else shard_count
        self.shard_count = max(1, min(4, int(raw_shards)))
        self.queue_maxsize = max(1, int(queue_maxsize))
        self._redis_factory = redis_factory or get_redis_client
        self._shutdown_event = shutdown_event
        self._reconnect_base = reconnect_base_seconds
        self._reconnect_cap = reconnect_cap_seconds
        self._shards: list[_PubSubShard] = [
            _PubSubShard(
                idx,
                redis_factory=self._redis_factory,
                shutdown_event=self._shutdown_event,
                reconnect_base_seconds=self._reconnect_base,
                reconnect_cap_seconds=self._reconnect_cap,
            )
            for idx in range(self.shard_count)
        ]

    @property
    def total_pubsub_connections(self) -> int:
        """Total Redis Pub/Sub connections opened across all shards."""
        return sum(shard.pubsub_connections_created for shard in self._shards)

    def _sync_pubsub_metric(self) -> None:
        """Report current live physical Redis Pub/Sub connections to Prometheus."""
        active = sum(1 for shard in self._shards if shard.pubsub is not None)
        set_redis_pubsub_connections(active)

    def shard_for_channel(self, channel: str) -> _PubSubShard:
        """Map a channel deterministically to one shard via CRC32.

        Args:
            channel: Logical SSE Pub/Sub channel name.

        Returns:
            Assigned `_PubSubShard` instance.
        """
        idx = zlib.crc32(channel.encode("utf-8")) % self.shard_count
        return self._shards[idx]

    def bind_shutdown_event(self, shutdown_event: asyncio.Event) -> None:
        """Attach the process lifespan `shutdown_event` to all shards.

        Args:
            shutdown_event: Shared asyncio.Event triggered on SIGTERM.
        """
        self._shutdown_event = shutdown_event
        for shard in self._shards:
            shard._shutdown_event = shutdown_event

    async def start(self) -> None:
        """Reset stopped flags so shards are ready to accept subscribers."""
        for shard in self._shards:
            shard._stopped = False

    async def subscribe(self, channel: str) -> asyncio.Queue[SSEFrame | None]:
        """Subscribe a new SSE client to `channel` with a bounded queue.

        Args:
            channel: Logical SSE channel name.

        Returns:
            Bounded `asyncio.Queue` receiving `SSEFrame` items or `None` on
            slow-consumer eviction / multiplexer shutdown.
        """
        queue: asyncio.Queue[SSEFrame | None] = asyncio.Queue(
            maxsize=self.queue_maxsize
        )
        shard = self.shard_for_channel(channel)
        await shard.subscribe(channel, queue)
        self._sync_pubsub_metric()
        return queue

    async def unsubscribe(
        self,
        channel: str,
        queue: asyncio.Queue[SSEFrame | None],
    ) -> None:
        """Unsubscribe a client queue from `channel`."""
        shard = self.shard_for_channel(channel)
        await shard.unsubscribe(channel, queue)
        self._sync_pubsub_metric()

    async def stop(self) -> None:
        """Stop all shards and release all Redis Pub/Sub connections."""
        await asyncio.gather(*(shard.stop() for shard in self._shards))
        self._sync_pubsub_metric()


def get_sse_multiplexer() -> SSEPubSubMultiplexer:
    """Get or create the process-level `SSEPubSubMultiplexer` singleton.

    Returns:
        Active `SSEPubSubMultiplexer` instance.
    """
    global _sse_multiplexer
    if _sse_multiplexer is None:
        _sse_multiplexer = SSEPubSubMultiplexer()
    return _sse_multiplexer


async def reset_sse_multiplexer() -> None:
    """Stop and clear the process-level `SSEPubSubMultiplexer` singleton."""
    global _sse_multiplexer
    if _sse_multiplexer is not None:
        await _sse_multiplexer.stop()
        _sse_multiplexer = None


class QueueService:
    """Service handling 4-queue ARQ job enqueueing and cancellation."""

    @classmethod
    async def enqueue_tool_job(
        cls,
        session_id: uuid.UUID,
        tool_run_id: uuid.UUID,
        tool_name: str,
        input_params: dict[str, Any],
    ) -> str:
        """Enqueue an asynchronous tool execution into its dedicated ARQ queue.

        Args:
            session_id: Target editing session UUID.
            tool_run_id: ToolRun entity UUID, used directly as the ARQ _job_id.
            tool_name: Registered tool identifier string.
            input_params: Arbitrary parameter dictionary passed to the worker.

        Returns:
            The confirmed ARQ job ID string.
        """
        pool = await get_arq_pool()
        job_id_str = str(tool_run_id)
        queue_name = resolve_tool_queue_name(tool_name)
        job = await pool.enqueue_job(
            "execute_tool_job",
            str(session_id),
            job_id_str,
            tool_name,
            input_params,
            _job_id=job_id_str,
            _queue_name=queue_name,
        )

        if job is None:
            logger.warning("Job %s was already enqueued or skipped by ARQ", job_id_str)
            return job_id_str

        return job.job_id

    @classmethod
    async def enqueue_verify_job(
        cls,
        session_id: uuid.UUID,
        plan_id: uuid.UUID,
    ) -> str:
        """Enqueue an asynchronous post-completion verification job on `q:control`.

        Args:
            session_id: Target editing session UUID.
            plan_id: Completed ExecutionPlan UUID used to deduplicate the job.

        Returns:
            The confirmed ARQ job ID string.
        """
        pool = await get_arq_pool()
        job_id_str = f"verify:{plan_id}"
        job = await pool.enqueue_job(
            "verify_plan_job",
            str(session_id),
            str(plan_id),
            _job_id=job_id_str,
            _queue_name=QUEUE_CONTROL,
        )

        if job is None:
            logger.warning(
                "Verify job %s was already enqueued or skipped by ARQ", job_id_str
            )
            return job_id_str

        return job.job_id

    @classmethod
    async def enqueue_batch_job(
        cls,
        batch_id: uuid.UUID,
    ) -> str:
        """Enqueue an asynchronous multi-image batch processing job on `q:batch_item`.

        Args:
            batch_id: BatchJob entity UUID used to deduplicate the job.

        Returns:
            The confirmed ARQ job ID string.
        """
        pool = await get_arq_pool()
        job_id_str = f"batch:{batch_id}"
        job = await pool.enqueue_job(
            "execute_batch_job",
            str(batch_id),
            _job_id=job_id_str,
            _queue_name=QUEUE_BATCH_ITEM,
        )

        if job is None:
            logger.warning(
                "Batch job %s was already enqueued or skipped by ARQ", job_id_str
            )
            return job_id_str

        return job.job_id

    @classmethod
    async def enqueue_export_composite_job(
        cls,
        job_id: uuid.UUID,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        revision_id: uuid.UUID,
        export_options: dict[str, Any] | None = None,
    ) -> str:
        """Enqueue an asynchronous composite/AI-upscaled export job on `q:io_cloud`.

        Args:
            job_id: Export job UUID.
            user_id: Owner user UUID.
            session_id: Target editing session UUID.
            revision_id: Target revision UUID.
            export_options: Export format, quality, scale, and upscale options.

        Returns:
            The confirmed ARQ job ID string.
        """
        pool = await get_arq_pool()
        job_id_str = f"export:composite:{job_id}"
        job = await pool.enqueue_job(
            "execute_export_composite_job",
            str(job_id),
            str(user_id),
            str(session_id),
            str(revision_id),
            export_options or {},
            _job_id=job_id_str,
            _queue_name=QUEUE_IO_CLOUD,
        )
        if job is None:
            logger.warning(
                "Composite export job %s was already enqueued or skipped by ARQ",
                job_id_str,
            )
            return job_id_str
        return job.job_id

    @classmethod
    async def enqueue_export_batch_zip_job(
        cls,
        job_id: uuid.UUID,
        user_id: uuid.UUID,
        target_id: uuid.UUID,
        export_options: dict[str, Any] | None = None,
        *,
        queue_name: str = QUEUE_LOCAL_CV,
    ) -> str:
        """Enqueue an asynchronous batch ZIP export job on ARQ.

        Args:
            job_id: Export job UUID.
            user_id: Owner user UUID.
            target_id: Session or BatchJob UUID being exported.
            export_options: Export options including candidate asset/revision IDs.
            queue_name: Target ARQ queue name (defaults to `q:local_cv`).

        Returns:
            The confirmed ARQ job ID string.
        """
        pool = await get_arq_pool()
        job_id_str = f"export:batch_zip:{job_id}"
        job = await pool.enqueue_job(
            "execute_export_batch_zip_job",
            str(job_id),
            str(user_id),
            str(target_id),
            export_options or {},
            _job_id=job_id_str,
            _queue_name=queue_name,
        )
        if job is None:
            logger.warning(
                "Batch ZIP export job %s was already enqueued or skipped by ARQ",
                job_id_str,
            )
            return job_id_str
        return job.job_id

    @classmethod
    async def abort_tool_job(
        cls,
        tool_run_id: uuid.UUID,
        queue_name: str | None = None,
    ) -> bool:
        """Best-effort ARQ job abort across one or all dedicated queues.

        Args:
            tool_run_id: ToolRun UUID used as ARQ `_job_id`.
            queue_name: Optional explicit ARQ queue name. When omitted, iterates
                across all 4 queues (`q:io_cloud`, `q:local_cv`, `q:batch_item`,
                `q:control`) until cancellation succeeds.

        Returns:
            True if ARQ confirmed abort on a matching queue, else False.
        """
        queues = (queue_name,) if queue_name is not None else ALL_ARQ_QUEUES
        try:
            pool = await get_arq_pool()
        except Exception:
            logger.warning(
                "Could not obtain ARQ pool to abort job %s",
                tool_run_id,
                exc_info=True,
            )
            return False

        for target_queue in queues:
            try:
                aborted = await Job(
                    str(tool_run_id),
                    pool,
                    _queue_name=target_queue,
                ).abort(timeout=0.1)
                if aborted:
                    return True
            except Exception:
                logger.warning(
                    "Could not abort job %s on queue %s",
                    tool_run_id,
                    target_queue,
                    exc_info=True,
                )
        return False
