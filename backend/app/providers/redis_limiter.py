"""Distributed Redis Lua ZSET lease semaphore for provider and user concurrency."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import contextlib
import hashlib
import logging
import random
import time
from typing import TYPE_CHECKING, Any
import uuid

from app.services import queue_svc

if TYPE_CHECKING:
    from types import TracebackType

logger = logging.getLogger(__name__)

_LOCAL_FALLBACK_MAX_KEYS = 512
_LOCAL_SEMAPHORES: OrderedDict[str, asyncio.Semaphore] = OrderedDict()

_ACQUIRE_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local lease_ttl_ms = tonumber(ARGV[3])
local token = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, '-inf', now_ms)
local count = redis.call('ZCARD', key)
if count < limit then
    redis.call('ZADD', key, now_ms + lease_ttl_ms, token)
    redis.call('PEXPIRE', key, lease_ttl_ms * 2)
    return 1
end
return 0
"""

_RENEW_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local lease_ttl_ms = tonumber(ARGV[2])
local token = ARGV[3]
if redis.call('ZSCORE', key, token) then
    redis.call('ZADD', key, now_ms + lease_ttl_ms, token)
    redis.call('PEXPIRE', key, lease_ttl_ms * 2)
    return 1
end
return 0
"""

_RELEASE_LUA = """
return redis.call('ZREM', KEYS[1], ARGV[1])
"""


def api_key_hash(api_key: str | None) -> str:
    """Return an 8-character SHA-256 prefix isolating buckets per API key.

    Args:
        api_key: Optional provider API key; defaults to `"local"` when absent.

    Returns:
        First 8 hex characters of SHA-256(api_key or "local").
    """
    return hashlib.sha256((api_key or "local").encode("utf-8")).hexdigest()[:8]


def provider_semaphore_key(adapter_name: str, api_key: str | None) -> str:
    """Build the Redis key for a provider concurrency semaphore bucket.

    Args:
        adapter_name: Adapter identifier (e.g. `"dashscope"`, `"fal"`).
        api_key: Optional provider API key for BYOK bucket isolation.

    Returns:
        Redis key `sem:provider:{adapter_name}:{api_key_hash[:8]}`.
    """
    return f"sem:provider:{adapter_name}:{api_key_hash(api_key)}"


def user_semaphore_key(user_id: uuid.UUID | str) -> str:
    """Build the Redis key for a per-user concurrency semaphore bucket.

    Args:
        user_id: User UUID or string identifier.

    Returns:
        Redis key `sem:user:{user_id}`.
    """
    return f"sem:user:{user_id}"


def resolve_cache_redis() -> Any | None:  # ruff: ignore[any-type] - redis client
    """Resolve the cache/limiter Redis client with single-Redis fallback.

    Returns:
        Async Redis client, or None when unavailable.
    """
    getter = getattr(queue_svc, "get_cache_redis_client", queue_svc.get_redis_client)
    try:
        return getter()
    except Exception:
        return None


def _local_fallback_semaphore(key: str, limit: int) -> asyncio.Semaphore:
    """Return an LRU-bounded local asyncio.Semaphore for degraded mode.

    Args:
        key: Semaphore key.
        limit: Maximum concurrent holders.

    Returns:
        Bounded local semaphore.
    """
    sem = _LOCAL_SEMAPHORES.get(key)
    if sem is not None:
        _LOCAL_SEMAPHORES.move_to_end(key)
        return sem
    sem = asyncio.Semaphore(limit)
    _LOCAL_SEMAPHORES[key] = sem
    while len(_LOCAL_SEMAPHORES) > _LOCAL_FALLBACK_MAX_KEYS:
        _LOCAL_SEMAPHORES.popitem(last=False)
    return sem


class SemaphoreAcquireTimeoutError(TimeoutError):
    """Raised when waiting for a distributed or fallback semaphore times out."""


class RedisLeaseSemaphore:
    """Async context manager implementing a Redis Lua ZSET lease semaphore."""

    def __init__(
        self,
        key: str,
        limit: int,
        *,
        lease_ttl_ms: int = 60_000,
        acquire_timeout: float = 60.0,
        redis_client: Any | None = None,  # ruff: ignore[any-type]
    ) -> None:
        """Initialize a distributed lease semaphore handle.

        Args:
            key: Redis ZSET key for this concurrency bucket.
            limit: Maximum simultaneous lease holders allowed.
            lease_ttl_ms: Lease expiration in milliseconds.
            acquire_timeout: Maximum seconds to wait for a slot.
            redis_client: Optional explicit async Redis client.
        """
        self.key = key
        self.limit = max(1, limit)
        self.lease_ttl_ms = max(5_000, lease_ttl_ms)
        self.acquire_timeout = max(0.1, acquire_timeout)
        self._redis = redis_client
        self._token = uuid.uuid4().hex
        self._acquired_redis = False
        self._local_sem: asyncio.Semaphore | None = None
        self._renew_task: asyncio.Task[None] | None = None

    async def _renew_loop(self, client: Any) -> None:  # ruff: ignore[any-type]
        """Periodically extend the active Redis lease while the call runs.

        Args:
            client: Active async Redis client.

        Raises:
            asyncio.CancelledError: Re-raised when the lease is released.
        """
        interval = max(5.0, (self.lease_ttl_ms / 1000.0) / 3.0)
        try:
            while True:
                await asyncio.sleep(interval)
                now_ms = int(time.time() * 1000)
                await client.eval(
                    _RENEW_LUA,
                    1,
                    self.key,
                    now_ms,
                    self.lease_ttl_ms,
                    self._token,
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("Redis semaphore renew failed for %s", self.key)

    async def __aenter__(self) -> RedisLeaseSemaphore:
        """Acquire a distributed lease, falling back to bounded local semaphore.

        Returns:
            The entered semaphore context manager.

        Raises:
            SemaphoreAcquireTimeoutError: If no slot becomes available in time.
        """
        client = self._redis if self._redis is not None else resolve_cache_redis()
        if client is not None and hasattr(client, "eval"):
            deadline = time.monotonic() + self.acquire_timeout
            try:
                while True:
                    now_ms = int(time.time() * 1000)
                    acquired = await client.eval(
                        _ACQUIRE_LUA,
                        1,
                        self.key,
                        now_ms,
                        self.limit,
                        self.lease_ttl_ms,
                        self._token,
                    )
                    if acquired:
                        self._redis = client
                        self._acquired_redis = True
                        self._renew_task = asyncio.create_task(self._renew_loop(client))
                        return self
                    if time.monotonic() >= deadline:
                        raise SemaphoreAcquireTimeoutError(
                            f"Timed out waiting for semaphore {self.key}"
                        )
                    await asyncio.sleep(random.uniform(0.05, 0.15))
            except SemaphoreAcquireTimeoutError:
                raise
            except Exception:
                logger.debug(
                    "Redis semaphore unavailable for %s; using local fallback",
                    self.key,
                )

        sem = _local_fallback_semaphore(self.key, self.limit)
        try:
            await asyncio.wait_for(sem.acquire(), timeout=self.acquire_timeout)
        except TimeoutError as exc:
            raise SemaphoreAcquireTimeoutError(
                f"Timed out waiting for fallback semaphore {self.key}"
            ) from exc
        self._local_sem = sem
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Release the acquired lease and cancel background renewal."""
        _ = exc_type, exc, tb
        if self._renew_task is not None:
            self._renew_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._renew_task
            self._renew_task = None

        if self._acquired_redis and self._redis is not None:
            self._acquired_redis = False
            with contextlib.suppress(Exception):
                await self._redis.eval(_RELEASE_LUA, 1, self.key, self._token)

        if self._local_sem is not None:
            self._local_sem.release()
            self._local_sem = None
