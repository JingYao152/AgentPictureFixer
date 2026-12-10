"""Distributed Redis sliding-window circuit breaker for vision providers."""

from __future__ import annotations

import logging
import time
from typing import Any
import uuid

from app.providers.redis_limiter import api_key_hash, resolve_cache_redis

logger = logging.getLogger(__name__)


def circuit_breaker_prefix(adapter_name: str, api_key: str | None) -> str:
    """Build the Redis key prefix for a provider circuit breaker.

    Args:
        adapter_name: Provider adapter name.
        api_key: Optional provider API key for per-key isolation.

    Returns:
        Key prefix `cb:{adapter_name}:{api_key_hash[:8]}`.
    """
    return f"cb:{adapter_name}:{api_key_hash(api_key)}"


class RedisCircuitBreaker:
    """Sliding-window provider circuit breaker backed by Redis."""

    def __init__(
        self,
        *,
        redis_client: Any | None = None,  # ruff: ignore[any-type]
        window_seconds: int = 60,
        min_samples: int = 10,
        failure_rate_threshold: float = 0.50,
        open_ttl_seconds: int = 30,
        probe_ttl_seconds: int = 60,
        tripped_ttl_seconds: int = 300,
    ) -> None:
        """Initialize circuit-breaker thresholds and Redis backend.

        Args:
            redis_client: Optional explicit async Redis client.
            window_seconds: Sliding observation window length in seconds.
            min_samples: Minimum samples required before tripping `OPEN`.
            failure_rate_threshold: Failure ratio threshold (strictly greater).
            open_ttl_seconds: Cooldown duration in `OPEN` state.
            probe_ttl_seconds: Lock TTL for a single `HALF_OPEN` probe.
            tripped_ttl_seconds: Window remembering a prior trip for `HALF_OPEN`.
        """
        self._redis = redis_client
        self.window_seconds = window_seconds
        self.min_samples = min_samples
        self.failure_rate_threshold = failure_rate_threshold
        self.open_ttl_seconds = open_ttl_seconds
        self.probe_ttl_seconds = probe_ttl_seconds
        self.tripped_ttl_seconds = tripped_ttl_seconds

    def _client(self) -> Any | None:  # ruff: ignore[any-type]
        """Return the configured Redis client or resolve the default cache client."""
        return self._redis if self._redis is not None else resolve_cache_redis()

    async def before_call(
        self,
        adapter_name: str,
        api_key: str | None,
        *,
        probe_ttl_seconds: int | None = None,
    ) -> tuple[bool, bool]:
        """Determine whether a provider call is permitted under the circuit state.

        Args:
            adapter_name: Provider adapter name.
            api_key: Optional provider API key.
            probe_ttl_seconds: Optional override for `HALF_OPEN` probe lock TTL.

        Returns:
            Tuple `(allowed, is_probe)`. When `allowed` is False, the caller must
            skip this adapter immediately. When `is_probe` is True, the caller
            holds the single `HALF_OPEN` probe gate.
        """
        client = self._client()
        if client is None:
            return True, False
        prefix = circuit_breaker_prefix(adapter_name, api_key)
        ttl = max(
            15,
            int(
                probe_ttl_seconds
                if probe_ttl_seconds is not None
                else self.probe_ttl_seconds
            ),
        )
        try:
            state = await client.get(f"{prefix}:state")
            if state in ("OPEN", b"OPEN"):
                return False, False
            tripped = await client.get(f"{prefix}:tripped")
            if tripped:
                acquired = await client.set(
                    f"{prefix}:probe",
                    "1",
                    nx=True,
                    ex=ttl,
                )
                return bool(acquired), bool(acquired)
            return True, False
        except Exception:
            logger.debug("Circuit breaker read failed for %s; failing open", prefix)
            return True, False

    async def release_probe(self, adapter_name: str, api_key: str | None) -> None:
        """Release a held `HALF_OPEN` probe lock without recording failure."""
        client = self._client()
        if client is None:
            return
        prefix = circuit_breaker_prefix(adapter_name, api_key)
        try:
            await client.delete(f"{prefix}:probe")
        except Exception:
            logger.debug("Circuit breaker release_probe failed for %s", prefix)

    async def record_success(
        self,
        adapter_name: str,
        api_key: str | None,
        *,
        is_probe: bool = False,
    ) -> None:
        """Record a successful provider call and close a probed circuit.

        Args:
            adapter_name: Provider adapter name.
            api_key: Optional provider API key.
            is_probe: Whether this call was a `HALF_OPEN` probe.
        """
        client = self._client()
        if client is None:
            return
        prefix = circuit_breaker_prefix(adapter_name, api_key)
        try:
            if is_probe:
                await client.delete(
                    f"{prefix}:window",
                    f"{prefix}:state",
                    f"{prefix}:tripped",
                    f"{prefix}:probe",
                )
                return
            await self._record_sample(client, prefix, succeeded=True)
        except Exception:
            logger.debug("Circuit breaker record_success failed for %s", prefix)

    async def record_failure(
        self,
        adapter_name: str,
        api_key: str | None,
        *,
        is_probe: bool = False,
    ) -> bool:
        """Record a provider health failure and trip `OPEN` when threshold breaks.

        Args:
            adapter_name: Provider adapter name.
            api_key: Optional provider API key.
            is_probe: Whether this call was a `HALF_OPEN` probe.

        Returns:
            ``True`` when this failure tripped or re-opened the breaker, else ``False``.
        """
        client = self._client()
        if client is None:
            return False
        prefix = circuit_breaker_prefix(adapter_name, api_key)
        try:
            if is_probe:
                await client.set(f"{prefix}:state", "OPEN", ex=self.open_ttl_seconds)
                await client.set(f"{prefix}:tripped", "1", ex=self.tripped_ttl_seconds)
                await client.delete(f"{prefix}:probe")
                return True
            return await self._record_sample(client, prefix, succeeded=False)
        except Exception:
            logger.debug("Circuit breaker record_failure failed for %s", prefix)
            return False

    async def _record_sample(
        self,
        client: Any,  # ruff: ignore[any-type]
        prefix: str,
        *,
        succeeded: bool,
    ) -> bool:
        """Append one outcome to the 60s ZSET window and evaluate tripping.

        Returns:
            ``True`` if this sample tripped the breaker ``OPEN``, else ``False``.
        """
        now_ms = int(time.time() * 1000)
        cutoff_ms = now_ms - (self.window_seconds * 1000)
        window_key = f"{prefix}:window"
        member = f"{now_ms}:{uuid.uuid4().hex[:8]}:{1 if succeeded else 0}"
        await client.zadd(window_key, {member: float(now_ms)})
        await client.zremrangebyscore(window_key, "-inf", cutoff_ms)
        await client.expire(window_key, self.window_seconds * 2)

        if succeeded:
            return False
        members = await client.zrange(window_key, 0, -1)
        total = len(members)
        if total < self.min_samples:
            return False
        failures = 0
        for item in members:
            decoded = item.decode("utf-8") if isinstance(item, bytes) else str(item)
            if decoded.endswith(":0"):
                failures += 1
        if (failures / total) > self.failure_rate_threshold:
            await client.set(f"{prefix}:state", "OPEN", ex=self.open_ttl_seconds)
            await client.set(f"{prefix}:tripped", "1", ex=self.tripped_ttl_seconds)
            logger.warning(
                "Circuit breaker tripped OPEN for %s (%d/%d failures in %ds)",
                prefix,
                failures,
                total,
                self.window_seconds,
            )
            return True
        return False
