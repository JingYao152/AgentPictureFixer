"""Unit tests for the user-scoped usage and estimated cost dashboard API."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock
import uuid

from fastapi import status
import httpx
import pytest

from app.api.auth import get_current_user
from app.core.database import get_db_session
from app.main import app
from app.models.tool_run import ToolRun
from app.models.user import User
from app.services import queue_svc, usage_svc


def _make_user() -> User:
    return User(
        id=uuid.uuid4(),
        email="usage-test@example.test",
        password_hash="hash",
        created_at=datetime.now(UTC),
    )


def _mock_usage_db(
    runs: list[ToolRun],
    *,
    queued: int = 0,
    running: int = 0,
    sessions: int = 0,
    assets: tuple[int, int] = (0, 0),
    batches: tuple[int, int] = (0, 0),
) -> MagicMock:
    """Build an AsyncSession mock returning SQL-pushdown aggregation rows.

    Returns:
        Configured MagicMock session.
    """
    daily_map: dict[str, list[Any]] = {}
    tool_map: dict[str, list[Any]] = defaultdict(lambda: [0, 0, 0, 0.0, 0, 0])
    source_map: dict[str, list[Any]] = defaultdict(lambda: [0, 0.0])

    for run in runs:
        cost, dur_ms, source = usage_svc._extract_run_metrics(run)
        day_dt = run.created_at.astimezone(UTC).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        day_key = day_dt.date().isoformat()
        if day_key not in daily_map:
            daily_map[day_key] = [day_dt, 0, 0, 0, 0.0]
        daily_map[day_key][1] += 1
        if run.status == "succeeded":
            daily_map[day_key][2] += 1
        elif run.status == "failed":
            daily_map[day_key][3] += 1
        daily_map[day_key][4] += cost

        t = tool_map[run.tool_name]
        t[0] += 1
        if run.status == "succeeded":
            t[1] += 1
        elif run.status == "failed":
            t[2] += 1
        t[3] += cost
        if dur_ms is not None:
            t[4] += dur_ms
            t[5] += 1

        s = source_map[source]
        s[0] += 1
        s[1] += cost

    daily_result = MagicMock()
    daily_result.all.return_value = [tuple(v) for v in daily_map.values()]

    tool_result = MagicMock()
    tool_result.all.return_value = [(k, *v) for k, v in tool_map.items()]

    source_result = MagicMock()
    source_result.all.return_value = [(k, *v) for k, v in source_map.items()]

    recent_rows = []
    for run in sorted(runs, key=lambda r: r.created_at, reverse=True)[:15]:
        cost, dur_ms, source = usage_svc._extract_run_metrics(run)
        recent_rows.append(
            (
                run.id,
                run.session_id,
                run.tool_name,
                run.status,
                source,
                cost,
                dur_ms,
                run.created_at,
            )
        )
    recent_result = MagicMock()
    recent_result.all.return_value = recent_rows

    quota_result = MagicMock()
    quota_result.one.return_value = (queued, running)

    assets_result = MagicMock()
    assets_result.one.return_value = assets

    batches_result = MagicMock()
    batches_result.one.return_value = batches

    db = MagicMock()
    db.execute = AsyncMock(
        side_effect=[
            daily_result,
            tool_result,
            source_result,
            recent_result,
            quota_result,
            assets_result,
            batches_result,
        ]
    )
    db.scalar = AsyncMock(side_effect=[sessions])
    return db


@pytest.mark.asyncio
async def test_usage_summary_aggregates_runs_costs_and_daily_series(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Usage summary computes totals, breakdowns, quota, and continuous 7-day series."""
    fake_redis = AsyncMock()
    fake_redis.get.return_value = None
    monkeypatch.setattr(queue_svc, "get_cache_redis_client", lambda: fake_redis)

    user = _make_user()
    now = datetime.now(UTC)
    sess_id = uuid.uuid4()
    runs = [
        ToolRun(
            id=uuid.uuid4(),
            session_id=sess_id,
            tool_name="generate_image",
            status="succeeded",
            result_data={
                "trace": {
                    "cost": 0.04,
                    "duration_ms": 1200,
                    "source": "cloud",
                }
            },
            created_at=now,
        ),
        ToolRun(
            id=uuid.uuid4(),
            session_id=sess_id,
            tool_name="remove_background",
            status="succeeded",
            result_data={
                "trace": {
                    "cost": 0.015,
                    "duration_ms": 600,
                    "source": "cloud",
                }
            },
            created_at=now - timedelta(days=1),
        ),
        ToolRun(
            id=uuid.uuid4(),
            session_id=sess_id,
            tool_name="upscale",
            status="succeeded",
            result_data={"trace": {"cost": 0.0, "duration_ms": 300, "source": "mock"}},
            created_at=now - timedelta(days=1),
        ),
        ToolRun(
            id=uuid.uuid4(),
            session_id=sess_id,
            tool_name="generate_image",
            status="failed",
            result_data={
                "trace": {"cost": 0.01, "duration_ms": 900, "source": "cloud"}
            },
            created_at=now - timedelta(days=2),
        ),
    ]

    mock_db = _mock_usage_db(
        runs,
        queued=1,
        running=1,
        sessions=5,
        assets=(12, 4_194_304),
        batches=(2, 9),
    )

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            res = await client.get("/api/usage/summary", params={"days": 7})
        assert res.status_code == status.HTTP_200_OK
        body = res.json()
        assert body["window_days"] == 7
        assert body["currency"] == "USD"
        assert len(body["daily_series"]) == 7

        totals = body["totals"]
        assert totals["total_runs"] == 4
        assert totals["succeeded_runs"] == 3
        assert totals["failed_runs"] == 1
        assert totals["success_rate"] == pytest.approx(0.75)
        assert totals["total_estimated_cost"] == pytest.approx(0.065)
        assert totals["avg_duration_ms"] == 750
        assert totals["total_sessions"] == 5
        assert totals["asset_count"] == 12
        assert totals["storage_bytes"] == 4_194_304
        assert totals["total_batch_jobs"] == 2
        assert totals["total_batch_items_processed"] == 9

        assert body["quota"]["active_queued_runs"] == 1
        assert body["quota"]["active_running_runs"] == 1
        assert body["by_tool"][0]["tool_name"] == "generate_image"
        assert body["by_tool"][0]["estimated_cost"] == pytest.approx(0.05)
        assert body["by_source"][0]["source"] == "cloud"
        assert len(body["recent_runs"]) == 4

        # Verify SQL queries never select JSONB columns
        executed_sql = [str(call.args[0]) for call in mock_db.execute.call_args_list]
        assert all("result_data" not in sql for sql in executed_sql)
        assert all("input_params" not in sql for sql in executed_sql)
        # Verify cache write was performed with expected key and TTL
        fake_redis.set.assert_awaited_once()
        cache_key = fake_redis.set.call_args.args[0]
        assert cache_key == f"usage:summary:{user.id}:7"
        assert 30 <= fake_redis.set.call_args.kwargs["ex"] <= 60
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_usage_summary_empty_account_returns_zeroed_series(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Accounts with zero activity return clean zeroed metrics and 30 daily points."""
    fake_redis = AsyncMock()
    fake_redis.get.return_value = None
    monkeypatch.setattr(queue_svc, "get_cache_redis_client", lambda: fake_redis)

    user = _make_user()
    mock_db = _mock_usage_db([])

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            res = await client.get("/api/usage/summary")
        assert res.status_code == status.HTTP_200_OK
        body = res.json()
        assert body["window_days"] == 30
        assert len(body["daily_series"]) == 30
        assert body["totals"]["total_runs"] == 0
        assert body["totals"]["total_estimated_cost"] == pytest.approx(0.0)
        assert body["totals"]["success_rate"] == pytest.approx(0.0)
        assert body["by_tool"] == []
        assert body["by_source"] == []
        assert body["recent_runs"] == []
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_usage_summary_redis_cache_hit_and_fail_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cache hit bypasses DB; Redis failure degrades gracefully to SQL queries."""
    user = _make_user()
    mock_db = _mock_usage_db([], sessions=3)

    # First call populates cache; second call hits cache without touching DB
    store: dict[str, str] = {}

    class _FakeRedis:
        async def get(self, key: str) -> str | None:
            return store.get(key)

        async def set(self, key: str, value: str, *, ex: int = 45) -> None:
            assert 30 <= ex <= 60
            store[key] = value

    monkeypatch.setattr(queue_svc, "get_cache_redis_client", _FakeRedis)

    first = await usage_svc.get_user_usage_summary(mock_db, user.id, days=7)
    assert first.totals.total_sessions == 3
    assert mock_db.execute.await_count == 7

    second = await usage_svc.get_user_usage_summary(mock_db, user.id, days=7)
    assert second == first
    assert mock_db.execute.await_count == 7  # zero additional DB queries

    # Redis outage must fail open and still compute from DB
    broken_redis = AsyncMock()
    broken_redis.get.side_effect = RuntimeError("redis down")
    broken_redis.set.side_effect = RuntimeError("redis down")
    monkeypatch.setattr(queue_svc, "get_cache_redis_client", lambda: broken_redis)

    fresh_db = _mock_usage_db([], sessions=9)
    third = await usage_svc.get_user_usage_summary(fresh_db, user.id, days=7)
    assert third.totals.total_sessions == 9
    assert fresh_db.execute.await_count == 7


def test_usage_cache_ttl_resolution_and_clamping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Usage cache TTL honors settings -> env -> default 45 and clamps to [30, 60]."""
    from types import SimpleNamespace

    monkeypatch.delenv("USAGE_CACHE_TTL_SECONDS", raising=False)
    monkeypatch.setattr(usage_svc, "settings", SimpleNamespace())
    assert usage_svc._resolve_usage_cache_ttl() == 45

    monkeypatch.setenv("USAGE_CACHE_TTL_SECONDS", "10")
    assert usage_svc._resolve_usage_cache_ttl() == 30

    monkeypatch.setenv("USAGE_CACHE_TTL_SECONDS", "120")
    assert usage_svc._resolve_usage_cache_ttl() == 60

    monkeypatch.setenv("USAGE_CACHE_TTL_SECONDS", "52")
    assert usage_svc._resolve_usage_cache_ttl() == 52

    monkeypatch.setenv("USAGE_CACHE_TTL_SECONDS", "not-a-number")
    assert usage_svc._resolve_usage_cache_ttl() == 45

    monkeypatch.setenv("USAGE_CACHE_TTL_SECONDS", "55")
    monkeypatch.setattr(
        usage_svc, "settings", SimpleNamespace(usage_cache_ttl_seconds=35)
    )
    assert usage_svc._resolve_usage_cache_ttl() == 35

    monkeypatch.setattr(
        usage_svc, "settings", SimpleNamespace(usage_cache_ttl_seconds=5)
    )
    assert usage_svc._resolve_usage_cache_ttl() == 30

    monkeypatch.setattr(
        usage_svc, "settings", SimpleNamespace(usage_cache_ttl_seconds=999)
    )
    assert usage_svc._resolve_usage_cache_ttl() == 60


@pytest.mark.asyncio
async def test_usage_summary_by_source_sql_normalizes_blank_strings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """by_source SQL groups empty/whitespace provider_source values into 'unknown'."""
    from sqlalchemy.dialects import postgresql

    fake_redis = AsyncMock()
    fake_redis.get.return_value = None
    monkeypatch.setattr(queue_svc, "get_cache_redis_client", lambda: fake_redis)

    user = _make_user()
    mock_db = _mock_usage_db([])
    await usage_svc.get_user_usage_summary(mock_db, user.id, days=7)

    source_stmt = mock_db.execute.call_args_list[2].args[0]
    compiled_sql = str(
        source_stmt.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )
    assert (
        "coalesce(nullif(btrim(tool_runs.provider_source), ''), 'unknown')"
        in compiled_sql.lower()
    )
