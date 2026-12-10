"""Multi-tier atomic Redis Lua sliding-window rate-limiting ASGI middleware."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import logging
import time
from typing import TYPE_CHECKING, cast
import uuid

from fastapi import status
from fastapi.responses import JSONResponse

from app.core.errors import ErrorCode
from app.core.security import COOKIE_NAME, decode_access_token
from app.services import queue_svc


def _get_rate_limit_redis_client() -> aioredis.Redis:
    """Return the Cache Redis client used by the sliding-window rate limiter.

    Returns:
        Async Cache Redis client instance.
    """
    return queue_svc.get_cache_redis_client()


if TYPE_CHECKING:
    from collections.abc import Awaitable

    import redis.asyncio as aioredis
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]

redis.call("ZREMRANGEBYSCORE", key, "-inf", now_ms - window_ms)
local count = redis.call("ZCARD", key)
if count >= limit then
    local oldest = redis.call("ZRANGE", key, 0, 0, "WITHSCORES")
    local reset_ms = now_ms + window_ms
    if oldest and #oldest >= 2 then
        reset_ms = tonumber(oldest[2]) + window_ms
    end
    local retry_after = math.max(1, math.ceil((reset_ms - now_ms) / 1000))
    return {0, 0, reset_ms, retry_after}
end

redis.call("ZADD", key, now_ms, member)
redis.call("PEXPIRE", key, window_ms + 1000)
local remaining = math.max(0, limit - count - 1)
return {1, remaining, now_ms + window_ms, 0}
"""


@dataclass(frozen=True, slots=True)
class RateLimitRule:
    """Sliding-window quota for a single API route tier."""

    tier: str
    limit: int
    window_seconds: int = 60
    key_by_ip_only: bool = False


DEFAULT_RATE_LIMIT_RULES: dict[str, RateLimitRule] = {
    "auth": RateLimitRule(
        tier="auth", limit=60, window_seconds=60, key_by_ip_only=True
    ),
    "export": RateLimitRule(tier="export", limit=20, window_seconds=60),
    "segmentation": RateLimitRule(tier="segmentation", limit=60, window_seconds=60),
    "agent": RateLimitRule(tier="agent", limit=30, window_seconds=60),
    "sse": RateLimitRule(tier="sse", limit=30, window_seconds=60),
    "default": RateLimitRule(tier="default", limit=240, window_seconds=60),
}

_EXEMPT_PREFIXES = (
    "/api/health",
    "/docs",
    "/redoc",
    "/openapi.json",
)


def classify_rate_limit_tier(path: str) -> str | None:
    """Map an HTTP request path to its rate-limit tier (or None if exempt).

    Args:
        path: Raw request URL path.

    Returns:
        Tier name (`auth`, `export`, `segmentation`, `agent`, `sse`, `default`)
        or `None` when the route is exempt from rate limiting.
    """
    if not path.startswith("/api/"):
        return None
    if any(
        path == prefix or path.startswith(f"{prefix}/") for prefix in _EXEMPT_PREFIXES
    ):
        return None
    if path.startswith("/api/auth"):
        return "auth"
    if path.endswith("/events"):
        return "sse"
    if (
        path.endswith("/export")
        or path.endswith("/export-batch")
        or path.endswith("/export-zip")
        or path.startswith("/api/export/")
    ):
        return "export"
    if "/segment-point" in path or "/segment-embedding" in path:
        return "segmentation"
    if (
        "/agent" in path
        or "/plans" in path
        or "/tool-runs" in path
        or path.endswith("/generate")
        or path.startswith("/api/batch-jobs")
    ):
        return "agent"
    return "default"


def _extract_header(headers: list[tuple[bytes, bytes]], name: bytes) -> str | None:
    for key, val in headers:
        if key.lower() == name:
            return val.decode("latin-1", errors="ignore").strip()
    return None


def _extract_client_ip(scope: Scope) -> str:
    """Resolve client IP preferring Uvicorn's proxy-validated ``scope['client']``.

    When Uvicorn runs with ``--proxy-headers --forwarded-allow-ips``, it
    already rewrites ``scope['client']`` from trusted reverse proxies while
    rejecting spoofed ``X-Forwarded-For`` headers from external clients.

    Args:
        scope: ASGI connection scope dictionary.

    Returns:
        Resolved client IP address string, or ``"unknown"``.
    """
    client = scope.get("client")
    if client and isinstance(client, tuple) and len(client) >= 1 and client[0]:
        return str(client[0])
    headers: list[tuple[bytes, bytes]] = list(scope.get("headers") or [])
    real_ip = _extract_header(headers, b"x-real-ip")
    if real_ip:
        return real_ip
    forwarded_for = _extract_header(headers, b"x-forwarded-for")
    if forwarded_for:
        last_hop = forwarded_for.rsplit(",", 1)[-1].strip()
        if last_hop:
            return last_hop
    return "unknown"


def _extract_auth_subject(scope: Scope) -> str | None:
    """Extract verified JWT subject or hashed PAT key without DB I/O.

    Args:
        scope: Incoming ASGI HTTP scope.

    Returns:
        Subject key (`u:<jwt_sub>` or `pat:<sha256_16>`), or `None` when absent.
    """
    headers: list[tuple[bytes, bytes]] = list(scope.get("headers") or [])
    token: str | None = None

    auth_header = _extract_header(headers, b"authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        candidate = auth_header[7:].strip()
        if candidate.startswith("ast_"):
            pat_digest = hashlib.sha256(candidate.encode("utf-8")).hexdigest()[:16]
            return f"pat:{pat_digest}"
        if candidate:
            token = candidate

    if token is None:
        cookie_header = _extract_header(headers, b"cookie")
        if cookie_header:
            for part in cookie_header.split(";"):
                name, sep, value = part.strip().partition("=")
                if sep and name == COOKIE_NAME and value:
                    token = value.strip()
                    break

    if not token:
        return None
    jwt_sub = decode_access_token(token)
    return f"u:{jwt_sub}" if jwt_sub else None


class RateLimitMiddleware:
    """Pure ASGI sliding-window rate limiter backed by Cache Redis Lua scripts.

    Uses pure ASGI (not `BaseHTTPMiddleware`) so Server-Sent Events and
    streaming responses are never buffered. Fails open if Cache Redis is
    unreachable so transient cache outages do not take down API availability.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        rules: dict[str, RateLimitRule] | None = None,
    ) -> None:
        """Initialize the middleware with optional per-tier quota overrides.

        Args:
            app: Downstream ASGI application.
            rules: Optional mapping of tier name -> `RateLimitRule`.
        """
        self.app = app
        self.rules = dict(DEFAULT_RATE_LIMIT_RULES)
        if rules:
            self.rules.update(rules)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Evaluate the sliding-window quota and forward or reject with 429."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", "GET")).upper()
        if method == "OPTIONS":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path", ""))
        tier = classify_rate_limit_tier(path)
        if tier is None:
            await self.app(scope, receive, send)
            return

        rule = self.rules.get(tier, self.rules["default"])
        client_ip = _extract_client_ip(scope)
        auth_subject = None if rule.key_by_ip_only else _extract_auth_subject(scope)
        subject = auth_subject if auth_subject else f"ip:{client_ip}"
        redis_key = f"rl:{rule.tier}:{subject}"

        now_ms = int(time.time() * 1000)
        window_ms = rule.window_seconds * 1000
        member = f"{now_ms}:{uuid.uuid4().hex[:8]}"

        allowed = True
        remaining = rule.limit
        reset_epoch = int((now_ms + window_ms) / 1000)
        retry_after = 1

        try:
            redis_client = _get_rate_limit_redis_client()
            raw_res = await cast(
                "Awaitable[list[int]]",
                redis_client.eval(
                    SLIDING_WINDOW_LUA,
                    1,
                    redis_key,
                    str(now_ms),
                    str(window_ms),
                    str(rule.limit),
                    member,
                ),
            )
            if isinstance(raw_res, (list, tuple)) and len(raw_res) >= 4:
                allowed = int(raw_res[0]) == 1
                remaining = max(0, int(raw_res[1]))
                reset_epoch = max(1, int(int(raw_res[2]) / 1000))
                retry_after = max(1, int(raw_res[3]))
        except Exception:
            logger.debug(
                "Rate limiter failed open for tier=%s subject=%s",
                rule.tier,
                subject,
                exc_info=True,
            )
            await self.app(scope, receive, send)
            return

        rate_headers = [
            (b"x-ratelimit-limit", str(rule.limit).encode("ascii")),
            (b"x-ratelimit-remaining", str(remaining).encode("ascii")),
            (b"x-ratelimit-reset", str(reset_epoch).encode("ascii")),
        ]

        if not allowed:
            response = JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={
                    "detail": "Rate limit exceeded. Please retry later.",
                    "error_code": str(ErrorCode.RATE_LIMIT_EXCEEDED),
                    "params": {
                        "tier": rule.tier,
                        "limit": rule.limit,
                        "window_seconds": rule.window_seconds,
                        "retry_after_seconds": retry_after,
                    },
                },
                headers={
                    "Retry-After": str(retry_after),
                    "X-RateLimit-Limit": str(rule.limit),
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": str(reset_epoch),
                    "X-RateLimit-Scope": str(rule.tier),
                },
            )
            await response(scope, receive, send)
            return

        async def _send_with_rate_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                headers.extend(rate_headers)
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, _send_with_rate_headers)
