"""Unit tests for SSEPubSubMultiplexer, slow-consumer eviction, and stream replay."""

# ruff: file-ignore[any-type]

from __future__ import annotations

import asyncio
import json
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.services.queue_svc import (
    SSEFrame,
    SSEPubSubMultiplexer,
    is_event_id_newer,
    parse_sse_event_id,
    replay_sse_stream,
)


class _FakePubSub:
    """In-memory async Redis Pub/Sub stand-in for deterministic multiplexer tests."""

    def __init__(self, *, fail_once: bool = False) -> None:
        self.subscribed: list[str] = []
        self.unsubscribed: list[str] = []
        self.closed = False
        self.fail_once = fail_once
        self._messages: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    async def subscribe(self, *channels: str) -> None:
        for channel in channels:
            self.subscribed.append(channel)

    async def unsubscribe(self, *channels: str) -> None:
        for channel in channels:
            self.unsubscribed.append(channel)

    async def close(self) -> None:
        self.closed = True

    def push_message(self, channel: str, payload: dict[str, Any]) -> None:
        self._messages.put_nowait(
            {
                "type": "message",
                "channel": channel,
                "data": json.dumps(payload),
            }
        )

    async def get_message(
        self,
        *,
        ignore_subscribe_messages: bool = True,
        timeout: float = 0.5,
    ) -> dict[str, Any] | None:
        _ = ignore_subscribe_messages
        if self.fail_once:
            self.fail_once = False
            raise ConnectionError("simulated redis disconnect")
        try:
            return await asyncio.wait_for(self._messages.get(), timeout=timeout)
        except TimeoutError:
            return None


class _FakeRedisFactory:
    """Factory tracking how many Pub/Sub connections a multiplexer opens."""

    def __init__(self, *, fail_first_connection: bool = False) -> None:
        self.pubsubs: list[_FakePubSub] = []
        self._fail_first = fail_first_connection

    def __call__(self) -> Any:
        factory = self

        class _Client:
            def pubsub(self) -> _FakePubSub:
                should_fail = factory._fail_first and len(factory.pubsubs) == 0
                ps = _FakePubSub(fail_once=should_fail)
                factory.pubsubs.append(ps)
                return ps

        return _Client()


@pytest.mark.asyncio
async def test_multiplexer_shares_bounded_pubsub_shards_across_many_clients() -> None:
    """Hundreds of SSE clients across channels share at most shard_count connections."""
    factory = _FakeRedisFactory()
    mux = SSEPubSubMultiplexer(shard_count=2, queue_maxsize=64, redis_factory=factory)
    await mux.start()

    try:
        queues: list[tuple[str, asyncio.Queue[SSEFrame | None]]] = []
        for idx in range(100):
            channel = f"session:s-{idx % 10}:events"
            q = await mux.subscribe(channel)
            queues.append((channel, q))

        assert mux.total_pubsub_connections <= 2
        assert len(factory.pubsubs) <= 2

        # Broadcast one event on session:s-3:events via its assigned shard pubsub
        target_channel = "session:s-3:events"
        shard = mux.shard_for_channel(target_channel)
        assert shard.pubsub is not None
        shard.pubsub.push_message(
            target_channel,
            {"id": "1700000000001-0", "event_type": "progress", "progress": 42},
        )

        matching = [q for ch, q in queues if ch == target_channel]
        assert len(matching) == 10
        for q in matching:
            frame = await asyncio.wait_for(q.get(), timeout=2.0)
            assert frame is not None
            assert frame.event_id == "1700000000001-0"
            assert frame.event_type == "progress"
            assert "id: 1700000000001-0\n" in frame.format_sse()

        # Unsubscribe all listeners on target_channel -> triggers Redis unsubscribe once
        for ch, q in queues:
            if ch == target_channel:
                await mux.unsubscribe(ch, q)
        assert target_channel in shard.pubsub.unsubscribed
    finally:
        await mux.stop()


@pytest.mark.asyncio
async def test_slow_consumer_evicted_without_blocking_healthy_subscriber() -> None:
    """A full bounded queue is evicted cleanly while healthy subscribers stream."""
    factory = _FakeRedisFactory()
    mux = SSEPubSubMultiplexer(shard_count=1, queue_maxsize=4, redis_factory=factory)
    await mux.start()
    channel = "session:slow-test:events"

    try:
        slow_q = await mux.subscribe(channel)
        fast_q = await mux.subscribe(channel)
        shard = mux.shard_for_channel(channel)

        # Fill slow_q beyond maxsize=4 while draining fast_q
        for seq in range(6):
            await shard.dispatch_message(
                channel,
                json.dumps({"id": f"1700000000000-{seq}", "event_type": "progress"}),
            )
            fast_frame = await asyncio.wait_for(fast_q.get(), timeout=1.0)
            assert fast_frame is not None
            assert fast_frame.event_id == f"1700000000000-{seq}"

        # Slow consumer was evicted and receives None sentinel
        eviction = await asyncio.wait_for(slow_q.get(), timeout=1.0)
        assert eviction is None
        assert slow_q not in shard.subscribers.get(channel, set())
        assert fast_q in shard.subscribers.get(channel, set())
    finally:
        await mux.stop()


@pytest.mark.asyncio
async def test_shard_reconnect_supervisor_resubscribes_after_error() -> None:
    """When a shard Pub/Sub drops, supervisor reconnects and re-subscribes channels."""
    factory = _FakeRedisFactory(fail_first_connection=True)
    mux = SSEPubSubMultiplexer(
        shard_count=1,
        queue_maxsize=16,
        redis_factory=factory,
        reconnect_base_seconds=0.02,
        reconnect_cap_seconds=0.05,
    )
    await mux.start()
    channel = "session:reconnect-test:events"

    try:
        q = await mux.subscribe(channel)
        # Wait for supervisor to reconnect and open second pubsub
        for _ in range(50):
            if len(factory.pubsubs) >= 2 and channel in factory.pubsubs[1].subscribed:
                break
            await asyncio.sleep(0.02)

        assert len(factory.pubsubs) >= 2
        assert factory.pubsubs[0].closed is True
        assert channel in factory.pubsubs[1].subscribed

        factory.pubsubs[1].push_message(
            channel,
            {"id": "1700000000010-0", "event_type": "step_completed"},
        )
        frame = await asyncio.wait_for(q.get(), timeout=2.0)
        assert frame is not None
        assert frame.event_id == "1700000000010-0"
        assert frame.event_type == "step_completed"
    finally:
        await mux.stop()


@pytest.mark.asyncio
async def test_replay_sse_stream_and_monotonic_id_deduplication() -> None:
    """Stream replay fetches strictly newer events and supports monotonic dedup."""
    assert parse_sse_event_id("1700000000000-2") == (1700000000000, 2)
    assert parse_sse_event_id("invalid") is None
    assert is_event_id_newer("1700000000000-2", "1700000000000-1") is True
    assert is_event_id_newer("1700000000000-1", "1700000000000-1") is False
    assert is_event_id_newer("1700000000000-0", "1700000000000-1") is False

    fake_redis = AsyncMock()
    fake_redis.exists.return_value = 1
    fake_redis.xrange.return_value = [
        ("1700000000000-2", {"data": json.dumps({"event_type": "progress", "p": 50})}),
        (
            "1700000000000-3",
            {"data": json.dumps({"event_type": "step_completed", "p": 100})},
        ),
    ]
    frames = await replay_sse_stream(
        "session:abc:events",
        "1700000000000-1",
        redis_client=fake_redis,
    )
    assert frames is not None
    assert [f.event_id for f in frames] == ["1700000000000-2", "1700000000000-3"]
    assert frames[1].event_type == "step_completed"
    fake_redis.xrange.assert_awaited_once_with(
        "sse:stream:session:abc:events",
        min="(1700000000000-1",
        max="+",
        count=500,
    )

    # Expired / missing stream returns None so caller falls back to DB snapshot
    fake_redis.exists.return_value = 0
    assert (
        await replay_sse_stream(
            "session:abc:events",
            "1700000000000-1",
            redis_client=fake_redis,
        )
        is None
    )
    # Malformed last_event_id returns None
    assert (
        await replay_sse_stream(
            "session:abc:events",
            "not-a-stream-id",
            redis_client=fake_redis,
        )
        is None
    )
