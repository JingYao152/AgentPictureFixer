"""Asynchronous database engine and session management."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import settings
from app.core.metrics import attach_sqlalchemy_metrics

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

DEFAULT_POOL_RECYCLE_SECONDS = 1800
DEFAULT_COMMAND_TIMEOUT_SECONDS = 15.0
DEFAULT_STATEMENT_TIMEOUT_MS = "15000"
DEFAULT_LOCK_TIMEOUT_MS = "5000"
DEFAULT_WORKER_POOL_SIZE = 5
DEFAULT_WORKER_MAX_OVERFLOW = 5


def _parse_bool_env(name: str) -> bool | None:
    """Parse an optional boolean environment variable.

    Args:
        name: Environment variable name.

    Returns:
        Boolean value when set, otherwise None.
    """
    raw = os.getenv(name)
    if raw is None:
        return None
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return None


def _parse_int_env(name: str, default: int) -> int:
    """Parse a positive integer environment variable with fallback.

    Args:
        name: Environment variable name.
        default: Fallback integer value when unset or invalid.

    Returns:
        Parsed integer value or default.
    """
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        parsed = int(raw.strip())
    except ValueError:
        return default
    return parsed if parsed >= 0 else default


def _detect_pgbouncer_from_url(database_url: str) -> bool:
    """Detect PgBouncer mode from URL port (6432) or `?pgbouncer=true` query param.

    Args:
        database_url: SQLAlchemy async database URL.

    Returns:
        True when PgBouncer indicators are present in the URL.
    """
    parts = urlsplit(database_url)
    if parts.port == 6432:
        return True
    return any(
        key.lower() == "pgbouncer" and value.strip().lower() in {"1", "true", "yes"}
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
    )


def _strip_pgbouncer_query_param(database_url: str) -> str:
    """Strip the non-standard `pgbouncer` query parameter before passing to asyncpg.

    Args:
        database_url: SQLAlchemy async database URL.

    Returns:
        Database URL with any `pgbouncer` query parameter removed.
    """
    parts = urlsplit(database_url)
    if not parts.query:
        return database_url
    filtered = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() != "pgbouncer"
    ]
    new_query = urlencode(filtered)
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, new_query, parts.fragment)
    )


def resolve_pgbouncer_mode(
    database_url: str,
    pgbouncer_mode: bool | None = None,
) -> bool:
    """Resolve whether PgBouncer Transaction Pooling mode should be enabled.

    Precedence:
      1. Explicit `pgbouncer_mode` argument.
      2. Optional `settings.db_pgbouncer_mode` attribute (Wave 2 config compatibility).
      3. `DB_PGBOUNCER_MODE` environment variable.
      4. Auto-detection from `database_url` (port 6432 or `?pgbouncer=true`).

    Args:
        database_url: SQLAlchemy database URL.
        pgbouncer_mode: Optional explicit override.

    Returns:
        True if PgBouncer Transaction Pooling mode is active.
    """
    if pgbouncer_mode is not None:
        return pgbouncer_mode

    settings_flag = getattr(settings, "db_pgbouncer_mode", None)
    if isinstance(settings_flag, bool):
        return settings_flag

    env_flag = _parse_bool_env("DB_PGBOUNCER_MODE")
    if env_flag is not None:
        return env_flag

    return _detect_pgbouncer_from_url(database_url)


def build_connect_args(*, pgbouncer_mode: bool) -> dict[str, Any]:
    """Build asyncpg `connect_args` with statement/lock/command timeout guards.

    Args:
        pgbouncer_mode: Whether PgBouncer Transaction Pooling mode is active.

    Returns:
        Dictionary passed as `connect_args` to `create_async_engine`.
    """
    connect_args: dict[str, Any] = {
        "command_timeout": DEFAULT_COMMAND_TIMEOUT_SECONDS,
        "server_settings": {
            "statement_timeout": DEFAULT_STATEMENT_TIMEOUT_MS,
            "lock_timeout": DEFAULT_LOCK_TIMEOUT_MS,
        },
    }
    if pgbouncer_mode:
        connect_args["statement_cache_size"] = 0
    return connect_args


def build_async_engine(
    *,
    role: Literal["api", "worker"] = "api",
    database_url: str | None = None,
    pool_size: int | None = None,
    max_overflow: int | None = None,
    pool_timeout: float | None = None,
    pool_recycle: int = DEFAULT_POOL_RECYCLE_SECONDS,
    pgbouncer_mode: bool | None = None,
) -> AsyncEngine:
    """Construct a configured SQLAlchemy AsyncEngine for API or Worker roles.

    Args:
        role: Process role ("api" or "worker") determining default pool sizing.
        database_url: Optional database URL override
            (defaults to `settings.database_url`).
        pool_size: Optional explicit pool size override.
        max_overflow: Optional explicit max overflow override.
        pool_timeout: Optional explicit acquire timeout override in seconds.
        pool_recycle: Connection recycle interval in seconds (default 1800).
        pgbouncer_mode: Optional explicit PgBouncer Transaction Pooling toggle.

    Returns:
        Configured SQLAlchemy `AsyncEngine` instance.
    """
    resolved_url = database_url or settings.database_url
    resolved_pgbouncer = resolve_pgbouncer_mode(resolved_url, pgbouncer_mode)
    clean_url = _strip_pgbouncer_query_param(resolved_url)

    if role == "worker":
        default_pool_size = getattr(
            settings,
            "db_worker_pool_size",
            _parse_int_env("DB_WORKER_POOL_SIZE", DEFAULT_WORKER_POOL_SIZE),
        )
        default_max_overflow = getattr(
            settings,
            "db_worker_max_overflow",
            _parse_int_env("DB_WORKER_MAX_OVERFLOW", DEFAULT_WORKER_MAX_OVERFLOW),
        )
    else:
        default_pool_size = settings.db_pool_size
        default_max_overflow = settings.db_max_overflow

    resolved_pool_size = default_pool_size if pool_size is None else pool_size
    resolved_max_overflow = (
        default_max_overflow if max_overflow is None else max_overflow
    )
    resolved_pool_timeout = (
        settings.db_pool_timeout if pool_timeout is None else pool_timeout
    )

    connect_args = build_connect_args(pgbouncer_mode=resolved_pgbouncer)

    created_engine = create_async_engine(
        clean_url,
        echo=settings.debug,
        pool_pre_ping=True,
        pool_size=resolved_pool_size,
        max_overflow=resolved_max_overflow,
        pool_timeout=resolved_pool_timeout,
        pool_recycle=pool_recycle,
        connect_args=connect_args,
    )
    attach_sqlalchemy_metrics(
        created_engine,
        pool_name="worker" if role == "worker" else "primary",
    )
    return created_engine


engine: AsyncEngine = build_async_engine(role="api")

async_session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
    engine,
    expire_on_commit=False,
    class_=AsyncSession,
)


async def get_db_session() -> AsyncGenerator[AsyncSession]:
    """Dependency for providing an asynchronous SQLAlchemy database session.

    Yields:
        An active AsyncSession instance managed within transaction context.
    """
    async with async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
