## Why

AgentPictureFixer's 100x scaling initiative spans Wave 1 and Wave 2 architectural changes across the API/SSE gateway, PostgreSQL/PgBouncer & presigned storage layer, multi-queue ARQ worker pool, provider circuit breakers, and frontend resilience. Without unified production-grade observability and an automated 100x load & chaos verification harness, scaling regressions remain invisible until production failure:

1. **No golden-signal telemetry across API, DB, and Worker tiers**: The backend currently lacks Prometheus/OpenTelemetry metrics for HTTP latency percentiles, asyncio **EventLoop Lag**, active SSE connections, Redis Pub/Sub physical connection count, 429 rate-limit rejection rate, SQLAlchemy/PgBouncer pool pressure, slow queries, 4-queue ARQ depth/wait time, provider circuit-breaker state transitions, and container RSS / `pyvips` cache memory.
2. **Unverified 100x concurrency and failure-recovery claims**: Critical scaling invariants—such as holding Redis Pub/Sub physical connections `<= 4` under 5,000+ concurrent SSE clients, zero `PoolTimeoutError` and throttled PAT writes (`<= 1` `last_used_at` write per PAT per `300s`) at 2,000+ QPS, strict isolation between `q:batch_item` and interactive `q:io_cloud` (`q:io_cloud` P95 queue wait `< 500ms`), `< 1s` provider circuit-breaker failover, and `< 45s` MTTR after `SIGKILL`/OOM worker loss—cannot be proven by unit tests alone.
3. **No standardized 10x / 50x / 100x release gate**: Release readiness requires tiered SLO thresholds, a reproducible acceptance report template, and an automated pass/fail gate script that blocks promotion when error rate, EventLoop lag, memory stability, or MTTR regress.

This change belongs to **Wave 3** (mergeable independently after Wave 1/2). Its core authoring boundary is `backend/app/core/metrics.py`, `backend/tests/test_metrics.py`, `scripts/loadtest/**`, and `docs/testing/scale-100x-plan.md`, followed by a minimal post-merge runtime wiring step adding `prometheus-client` to `backend/pyproject.toml` and attaching hooks in `main.py`, `database.py`, `worker.py`, and `cloud_provider.py`.

## What Changes

- **Add Core Golden-Signals Metrics Module (`backend/app/core/metrics.py`)**:
  - Define normalized Prometheus/OpenTelemetry-compatible metrics with bounded label cardinality across three planes:
    - **API plane**: HTTP request duration histogram (for P50/P95/P99), HTTP status code counter, asyncio EventLoop lag monitor (ms histogram + gauge), active SSE connections gauge, Redis Pub/Sub physical connections gauge, and HTTP 429 rate-limit rejection counter.
    - **Database plane**: SQLAlchemy pool gauges/counters (`checked_out`, `overflow`, `pool_size`, `PoolTimeoutError` counter), PgBouncer active/waiting client gauges, and slow-query counter.
    - **Worker & Provider plane**: 4 ARQ queue (`q:io_cloud`, `q:local_cv`, `q:batch_item`, `q:control`) depth gauges and enqueue-to-start wait histograms; provider success/failure counters, latency histograms, and circuit-breaker state gauges (`CLOSED`, `OPEN`, `HALF_OPEN`); process RSS memory and `pyvips` cache memory gauges.
  - Provide an ASGI metrics middleware, low-overhead background collectors (EventLoop lag, memory/pyvips, optional PgBouncer/queue poller), and a **secure `/metrics` endpoint** scraped directly over the internal network at `api:8000/metrics` (bypassing public Nginx `location /` SPA fallback) and protected by internal CIDR allowlist or constant-time Bearer token authentication (`401`/`403` on unauthorized public access).
- **Wire Metrics into Core Runtime (Wave 3 Post-Merge Integration)**:
  - Add `prometheus-client` to `backend/pyproject.toml`.
  - Wire `app.core.metrics` into `backend/app/main.py` (ASGI middleware, `/metrics` router, lifespan EventLoop lag/memory collector, `PoolTimeoutError` counter), `backend/app/core/database.py` (SQLAlchemy pool & slow-query listeners), `backend/app/worker.py` (4-queue ARQ depth/wait & worker RSS/`pyvips` telemetry), and `backend/app/providers/cloud_provider.py` (provider request latency/outcome & circuit-breaker state/transition metrics).
- **Add Metrics Unit Test Suite (`backend/tests/test_metrics.py`)**:
  - Verify metric registration, route normalization (anti-cardinality explosion), EventLoop lag measurement accuracy, SQLAlchemy/PgBouncer/ARQ/Provider/RSS/`pyvips` collector helpers, multiprocess-safe registry isolation, and `/metrics` CIDR + Bearer token security boundaries.
- **Add 100x Load Test & Chaos Engineering Suite (`scripts/loadtest/`)**:
  - **Scenario A**: 5,000+ concurrent SSE long-lived connections + rolling-restart reconnect storm validating `<= 4` Redis Pub/Sub physical connections per node, zero Nginx `worker_connections` errors, `<= 15s` graceful drain, and jittered reconnect backoff with no 5x read avalanche.
  - **Scenario B**: 2,000+ QPS mixed read/write/PAT-auth/presigned-upload workload validating zero `PoolTimeoutError`, zero PAT row-lock blocking (`<= 1` `last_used_at` DB write per PAT per `300s`), and API P99 `< 150ms`.
  - **Scenario C**: 50–100 req/s async AI tasks mixed with 20-image Batch jobs validating zero head-of-line blocking from `q:batch_item` onto `q:io_cloud` (`q:io_cloud` P95 queue wait `< 500ms`), plus fault injection verifying `< 1s` circuit-breaker failover to backup provider.
  - **Scenario D**: Chaos `SIGKILL` / OOM kill of workers actively executing `ToolRun` and `BatchJob`, validating 30s lease expiry auto-recovery and user quota release with `MTTR < 45s`.
  - **Automated SLO Gate (`scripts/loadtest/slo_gate.py`)**: Parses k6/Locust JSON summaries and Prometheus snapshots against 10x / 50x / 100x tier thresholds and exits non-zero on any SLO violation.
- **Add 100x Scale Acceptance Plan & Report Template (`docs/testing/scale-100x-plan.md`)**:
  - Document the 10x / 50x / 100x tiered SLO matrix (`error_rate < 0.1%`, `eventloop_lag_p99 < 50ms`, non-monotonic RSS stability, `MTTR < 45s`), internal Prometheus scraping topology (`api:8000/metrics`), execution runbook, chaos safety rules, and standardized sign-off report template.

## Capabilities

### New Capabilities
- `observability-and-loadtest`: Production-grade Prometheus/OpenTelemetry golden-signal telemetry (API, DB/PgBouncer, 4-queue ARQ Worker, Provider circuit breakers, RSS/`pyvips`), internal authenticated `/metrics` exposure (`api:8000/metrics`), 100x load & chaos test suite (Scenarios A–D), and automated 10x/50x/100x SLO gating.

## Impact

- **Contract compatibility**: Does **not** alter `LayerDocument` or `ToolSpec` schemas; instead validates their runtime execution latency, queue isolation, SSE delivery, and lease recovery under 100x load.
- **Exclusive Wave 3 worktree files**:
  - `backend/app/core/metrics.py`
  - `backend/tests/test_metrics.py`
  - `scripts/loadtest/**`
  - `docs/testing/scale-100x-plan.md`
- **Post-merge runtime wiring files (Wave 3 integration phase)**:
  - `backend/pyproject.toml` (add `prometheus-client`)
  - `backend/app/main.py` (ASGI middleware, `/metrics` router, lifespan collectors, `PoolTimeoutError` hook)
  - `backend/app/core/database.py` (SQLAlchemy pool & slow-query event hooks)
  - `backend/app/worker.py` (4-queue ARQ depth/wait & worker memory telemetry)
  - `backend/app/providers/cloud_provider.py` (provider latency/outcome & circuit-breaker state metrics)
