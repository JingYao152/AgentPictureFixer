"""Personal access token issuing, listing, revocation, and authentication."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import hashlib
import json
import logging
import secrets
from typing import TYPE_CHECKING, cast
import uuid

from redis.exceptions import RedisError
from sqlalchemy import select, update

from app.core.database import async_session_factory
from app.models.api_token import ApiToken
from app.models.user import User
from app.services.queue_svc import get_cache_redis_client

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

TOKEN_PREFIX = "ast_"
TOKEN_BYTES = 32
AUTH_USER_CACHE_TTL_SECONDS = 60
AUTH_PAT_CACHE_TTL_SECONDS = 60
PAT_TOUCH_THROTTLE_SECONDS = 300

_background_touch_tasks: set[asyncio.Task[None]] = set()


def user_cache_key(user_id: uuid.UUID) -> str:
    """Build the Cache Redis key for an active user identity snapshot.

    Args:
        user_id: User UUID.

    Returns:
        Cache Redis key string.
    """
    return f"auth:user:{user_id}"


def pat_cache_key(token_hash: str) -> str:
    """Build the Cache Redis key for a verified PAT hash mapping.

    Args:
        token_hash: SHA-256 hex digest of the personal access token.

    Returns:
        Cache Redis key string.
    """
    return f"auth:pat:{token_hash}"


def pat_touch_key(token_id: uuid.UUID) -> str:
    """Build the Cache Redis throttle key for PAT ``last_used_at`` updates.

    Args:
        token_id: Personal access token UUID.

    Returns:
        Cache Redis throttle key string.
    """
    return f"auth:pat_touch:{token_id}"


def _serialize_user(user: User) -> str:
    """Serialize non-sensitive active User fields for short-TTL Redis caching.

    Args:
        user: User entity to serialize.

    Returns:
        JSON payload string.
    """
    return json.dumps(
        {
            "id": str(user.id),
            "email": user.email,
            "display_name": user.display_name,
            "avatar_url": user.avatar_url,
            "email_verified": bool(user.email_verified),
            "is_active": bool(user.is_active),
            "created_at": user.created_at.isoformat() if user.created_at else None,
            "last_login_at": (
                user.last_login_at.isoformat() if user.last_login_at else None
            ),
        }
    )


def _deserialize_user(raw: str) -> User | None:
    """Reconstruct a detached User object from cached JSON.

    Args:
        raw: JSON string stored in Cache Redis.

    Returns:
        Detached User instance, or None if the payload is malformed or inactive.
    """
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict) or not payload.get("is_active", True):
            return None
        created_at_raw = payload.get("created_at")
        last_login_raw = payload.get("last_login_at")
        return User(
            id=uuid.UUID(str(payload["id"])),
            email=str(payload["email"]),
            display_name=payload.get("display_name"),
            avatar_url=payload.get("avatar_url"),
            email_verified=bool(payload.get("email_verified", False)),
            is_active=True,
            created_at=(
                datetime.fromisoformat(str(created_at_raw))
                if created_at_raw
                else datetime.now(UTC)
            ),
            last_login_at=(
                datetime.fromisoformat(str(last_login_raw)) if last_login_raw else None
            ),
        )
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None


async def get_cached_user(user_id: uuid.UUID) -> User | None:
    """Fetch a cached active user identity from Cache Redis.

    Args:
        user_id: User UUID to look up.

    Returns:
        Cached detached User entity, or None on cache miss or Redis failure.
    """
    try:
        redis_client = get_cache_redis_client()
        raw = await cast(
            "Awaitable[str | None]", redis_client.get(user_cache_key(user_id))
        )
        if not raw:
            return None
        return _deserialize_user(raw)
    except (RedisError, OSError, RuntimeError) as exc:
        logger.debug("Auth user cache read skipped for %s: %s", user_id, exc)
        return None


async def cache_user(user: User) -> None:
    """Store an active user identity snapshot in Cache Redis for 60 seconds.

    Args:
        user: Active User entity to cache.
    """
    if user.is_active is False:
        return
    try:
        redis_client = get_cache_redis_client()
        await cast(
            "Awaitable[object]",
            redis_client.set(
                user_cache_key(user.id),
                _serialize_user(user),
                ex=AUTH_USER_CACHE_TTL_SECONDS,
            ),
        )
    except (RedisError, OSError, RuntimeError) as exc:
        logger.debug("Auth user cache write skipped for %s: %s", user.id, exc)


async def invalidate_user_auth_cache(user_id: uuid.UUID) -> None:
    """Immediately evict a user's cached auth identity from Cache Redis.

    Args:
        user_id: User UUID whose cached identity should be invalidated.
    """
    try:
        redis_client = get_cache_redis_client()
        await cast("Awaitable[int]", redis_client.delete(user_cache_key(user_id)))
    except (RedisError, OSError, RuntimeError) as exc:
        logger.debug("Auth user cache invalidation skipped for %s: %s", user_id, exc)


async def invalidate_pat_cache(token_hash: str) -> None:
    """Immediately evict a personal access token entry from Cache Redis.

    Args:
        token_hash: SHA-256 hex digest of the revoked personal access token.
    """
    try:
        redis_client = get_cache_redis_client()
        await cast("Awaitable[int]", redis_client.delete(pat_cache_key(token_hash)))
    except (RedisError, OSError, RuntimeError) as exc:
        logger.debug("PAT cache invalidation skipped: %s", exc)


async def _acquire_pat_touch_lease(token_id: uuid.UUID) -> bool | None:
    """Try to acquire the 5-minute throttle lease for updating PAT ``last_used_at``.

    Args:
        token_id: Personal access token UUID.

    Returns:
        True when the lease was acquired, False when throttled within the
        5-minute window, or None when Cache Redis is unavailable.
    """
    try:
        redis_client = get_cache_redis_client()
        acquired = await cast(
            "Awaitable[bool | None]",
            redis_client.set(
                pat_touch_key(token_id),
                "1",
                nx=True,
                ex=PAT_TOUCH_THROTTLE_SECONDS,
            ),
        )
        return bool(acquired)
    except (RedisError, OSError, RuntimeError) as exc:
        logger.debug("PAT touch lease skipped for %s: %s", token_id, exc)
        return None


async def _persist_pat_last_used_async(
    token_id: uuid.UUID, touched_at: datetime
) -> None:
    """Update ``api_tokens.last_used_at`` in a short independent DB transaction.

    Args:
        token_id: Personal access token UUID.
        touched_at: UTC timestamp to record.
    """
    try:
        async with async_session_factory() as session:
            await session.execute(
                update(ApiToken)
                .where(ApiToken.id == token_id)
                .values(last_used_at=touched_at)
            )
            await session.commit()
    except Exception as exc:
        logger.debug("Async PAT last_used_at update skipped for %s: %s", token_id, exc)


def _schedule_pat_last_used_update(token_id: uuid.UUID) -> None:
    """Schedule a fire-and-forget DB update for PAT ``last_used_at``.

    Args:
        token_id: Personal access token UUID.
    """
    task = asyncio.create_task(
        _persist_pat_last_used_async(token_id, datetime.now(UTC))
    )
    _background_touch_tasks.add(task)
    task.add_done_callback(_background_touch_tasks.discard)


def hash_token(raw_token: str) -> str:
    """Hash a plaintext personal access token for storage lookup.

    Args:
        raw_token: Plaintext token presented by a client.

    Returns:
        Lowercase SHA-256 hex digest.
    """
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_token() -> tuple[str, str, str]:
    """Generate a new personal access token.

    Returns:
        Plaintext token, first-eight-character display prefix, and token hash.
    """
    raw_token = f"{TOKEN_PREFIX}{secrets.token_urlsafe(TOKEN_BYTES)}"
    return raw_token, raw_token[:8], hash_token(raw_token)


async def issue_token(
    db: AsyncSession,
    user_id: uuid.UUID,
    name: str,
) -> tuple[ApiToken, str]:
    """Create and persist a personal access token for one user.

    Args:
        db: Active database session.
        user_id: Owner of the issued token.
        name: Human-readable token label.

    Returns:
        The persisted token entity and its one-time plaintext value.
    """
    raw_token, prefix, token_hash = generate_token()
    token = ApiToken(
        id=uuid.uuid4(),
        user_id=user_id,
        name=name,
        token_prefix=prefix,
        token_hash=token_hash,
        created_at=datetime.now(UTC),
    )
    db.add(token)
    await db.flush()
    return token, raw_token


async def list_tokens(db: AsyncSession, user_id: uuid.UUID) -> list[ApiToken]:
    """List active personal access tokens owned by one user.

    Args:
        db: Active database session.
        user_id: Token owner UUID.

    Returns:
        Non-revoked tokens ordered newest first.
    """
    result = await db.execute(
        select(ApiToken)
        .where(ApiToken.user_id == user_id, ApiToken.revoked_at.is_(None))
        .order_by(ApiToken.created_at.desc())
    )
    return list(result.scalars().all())


async def revoke_token_with_hash(
    db: AsyncSession,
    user_id: uuid.UUID,
    token_id: uuid.UUID,
) -> str | None:
    """Revoke a PAT and return its hash for post-commit cache eviction.

    Args:
        db: Active database session.
        user_id: Token owner UUID.
        token_id: Token UUID to revoke.

    Returns:
        Revoked token SHA-256 hash when matched, or None when not found.
    """
    result = await db.execute(
        select(ApiToken).where(
            ApiToken.id == token_id,
            ApiToken.user_id == user_id,
            ApiToken.revoked_at.is_(None),
        )
    )
    token = result.scalar_one_or_none()
    if token is None:
        return None
    token.revoked_at = datetime.now(UTC)
    await invalidate_pat_cache(token.token_hash)
    return token.token_hash


async def revoke_token(
    db: AsyncSession,
    user_id: uuid.UUID,
    token_id: uuid.UUID,
) -> bool:
    """Revoke a personal access token owned by one user.

    Args:
        db: Active database session.
        user_id: Token owner UUID.
        token_id: Token UUID to revoke.

    Returns:
        True when an active token was revoked, False when none matched.
    """
    return (await revoke_token_with_hash(db, user_id, token_id)) is not None


async def authenticate_token(db: AsyncSession, raw_token: str) -> User | None:
    """Resolve the user owning an active personal access token.

    Checks Cache Redis first (``auth:pat:{token_hash}`` -> ``auth:user:{user_id}``,
    TTL 60s) and throttles ``last_used_at`` updates via ``SET NX EX 300``.

    Args:
        db: Active database session.
        raw_token: Plaintext bearer token presented by a client.

    Returns:
        The token owner, or None when the token is unknown, revoked, or its
        owner is inactive.
    """
    if not raw_token.startswith(TOKEN_PREFIX):
        return None

    token_hash = hash_token(raw_token)

    # Fast path: Cache Redis hit for PAT mapping.
    cached_pat_raw: str | None = None
    try:
        redis_client = get_cache_redis_client()
        cached_pat_raw = await cast(
            "Awaitable[str | None]", redis_client.get(pat_cache_key(token_hash))
        )
    except (RedisError, OSError, RuntimeError) as exc:
        logger.debug("PAT cache read skipped: %s", exc)

    if cached_pat_raw:
        try:
            pat_payload = json.loads(cached_pat_raw)
            token_id = uuid.UUID(str(pat_payload["token_id"]))
            user_id = uuid.UUID(str(pat_payload["user_id"]))
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            pat_payload = None
        else:
            cached_user = await get_cached_user(user_id)
            if cached_user is not None:
                if await _acquire_pat_touch_lease(token_id) is True:
                    _schedule_pat_last_used_update(token_id)
                return cached_user

            db_user = await db.get(User, user_id)
            if db_user is None or db_user.is_active is False:
                await invalidate_pat_cache(token_hash)
                return None
            await cache_user(db_user)
            if await _acquire_pat_touch_lease(token_id) is True:
                _schedule_pat_last_used_update(token_id)
            return db_user

    result = await db.execute(
        select(ApiToken).where(
            ApiToken.token_hash == token_hash,
            ApiToken.revoked_at.is_(None),
        )
    )
    token = result.scalar_one_or_none()
    if token is None:
        return None
    user = await db.get(User, token.user_id)
    if user is None or user.is_active is False:
        return None

    try:
        redis_client = get_cache_redis_client()
        await cast(
            "Awaitable[object]",
            redis_client.set(
                pat_cache_key(token_hash),
                json.dumps({"token_id": str(token.id), "user_id": str(user.id)}),
                ex=AUTH_PAT_CACHE_TTL_SECONDS,
            ),
        )
    except (RedisError, OSError, RuntimeError) as exc:
        logger.debug("PAT cache write skipped: %s", exc)
    await cache_user(user)

    lease = await _acquire_pat_touch_lease(token.id)
    if lease is True or lease is None:
        token.last_used_at = datetime.now(UTC)
        await db.flush()
    return user
