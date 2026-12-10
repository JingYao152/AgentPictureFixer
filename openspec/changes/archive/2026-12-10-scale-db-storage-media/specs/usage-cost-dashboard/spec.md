## MODIFIED Requirements

### Requirement: User-Scoped Usage and Cost Summary API

The system SHALL expose an authenticated `GET /api/usage/summary` endpoint accepting `days` (`7`, `30`, or `90`, default `30`) that aggregates only records owned by the authenticated user. The response MUST include KPI totals, live queue quota utilization, a continuous zero-filled daily time series of length `days`, per-tool and per-source cost/run breakdowns, recent runs, and an explicit pricing disclaimer. All daily, per-tool, and per-source aggregations over the 7/30/90-day window MUST be pushed down to PostgreSQL using `GROUP BY` and `FILTER (WHERE status = ...)` against denormalized `tool_runs` columns, and `recent_runs` MUST be queried separately with `LIMIT 15` selecting only lightweight metadata columns without loading `input_params` or `result_data` JSONB payloads.

#### Scenario: Aggregate user runs across a 7-day window
- **WHEN** an authenticated user with 3 completed runs (2 cloud with recorded trace cost, 1 mock with 0 cost) and 1 failed run calls `GET /api/usage/summary?days=7`
- **THEN** `usage_svc` MUST compute totals, `daily_series`, `by_tool`, and `by_source` via PostgreSQL `GROUP BY` + `FILTER` queries and fetch at most 15 `recent_runs` without selecting `input_params` or `result_data` JSONB columns, returning `window_days=7`, a 7-element `daily_series`, `total_runs=4`, `succeeded_runs=3`, `failed_runs=1`, accurate `total_estimated_cost`, and populated `by_tool` and `by_source` breakdowns.

#### Scenario: Empty account returns zeroed metrics cleanly
- **WHEN** a newly registered user with no runs calls `GET /api/usage/summary?days=30`
- **THEN** the response MUST return `200`, `total_runs=0`, `total_estimated_cost=0.0`, `success_rate=0.0`, and a 30-element zero-filled `daily_series`.

## ADDED Requirements

### Requirement: Redis-Cached Usage Summary with Fail-Open Fallback
`get_user_usage_summary` SHALL acquire the cache Redis client via `getattr(queue_svc, "get_cache_redis_client", queue_svc.get_redis_client)()` and cache serialized `UsageSummaryResponse` payloads under a user- and window-scoped key (`usage:summary:{user_id}:{days}`) with a TTL between 30 and 60 seconds (default 45 seconds). If Redis is unavailable or returns an error, `get_user_usage_summary` MUST fail open and compute the summary directly from PostgreSQL without raising an error to the caller.

#### Scenario: Repeated usage summary requests within TTL hit Redis cache
- **WHEN** `get_user_usage_summary` is called twice within the configured 30–60s TTL for the same `(user_id, days)`
- **THEN** the second call MUST return the cached `UsageSummaryResponse` from Redis without re-executing PostgreSQL aggregation queries.

#### Scenario: Redis outage falls back cleanly to PostgreSQL
- **WHEN** Redis is unreachable during `get_user_usage_summary`
- **THEN** the service MUST log a warning, execute the SQL pushdown queries directly, and return a valid `UsageSummaryResponse`.
