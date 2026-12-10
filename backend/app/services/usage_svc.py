"""Read-only user-scoped usage, quota, and estimated cost aggregation service."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import logging
import os
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select

from app.core.config import settings
from app.models.asset import Asset
from app.models.batch_job import BatchJob
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.schemas.usage import (
    DailyUsagePoint,
    QuotaUsageView,
    RecentRunItem,
    SourceUsageBreakdown,
    ToolUsageBreakdown,
    UsageSummaryResponse,
    UsageTotals,
)
from app.services import queue_svc

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

_USAGE_CACHE_TTL_SECONDS = 45
_USAGE_CACHE_TTL_MIN_SECONDS = 30
_USAGE_CACHE_TTL_MAX_SECONDS = 60


def _resolve_usage_cache_ttl() -> int:
    """Resolve the usage summary cache TTL in seconds, clamped to [30, 60].

    Precedence: ``settings.usage_cache_ttl_seconds`` (when present and not None),
    then ``USAGE_CACHE_TTL_SECONDS`` environment variable, defaulting to 45.

    Returns:
        Cache TTL in seconds clamped to ``[30, 60]``.
    """
    raw: object = getattr(settings, "usage_cache_ttl_seconds", None)
    if raw is None:
        raw = os.getenv("USAGE_CACHE_TTL_SECONDS", str(_USAGE_CACHE_TTL_SECONDS))
    try:
        parsed = int(str(raw).strip())
    except (TypeError, ValueError):
        parsed = _USAGE_CACHE_TTL_SECONDS
    return max(_USAGE_CACHE_TTL_MIN_SECONDS, min(_USAGE_CACHE_TTL_MAX_SECONDS, parsed))


def _usage_cache_key(user_id: uuid.UUID, days: int) -> str:
    """Build the Redis cache key for a user's usage summary window.

    Args:
        user_id: Authenticated owner UUID.
        days: Lookback window in calendar days.

    Returns:
        Namespaced Redis key string.
    """
    return f"usage:summary:{user_id}:{days}"


async def _read_cached_summary(cache_key: str) -> UsageSummaryResponse | None:
    """Attempt a fail-open read of a cached UsageSummaryResponse from Redis.

    Args:
        cache_key: Redis key to look up.

    Returns:
        Parsed UsageSummaryResponse on hit, or None on miss or Redis error.
    """
    try:
        redis = queue_svc.get_cache_redis_client()
        cached = await redis.get(cache_key)
        if not cached:
            return None
        if isinstance(cached, bytes):
            cached = cached.decode("utf-8")
        return UsageSummaryResponse.model_validate_json(str(cached))
    except Exception:
        logger.warning(
            "usage_summary_cache_read_failed",
            extra={"cache_key": cache_key},
            exc_info=True,
        )
        return None


async def _write_cached_summary(
    cache_key: str,
    summary: UsageSummaryResponse,
) -> None:
    """Attempt a fail-open write of a UsageSummaryResponse to Redis.

    Args:
        cache_key: Redis key to populate.
        summary: Computed summary response to cache.
    """
    try:
        redis = queue_svc.get_cache_redis_client()
        await redis.set(
            cache_key,
            summary.model_dump_json(),
            ex=_resolve_usage_cache_ttl(),
        )
    except Exception:
        logger.warning(
            "usage_summary_cache_write_failed",
            extra={"cache_key": cache_key},
            exc_info=True,
        )


def _normalize_day_key(value: object) -> str:
    """Normalize a SQL date_trunc/date/str bucket value to ISO YYYY-MM-DD.

    Args:
        value: Raw day bucket returned by SQL aggregation.

    Returns:
        ISO calendar date string.
    """
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)[:10]


def _extract_run_metrics(
    run: ToolRun,
) -> tuple[float, int | None, str]:
    """Extract estimated cost, duration_ms, and provider source from a ToolRun.

    Args:
        run: Persisted ToolRun row.

    Returns:
        Tuple of `(estimated_cost, duration_ms, source_label)`.
    """
    result_data: dict[str, Any] = run.result_data or {}
    trace = result_data.get("trace")
    trace_dict: dict[str, Any] = trace if isinstance(trace, dict) else {}

    raw_cost = trace_dict.get("cost")
    if raw_cost is None:
        raw_cost = result_data.get("cost")
    cost = float(raw_cost) if isinstance(raw_cost, int | float) else 0.0

    raw_duration = trace_dict.get("duration_ms")
    duration_ms: int | None
    if isinstance(raw_duration, int):
        duration_ms = max(0, raw_duration)
    elif run.started_at is not None and run.finished_at is not None:
        duration_ms = max(
            0, int((run.finished_at - run.started_at).total_seconds() * 1000)
        )
    else:
        duration_ms = None

    raw_source = trace_dict.get("source") or result_data.get("source")
    source = str(raw_source).strip() if raw_source else "unknown"
    return max(0.0, cost), duration_ms, source


async def get_user_usage_summary(
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    days: int = 30,
) -> UsageSummaryResponse:
    """Aggregate usage, cost, storage, and live quota metrics for one user.

    Pushes daily, per-tool, and per-source aggregations to SQL ``GROUP BY`` +
    ``FILTER`` queries over the denormalized ``tool_runs`` columns, queries only
    the 15 most recent lightweight run metadata rows without JSONB payloads, and
    caches the serialized response in Redis for 45 seconds (fail-open).

    Args:
        db: Active database session.
        user_id: Authenticated owner UUID.
        days: Lookback window in calendar days (`7`, `30`, or `90`).

    Returns:
        Complete `UsageSummaryResponse` with zero-filled daily time series.
    """
    cache_key = _usage_cache_key(user_id, days)
    cached = await _read_cached_summary(cache_key)
    if cached is not None:
        return cached

    now = datetime.now(UTC)
    today = now.date()
    start_date = today - timedelta(days=days - 1)
    window_start = datetime(
        start_date.year, start_date.month, start_date.day, tzinfo=UTC
    )

    # 1. SQL pushdown: daily series aggregation
    day_expr = func.date_trunc("day", func.timezone("UTC", ToolRun.created_at)).label(
        "day"
    )
    daily_rows = (
        await db.execute(
            select(
                day_expr,
                func.count(ToolRun.id),
                func.count(ToolRun.id).filter(ToolRun.status == "succeeded"),
                func.count(ToolRun.id).filter(ToolRun.status == "failed"),
                func.coalesce(func.sum(ToolRun.estimated_cost), 0.0),
            )
            .where(
                ToolRun.user_id == user_id,
                ToolRun.created_at >= window_start,
            )
            .group_by(day_expr)
        )
    ).all()

    # 2. SQL pushdown: per-tool aggregation + duration sums/counts for totals
    tool_rows = (
        await db.execute(
            select(
                ToolRun.tool_name,
                func.count(ToolRun.id),
                func.count(ToolRun.id).filter(ToolRun.status == "succeeded"),
                func.count(ToolRun.id).filter(ToolRun.status == "failed"),
                func.coalesce(func.sum(ToolRun.estimated_cost), 0.0),
                func.coalesce(func.sum(ToolRun.duration_ms), 0),
                func.count(ToolRun.duration_ms),
            )
            .where(
                ToolRun.user_id == user_id,
                ToolRun.created_at >= window_start,
            )
            .group_by(ToolRun.tool_name)
        )
    ).all()

    # 3. SQL pushdown: per-source aggregation
    source_expr = func.coalesce(
        func.nullif(func.btrim(ToolRun.provider_source), ""), "unknown"
    ).label("source")
    source_rows = (
        await db.execute(
            select(
                source_expr,
                func.count(ToolRun.id),
                func.coalesce(func.sum(ToolRun.estimated_cost), 0.0),
            )
            .where(
                ToolRun.user_id == user_id,
                ToolRun.created_at >= window_start,
            )
            .group_by(source_expr)
        )
    ).all()

    # 4. Recent 15 runs (explicit lightweight column projection; no JSONB)
    recent_rows = (
        await db.execute(
            select(
                ToolRun.id,
                ToolRun.session_id,
                ToolRun.tool_name,
                ToolRun.status,
                ToolRun.provider_source,
                ToolRun.estimated_cost,
                ToolRun.duration_ms,
                ToolRun.created_at,
            )
            .where(
                ToolRun.user_id == user_id,
                ToolRun.created_at >= window_start,
            )
            .order_by(ToolRun.created_at.desc())
            .limit(15)
        )
    ).all()

    # 5. Live queue quota counts via single FILTER query
    quota_row = (
        await db.execute(
            select(
                func.count(ToolRun.id).filter(ToolRun.status == "queued"),
                func.count(ToolRun.id).filter(ToolRun.status == "running"),
            ).where(
                ToolRun.user_id == user_id,
                ToolRun.status.in_(("queued", "running")),
            )
        )
    ).one()
    queued_count = int(quota_row[0] or 0)
    running_count = int(quota_row[1] or 0)

    # 6. Session, asset, storage, and batch footprint
    total_sessions = (
        await db.scalar(
            select(func.count(EditSession.id)).where(EditSession.user_id == user_id)
        )
        or 0
    )
    asset_row = (
        await db.execute(
            select(
                func.count(Asset.id),
                func.coalesce(func.sum(Asset.file_size), 0),
            ).where(Asset.user_id == user_id)
        )
    ).one()
    asset_count = int(asset_row[0] or 0)
    storage_bytes = int(asset_row[1] or 0)

    batch_row = (
        await db.execute(
            select(
                func.count(BatchJob.id),
                func.coalesce(func.sum(BatchJob.completed_items), 0),
            ).where(
                BatchJob.user_id == user_id,
                BatchJob.created_at >= window_start,
            )
        )
    ).one()
    total_batch_jobs = int(batch_row[0] or 0)
    total_batch_items_processed = int(batch_row[1] or 0)

    # 7. Zero-fill daily series and assemble breakdowns
    daily_buckets: dict[str, dict[str, float | int]] = {}
    for offset in range(days):
        day_str = (start_date + timedelta(days=offset)).isoformat()
        daily_buckets[day_str] = {
            "run_count": 0,
            "succeeded_count": 0,
            "failed_count": 0,
            "estimated_cost": 0.0,
        }

    for row in daily_rows:
        day_key = _normalize_day_key(row[0])
        if day_key in daily_buckets:
            bucket = daily_buckets[day_key]
            bucket["run_count"] = int(row[1] or 0)
            bucket["succeeded_count"] = int(row[2] or 0)
            bucket["failed_count"] = int(row[3] or 0)
            bucket["estimated_cost"] = max(0.0, float(row[4] or 0.0))

    total_runs = 0
    succeeded_runs = 0
    failed_runs = 0
    total_cost = 0.0
    total_duration_sum = 0
    total_duration_count = 0
    by_tool_items: list[ToolUsageBreakdown] = []

    for row in tool_rows:
        tool_name = str(row[0])
        run_count = int(row[1] or 0)
        succ_count = int(row[2] or 0)
        fail_count = int(row[3] or 0)
        cost = max(0.0, float(row[4] or 0.0))
        dur_sum = int(row[5] or 0)
        dur_count = int(row[6] or 0)

        total_runs += run_count
        succeeded_runs += succ_count
        failed_runs += fail_count
        total_cost += cost
        total_duration_sum += dur_sum
        total_duration_count += dur_count

        by_tool_items.append(
            ToolUsageBreakdown(
                tool_name=tool_name,
                run_count=run_count,
                succeeded_count=succ_count,
                failed_count=fail_count,
                estimated_cost=round(cost, 6),
                avg_duration_ms=(round(dur_sum / dur_count) if dur_count > 0 else None),
            )
        )

    by_tool = sorted(
        by_tool_items,
        key=lambda item: (-item.estimated_cost, -item.run_count, item.tool_name),
    )

    by_source = sorted(
        [
            SourceUsageBreakdown(
                source=str(row[0] or "unknown").strip() or "unknown",
                run_count=int(row[1] or 0),
                estimated_cost=round(max(0.0, float(row[2] or 0.0)), 6),
            )
            for row in source_rows
        ],
        key=lambda item: (-item.estimated_cost, -item.run_count, item.source),
    )

    recent_runs = [
        RecentRunItem(
            tool_run_id=row[0],
            session_id=row[1],
            tool_name=str(row[2]),
            status=str(row[3]),
            source=(
                str(row[4]).strip()
                if row[4] and str(row[4]).strip() != "unknown"
                else None
            ),
            estimated_cost=round(max(0.0, float(row[5] or 0.0)), 6),
            duration_ms=(int(dur) if (dur := row[6]) is not None else None),
            created_at=row[7],
        )
        for row in recent_rows
    ]

    terminal_count = succeeded_runs + failed_runs
    success_rate = (
        round(succeeded_runs / terminal_count, 4) if terminal_count > 0 else 0.0
    )
    avg_duration_ms = (
        round(total_duration_sum / total_duration_count)
        if total_duration_count > 0
        else None
    )

    max_queued = max(1, settings.user_max_queued_runs)
    quota = QuotaUsageView(
        active_queued_runs=queued_count,
        active_running_runs=running_count,
        max_queued_runs=max_queued,
        utilization_ratio=round(queued_count / max_queued, 4),
    )

    daily_series = [
        DailyUsagePoint(
            date=day_str,
            run_count=int(vals["run_count"]),
            succeeded_count=int(vals["succeeded_count"]),
            failed_count=int(vals["failed_count"]),
            estimated_cost=round(float(vals["estimated_cost"]), 6),
        )
        for day_str, vals in daily_buckets.items()
    ]

    response = UsageSummaryResponse(
        window_days=days,
        totals=UsageTotals(
            total_runs=total_runs,
            succeeded_runs=succeeded_runs,
            failed_runs=failed_runs,
            success_rate=success_rate,
            total_estimated_cost=round(total_cost, 6),
            avg_duration_ms=avg_duration_ms,
            total_sessions=int(total_sessions),
            total_batch_jobs=total_batch_jobs,
            total_batch_items_processed=total_batch_items_processed,
            asset_count=asset_count,
            storage_bytes=storage_bytes,
        ),
        quota=quota,
        daily_series=daily_series,
        by_tool=by_tool,
        by_source=by_source,
        recent_runs=recent_runs,
    )
    await _write_cached_summary(cache_key, response)
    return response
