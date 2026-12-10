"""Tests for multi-tier Redis Lua rate limiting and atomic OTP IP counters."""

from __future__ import annotations

from fastapi import FastAPI, status
from fastapi.testclient import TestClient
import pytest

from app.core.errors import AppError, ErrorCode
from app.core.rate_limit import (
    RateLimitMiddleware,
    RateLimitRule,
    classify_rate_limit_tier,
)
from app.services import email_svc


class _FakeSlidingWindowRedis:
    """In-memory async Redis stub emulating the sliding-window & OTP Lua scripts."""

    def __init__(self) -> None:
        self.windows: dict[str, list[int]] = {}
        self.counters: dict[str, int] = {}
        self.ttls: dict[str, int] = {}
        self.kv: dict[str, str] = {}

    async def eval(
        self,
        script: str,
        numkeys: int,
        *args: str,
    ) -> list[int] | int:
        assert numkeys == 1
        key = str(args[0])
        if "ZREMRANGEBYSCORE" in script:
            now_ms = int(args[1])
            window_ms = int(args[2])
            limit = int(args[3])
            entries = [
                ts for ts in self.windows.get(key, []) if ts > now_ms - window_ms
            ]
            if len(entries) >= limit:
                reset_ms = entries[0] + window_ms
                retry_after = max(1, (reset_ms - now_ms + 999) // 1000)
                self.windows[key] = entries
                return [0, 0, reset_ms, retry_after]
            entries.append(now_ms)
            self.windows[key] = entries
            return [1, max(0, limit - len(entries)), now_ms + window_ms, 0]

        # Atomic OTP INCR + EXPIRE script
        ttl_seconds = int(args[1])
        count = self.counters.get(key, 0) + 1
        self.counters[key] = count
        if count == 1 or self.ttls.get(key, -1) < 0:
            self.ttls[key] = ttl_seconds
        return count

    async def ttl(self, key: str) -> int:
        return self.ttls.get(key, -2)

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self.kv[key] = value
        if ex is not None:
            self.ttls[key] = ex
        return True

    async def delete(self, key: str) -> int:
        self.kv.pop(key, None)
        return 1


def test_classify_rate_limit_tier() -> None:
    """Routes map deterministically to their configured tier or None when exempt."""
    assert classify_rate_limit_tier("/api/health") is None
    assert classify_rate_limit_tier("/api/health/ready") is None
    assert classify_rate_limit_tier("/api/auth/login") == "auth"
    assert classify_rate_limit_tier("/api/sessions/123/events") == "sse"
    assert classify_rate_limit_tier("/api/sessions/123/export") == "export"
    assert classify_rate_limit_tier("/api/sessions/123/segment-point") == "segmentation"
    assert classify_rate_limit_tier("/api/sessions/123/agent") == "agent"
    assert classify_rate_limit_tier("/api/sessions/123/tool-runs") == "agent"
    assert classify_rate_limit_tier("/api/sessions") == "default"


def test_rate_limit_middleware_enforces_429_and_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exceeding a tier quota returns 429 with rate_limit.exceeded and headers."""
    from app.core import rate_limit

    fake_redis = _FakeSlidingWindowRedis()
    monkeypatch.setattr(rate_limit, "_get_rate_limit_redis_client", lambda: fake_redis)

    mini_app = FastAPI()
    mini_app.add_middleware(
        RateLimitMiddleware,
        rules={"export": RateLimitRule(tier="export", limit=2, window_seconds=60)},
    )

    @mini_app.post("/api/sessions/{sid}/export")
    def _export(sid: str) -> dict[str, str]:
        return {"sid": sid}

    client = TestClient(mini_app)
    r1 = client.post("/api/sessions/abc/export")
    assert r1.status_code == 200
    assert r1.headers["x-ratelimit-limit"] == "2"
    assert r1.headers["x-ratelimit-remaining"] == "1"

    r2 = client.post("/api/sessions/abc/export")
    assert r2.status_code == 200
    assert r2.headers["x-ratelimit-remaining"] == "0"

    r3 = client.post("/api/sessions/abc/export")
    assert r3.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert r3.json()["error_code"] == str(ErrorCode.RATE_LIMIT_EXCEEDED)
    assert int(r3.headers["retry-after"]) >= 1
    assert r3.headers["x-ratelimit-limit"] == "2"
    assert r3.headers["x-ratelimit-remaining"] == "0"


def test_rate_limit_middleware_fails_open_when_redis_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cache Redis failure degrades gracefully without blocking API requests."""

    class _BrokenRedis:
        async def eval(self, *_args: object) -> None:
            raise ConnectionError("redis down")

    from app.core import rate_limit

    monkeypatch.setattr(
        rate_limit, "_get_rate_limit_redis_client", lambda: _BrokenRedis()
    )

    mini_app = FastAPI()
    mini_app.add_middleware(RateLimitMiddleware)

    @mini_app.get("/api/sessions")
    def _list() -> dict[str, bool]:
        return {"ok": True}

    client = TestClient(mini_app)
    resp = client.get("/api/sessions")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}


@pytest.mark.asyncio
async def test_send_otp_uses_atomic_lua_ip_counter_with_ttl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """email_svc.send_otp atomically increments auth:otp_rate:{ip} with 3600s TTL."""
    fake_redis = _FakeSlidingWindowRedis()
    sender = email_svc.ConsoleEmailSender()
    monkeypatch.setattr(email_svc, "get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(email_svc, "get_email_sender", lambda: sender)

    # Pre-seed 20 requests without TTL to verify Lua heals missing TTL and blocks #21
    ip_key = "auth:otp_rate:203.0.113.5"
    fake_redis.counters[ip_key] = 20
    fake_redis.ttls[ip_key] = -1

    with pytest.raises(AppError) as exc_info:
        await email_svc.send_otp("user@example.com", "login", client_ip="203.0.113.5")
    assert exc_info.value.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert exc_info.value.error_code is ErrorCode.OTP_IP_RATE_LIMITED
    assert fake_redis.ttls[ip_key] == 3600


def test_rate_limit_ignores_spoofed_xff_and_keys_pat_separately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Spoofing X-Forwarded-For cannot bypass IP limits; PAT tokens get own buckets."""
    from app.core import rate_limit

    fake_redis = _FakeSlidingWindowRedis()
    monkeypatch.setattr(rate_limit, "_get_rate_limit_redis_client", lambda: fake_redis)

    mini_app = FastAPI()
    mini_app.add_middleware(
        RateLimitMiddleware,
        rules={"default": RateLimitRule(tier="default", limit=1, window_seconds=60)},
    )

    @mini_app.get("/api/sessions")
    def _list() -> dict[str, bool]:
        return {"ok": True}

    client = TestClient(mini_app)
    r1 = client.get("/api/sessions", headers={"X-Forwarded-For": "1.1.1.1"})
    assert r1.status_code == 200
    # Changing X-Forwarded-For with same ASGI client must still hit the 1/min IP quota.
    r2 = client.get("/api/sessions", headers={"X-Forwarded-For": "2.2.2.2"})
    assert r2.status_code == status.HTTP_429_TOO_MANY_REQUESTS

    # Distinct PAT bearer tokens are keyed independently from the IP bucket.
    pat_a = client.get(
        "/api/sessions", headers={"Authorization": "Bearer ast_token_alpha_123"}
    )
    pat_b = client.get(
        "/api/sessions", headers={"Authorization": "Bearer ast_token_beta_456"}
    )
    assert pat_a.status_code == 200
    assert pat_b.status_code == 200
    pat_a_second = client.get(
        "/api/sessions", headers={"Authorization": "Bearer ast_token_alpha_123"}
    )
    assert pat_a_second.status_code == status.HTTP_429_TOO_MANY_REQUESTS
