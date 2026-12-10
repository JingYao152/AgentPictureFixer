"""Unit tests for DB engine pooling, PgBouncer guards, and 64-bit advisory locks."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock
import uuid

import pytest

from app.core import database
from app.services import quota_svc


def test_build_async_engine_api_defaults_and_non_pgbouncer_timeouts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """API role configures pool_pre_ping, pool_recycle=1800, and timeout guards."""
    captured: dict[str, Any] = {}

    def _fake_create_async_engine(url: str, **kwargs: object) -> str:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return "fake-engine"

    monkeypatch.delenv("DB_PGBOUNCER_MODE", raising=False)
    monkeypatch.setattr(database, "create_async_engine", _fake_create_async_engine)

    result = database.build_async_engine(
        role="api",
        database_url="postgresql+asyncpg://postgres:postgres@localhost:5432/test_db",
    )

    assert result == "fake-engine"
    kwargs = captured["kwargs"]
    assert kwargs["pool_pre_ping"] is True
    assert kwargs["pool_recycle"] == 1800
    assert kwargs["pool_size"] == database.settings.db_pool_size
    assert kwargs["max_overflow"] == database.settings.db_max_overflow
    assert kwargs["pool_timeout"] == database.settings.db_pool_timeout
    assert kwargs["connect_args"] == {
        "command_timeout": 15.0,
        "server_settings": {
            "statement_timeout": "15000",
            "lock_timeout": "5000",
        },
    }


def test_build_async_engine_pgbouncer_env_toggle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DB_PGBOUNCER_MODE=true disables asyncpg statement cache."""
    captured: dict[str, Any] = {}

    def _fake_create_async_engine(url: str, **kwargs: object) -> str:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return "fake-engine"

    monkeypatch.setenv("DB_PGBOUNCER_MODE", "true")
    monkeypatch.setattr(database, "create_async_engine", _fake_create_async_engine)

    database.build_async_engine(
        role="api",
        database_url="postgresql+asyncpg://postgres:postgres@localhost:5432/test_db",
    )

    assert captured["kwargs"]["connect_args"] == {
        "statement_cache_size": 0,
        "command_timeout": 15.0,
        "server_settings": {
            "statement_timeout": "15000",
            "lock_timeout": "5000",
        },
    }


def test_build_async_engine_pgbouncer_url_auto_detection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Port 6432 or ?pgbouncer=true automatically enables PgBouncer mode."""
    monkeypatch.delenv("DB_PGBOUNCER_MODE", raising=False)

    assert (
        database.resolve_pgbouncer_mode(
            "postgresql+asyncpg://postgres:postgres@pgbouncer:6432/app"
        )
        is True
    )
    assert (
        database.resolve_pgbouncer_mode(
            "postgresql+asyncpg://postgres:postgres@db:5432/app?pgbouncer=true"
        )
        is True
    )
    assert (
        database.resolve_pgbouncer_mode(
            "postgresql+asyncpg://postgres:postgres@db:5432/app?pgbouncer=true",
            pgbouncer_mode=False,
        )
        is False
    )

    captured: dict[str, Any] = {}

    def _fake_create_async_engine(url: str, **kwargs: object) -> str:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return "fake-pgbouncer-engine"

    monkeypatch.setattr(database, "create_async_engine", _fake_create_async_engine)
    database.build_async_engine(
        role="api",
        database_url=(
            "postgresql+asyncpg://postgres:postgres@db:5432/app"
            "?pgbouncer=true&ssl=require"
        ),
    )
    assert (
        captured["url"]
        == "postgresql+asyncpg://postgres:postgres@db:5432/app?ssl=require"
    )
    assert captured["kwargs"]["connect_args"]["statement_cache_size"] == 0


def test_build_async_engine_worker_role_pool_sizing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Worker role uses smaller default pool sizing and honors env overrides."""
    captured: dict[str, Any] = {}

    def _fake_create_async_engine(url: str, **kwargs: object) -> str:
        captured["kwargs"] = kwargs
        return "fake-worker-engine"

    monkeypatch.delenv("DB_WORKER_POOL_SIZE", raising=False)
    monkeypatch.delenv("DB_WORKER_MAX_OVERFLOW", raising=False)
    monkeypatch.setattr(database, "create_async_engine", _fake_create_async_engine)

    database.build_async_engine(
        role="worker",
        database_url="postgresql+asyncpg://postgres:postgres@localhost:5432/test_db",
    )
    assert captured["kwargs"]["pool_size"] == 5
    assert captured["kwargs"]["max_overflow"] == 5
    assert captured["kwargs"]["pool_recycle"] == 1800

    monkeypatch.setenv("DB_WORKER_POOL_SIZE", "3")
    monkeypatch.setenv("DB_WORKER_MAX_OVERFLOW", "4")
    database.build_async_engine(
        role="worker",
        database_url="postgresql+asyncpg://postgres:postgres@localhost:5432/test_db",
    )
    assert captured["kwargs"]["pool_size"] == 3
    assert captured["kwargs"]["max_overflow"] == 4


def test_advisory_lock_keys_are_64bit_and_domain_separated() -> None:
    """Session, user, and batch advisory locks are signed int64 and domain-separated."""
    shared_uuid = uuid.uuid4()
    session_key = quota_svc._session_lock_key(shared_uuid)
    user_key = quota_svc._advisory_key(shared_uuid)
    batch_key = quota_svc._batch_lock_key(shared_uuid)

    min_int64 = -(2**63)
    max_int64 = 2**63 - 1
    for key in (session_key, user_key, batch_key):
        assert isinstance(key, int)
        assert min_int64 <= key <= max_int64

    assert len({session_key, user_key, batch_key}) == 3


def test_advisory_lock_keys_no_32bit_prefix_collision() -> None:
    """Two UUIDs sharing identical first 8 bytes still produce distinct blake2b keys."""
    prefix = b"\x12\x34\x56\x78\x9a\xbc\xde\xf0"
    u1 = uuid.UUID(bytes=prefix + b"\x00" * 7 + b"\x01")
    u2 = uuid.UUID(bytes=prefix + b"\x00" * 7 + b"\x02")

    assert quota_svc._session_lock_key(u1) != quota_svc._session_lock_key(u2)
    assert quota_svc._advisory_key(u1) != quota_svc._advisory_key(u2)


@pytest.mark.asyncio
async def test_ensure_session_execution_slot_uses_single_arg_xact_lock() -> None:
    """ensure_session_execution_slot calls single-arg pg_advisory_xact_lock(int64)."""
    executed_sql: list[str] = []
    empty_result = MagicMock()
    empty_result.first.return_value = None

    def _fake_execute(stmt: object) -> MagicMock:
        executed_sql.append(str(stmt))
        return empty_result

    db = MagicMock()
    db.execute = AsyncMock(side_effect=_fake_execute)

    session_id = uuid.uuid4()
    await quota_svc.ensure_session_execution_slot(db, session_id)

    assert len(executed_sql) == 2
    lock_sql = executed_sql[0]
    assert "pg_advisory_xact_lock(" in lock_sql
    assert "pg_advisory_lock(" not in lock_sql
    # Single-argument lock should have no comma inside pg_advisory_xact_lock(...)
    inside = lock_sql.split("pg_advisory_xact_lock(", 1)[1].split(")", 1)[0]
    assert "," not in inside


def test_migration_0016_uses_autocommit_concurrent_indexes() -> None:
    """Migration 0016 defines all 6 concurrent index groups and symmetric downgrade."""
    migration_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0016_scale_indexes_and_tool_run_denorm.py"
    )
    source = migration_path.read_text(encoding="utf-8")
    assert 'down_revision: str | None = "0015_brand_kit_and_batch_logo"' in source
    assert source.count("op.get_context().autocommit_block()") == 2
    for expected in (
        "ix_edit_sessions_user_updated_desc",
        "ix_tool_runs_session_active_created",
        "ix_tool_runs_user_created_desc",
        "ix_execution_plans_session_created_id_desc",
        "ix_batch_jobs_user_created_desc",
        "ix_batch_jobs_user_active",
        "uq_batch_job_items_job_item_index",
        "ix_revisions_session_id",
        "trg_tool_runs_sync_denorm",
    ):
        assert expected in source
