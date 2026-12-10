## Context

AgentPictureFixer runs a hybrid execution architecture (FastAPI + Uvicorn, SQLAlchemy 2.0 `asyncpg` + PgBouncer, Redis 7 + 4-queue ARQ workers, pluggable Vision Providers, and `pyvips` media processing). Wave 1 and Wave 2 introduce SSE Pub/Sub multiplexing, connection pool / PAT lock hardening, presigned object-storage uploads, 4-queue ARQ isolation (`q:io_cloud`, `q:local_cv`, `q:batch_item`, `q:control`), provider circuit breakers, and 30s worker lease recovery.

Wave 3 (`scale-observability-loadtest`) delivers the observability instrumentation library, secure `/metrics` exposition, 100x load/chaos test harness, and automated SLO gate—authored cleanly inside its exclusive worktree paths (`backend/app/core/metrics.py`, `backend/tests/test_metrics.py`, `scripts/loadtest/**`, `docs/testing/scale-100x-plan.md`), then wired into the runtime during Wave 3 merge (`backend/pyproject.toml`, `main.py`, `database.py`, `worker.py`, `cloud_provider.py`).

## Goals / Non-Goals

### Goals
- Expose low-overhead (< 1% CPU, zero blocking I/O on the request hot path) Prometheus metrics following OpenTelemetry semantic conventions across API, DB/PgBouncer, ARQ Worker, Provider, and Memory planes.
- Prevent high-cardinality label explosions by normalizing FastAPI route templates and bounding status/error/queue/provider label values.
- Expose `/metrics` for direct internal Prometheus scraping at `http://api:8000/metrics` (bypassing public Nginx `location /` SPA fallback) and protect it fail-closed via internal CIDR allowlist OR constant-time Bearer token.
- Provide reproducible, parameterized load & chaos scripts for Scenarios A, B, C, and D with dry-run/smoke modes for CI and full-scale modes for staging 10x / 50x / 100x sign-off.
- Enforce machine-checkable SLO gates across 10x / 50x / 100x tiers via `scripts/loadtest/slo_gate.py` and document the full acceptance template in `docs/testing/scale-100x-plan.md`.

### Non-Goals
- Deploying external Prometheus, Grafana, Alertmanager, or OpenTelemetry Collector infrastructure (only scrapeable exposition, metric contracts, scrape target guidance, and gate scripts are in scope).
- Modifying `LayerDocument`, `ToolSpec`, or domain business logic (runtime wiring is limited to thin dependency registration and telemetry hooks in `main.py`, `database.py`, `worker.py`, and `cloud_provider.py`).

## Decisions

### 1. Metric Naming Convention & Registry Architecture (`backend/app/core/metrics.py`)
All metrics use the `apf_` prefix (AgentPictureFixer), snake_case, and Prometheus base units (`_seconds`, `_milliseconds`, `_bytes`, `_total`), mapped cleanly to OpenTelemetry semantic conventions:

| Plane | Metric Name | Type | Labels | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| API | `apf_http_request_duration_seconds` | Histogram | `method`, `route`, `status_class` | P50/P95/P99 latency (buckets: `0.005, 0.01, 0.025, 0.05, 0.1, 0.15, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0`) |
| API | `apf_http_requests_total` | Counter | `method`, `route`, `status_code` | Exact status code counts & error rate |
| API | `apf_http_rate_limited_total` | Counter | `route`, `scope` | HTTP 429 rejections for rate-limit rejection ratio (`rate(429) / rate(total)`) |
| API | `apf_eventloop_lag_ms` | Histogram | `process_role` (`api`/`worker`) | Asyncio event loop scheduling drift in ms (buckets: `1, 5, 10, 25, 50, 100, 250, 500, 1000`) |
| API | `apf_eventloop_lag_current_ms` | Gauge | `process_role` | Latest sampled EventLoop lag for instant alerting (`< 50ms` SLO) |
| API | `apf_sse_active_connections` | Gauge | `node_id` | Current open SSE client connections |
| API | `apf_redis_pubsub_connections` | Gauge | `node_id` | Physical Redis Pub/Sub connections per node (invariant `<= 4`) |
| DB | `apf_db_pool_checked_out` | Gauge | `pool_name` | Checked-out SQLAlchemy connections |
| DB | `apf_db_pool_overflow` | Gauge | `pool_name` | Current overflow SQLAlchemy connections |
| DB | `apf_db_pool_size` | Gauge | `pool_name` | Configured SQLAlchemy pool capacity |
| DB | `apf_db_pool_timeout_total` | Counter | `pool_name` | `PoolTimeoutError` occurrences (SLO `== 0`) |
| DB | `apf_pgbouncer_clients` | Gauge | `database`, `state` (`active`/`waiting`) | PgBouncer `cl_active` / `cl_waiting` counts |
| DB | `apf_db_slow_queries_total` | Counter | `operation` (`select`/`insert`/`update`/`delete`/`other`) | Queries exceeding `slow_query_threshold_ms` (default `200ms`) |
| Worker | `apf_arq_queue_depth` | Gauge | `queue` (`q:io_cloud`, `q:local_cv`, `q:batch_item`, `q:control`) | Current queued jobs per ARQ queue |
| Worker | `apf_arq_queue_wait_seconds` | Histogram | `queue` | Enqueue-to-worker-start queueing delay |
| Provider | `apf_provider_requests_total` | Counter | `provider`, `task`, `outcome` (`success`/`error`/`timeout`/`circuit_open`) | Provider call volume & success rate |
| Provider | `apf_provider_request_duration_seconds` | Histogram | `provider`, `task` | Upstream provider latency |
| Provider | `apf_provider_circuit_breaker_state` | Gauge | `provider`, `state` (`CLOSED`/`OPEN`/`HALF_OPEN`) | One-hot (`1`/`0`) circuit breaker state per provider |
| Provider | `apf_provider_circuit_breaker_transitions_total` | Counter | `provider`, `from_state`, `to_state` | Circuit breaker trip/recovery count |
| Memory | `apf_process_rss_bytes` | Gauge | `process_role` | Container/process Resident Set Size (RSS) |
| Memory | `apf_pyvips_cache_bytes` | Gauge | `process_role` | `pyvips` tracked memory / cache bytes (`0` when `pyvips` unavailable) |

- **Registry & Multiprocess Support**: Encapsulate all metrics in a `MetricsRegistry` dataclass backed by an injectable `CollectorRegistry` (defaulting to a dedicated registry or `MultiProcessCollector` when `PROMETHEUS_MULTIPROC_DIR` is set). Injecting fresh registries in tests guarantees zero cross-test pollution.
- **Route Normalization**: Extract FastAPI matched route template (`request.scope["route"].path`) instead of raw `request.url.path`; map unmatched paths to `"__unmatched__"` so dynamic UUIDs/assets never cause cardinality explosion.

### 2. Low-Overhead Collection Design
- **EventLoop Lag Monitor**: A single asyncio background task sleeps `interval_seconds` (default `0.1s` = `100ms`) using `loop.time()`, computes `lag_ms = max(0.0, (now - expected) * 1000.0)`, and updates both `apf_eventloop_lag_ms` and `apf_eventloop_lag_current_ms`. CPU overhead is `< 0.05%` and adds zero per-request work.
- **SQLAlchemy Pool & Slow Query Hooks**:
  - Pool gauges (`checked_out`, `overflow`, `pool_size`) are updated on lightweight sync pool events (`checkout`, `checkin`, `connect`) or sampled on scrape; `PoolTimeoutError` increments `apf_db_pool_timeout_total` inside the exception handler.
  - Slow query tracking uses SQLAlchemy `before_cursor_execute` / `after_cursor_execute` storing `time.perf_counter()` in `context._query_start_time`, only incrementing the counter when elapsed time `>= slow_query_threshold_ms` and classifying the SQL verb (`SELECT`/`INSERT`/`UPDATE`/`DELETE`/`OTHER`) without logging SQL parameters.
- **PgBouncer, ARQ Queue Depth & Memory Collectors**:
  - Sampled on a configurable background interval (default `5s`) or on-demand via async refresh helper with strict timeout (`<= 1s`) and failure isolation (collector errors are logged and never crash API/Worker loops).
  - RSS reads `/proc/self/statm` on Linux with `resource.getrusage(resource.RUSAGE_SELF).ru_maxrss` fallback (normalizing macOS bytes vs Linux KiB). `pyvips` memory reads `pyvips.vips_tracked_get_mem()` if `pyvips` is importable, otherwise reports `0`.
- **Zero-Allocation Hot Path**: Middleware uses `time.perf_counter()` and avoids reading request/response bodies; SSE streams increment `apf_sse_active_connections` on connect and decrement in `finally` without buffering stream payloads.

### 3. Secure `/metrics` Exposure & Internal Scrape Topology
- **Direct Internal Scrape Path (`api:8000/metrics`)**: Prometheus MUST scrape the backend service directly over the internal Docker/Kubernetes network at `http://api:8000/metrics` (never through the public Nginx ingress). Public Nginx `location /` routes non-`/api` paths to the SPA `index.html` fallback and MUST NOT proxy `/metrics` to the public internet.
- **Fail-Closed Access Control (`create_metrics_router`)**: `GET /metrics` returns `text/plain; version=0.0.4; charset=utf-8` (or OpenMetrics format when negotiated) only when at least one check succeeds:
  1. **Bearer Token Check**: `metrics_bearer_token` is configured and `Authorization: Bearer <token>` matches via `hmac.compare_digest`.
  2. **Internal CIDR Allowlist Check**: Client IP (respecting `X-Forwarded-For` only when `trust_proxy_headers=True`, otherwise `request.client.host`) falls inside configured CIDRs (default `127.0.0.1/32, ::1/128, 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16`).
  3. **Fail-Closed Denial**: Requests failing both checks receive `401 Unauthorized` (invalid/missing Bearer token when required) or `403 Forbidden` (non-allowlisted IP), with zero metric lines or token hints leaked.

### 4. Runtime Integration Wiring (Post-Merge Wave 3 Step)
After Wave 1/2 merge into `main`, wire `app.core.metrics` with minimal surgical edits across five files:
1. **`backend/pyproject.toml`**: Add `prometheus-client>=0.21.0` to `[project.dependencies]`.
2. **`backend/app/main.py`**: Register `MetricsMiddleware`, mount `create_metrics_router(...)` at `/metrics` (internal `api:8000/metrics`), start/stop the background EventLoop lag & memory sampler inside `lifespan`, and call `record_db_pool_timeout()` inside `pool_timeout_handler`.
3. **`backend/app/core/database.py`**: Call `attach_sqlalchemy_metrics(engine)` to register pool checkout/checkin/overflow listeners and slow-query cursor timing hooks.
4. **`backend/app/worker.py`**: Start worker EventLoop lag, 4-queue ARQ depth/wait (`q:io_cloud`, `q:local_cv`, `q:batch_item`, `q:control`), and RSS/`pyvips` cache telemetry hooks inside ARQ worker startup/shutdown and job wrappers.
5. **`backend/app/providers/cloud_provider.py`**: Instrument provider calls with `record_provider_call(...)` and emit circuit-breaker state/transitions via `set_provider_circuit_breaker_state(...)` (`CLOSED`/`OPEN`/`HALF_OPEN`).

### 5. 100x Load Test & Chaos Engineering Architecture (`scripts/loadtest/`)
Organize `scripts/loadtest/` around **k6** (for high-concurrency SSE & 2,000+ QPS HTTP with minimal generator RAM) + **Python async harness** (for multi-step ARQ/Batch orchestration, fault injection, chaos `SIGKILL`, and Prometheus/SLO gate evaluation):

```text
scripts/loadtest/
├── config/
│   └── tiers.json                   # 10x / 50x / 100x target profiles & SLO thresholds
├── lib/
│   ├── auth.js                      # JWT & PAT fixture helpers for k6
│   └── prom_client.py               # Lightweight Prometheus /metrics & PromQL scraper
├── scenario_a_sse_storm.js          # k6: 5,000+ SSE long connections + rolling-restart jittered reconnect storm
├── scenario_b_mixed_qps.js          # k6: 2,000+ QPS mixed read/write/PAT-auth/presigned-upload
├── scenario_c_async_batch_mix.py    # Asyncio/httpx: 50~100 req/s AI tasks + 20-img Batch + provider fault injection
├── scenario_d_chaos_worker_kill.py  # Chaos runner: SIGKILL active ToolRun & BatchJob worker + 30s lease & quota MTTR check
├── slo_gate.py                      # Automated SLO gate evaluating k6/Python JSON + Prometheus snapshots
└── run_suite.py                     # Unified CLI runner supporting --tier (smoke|10x|50x|100x) and --dry-run
```

#### Scenario Details
- **Scenario A (`scenario_a_sse_storm.js`)**:
  - Opens `5,000+` concurrent SSE connections (`100x` tier; scaled down for `smoke`/`10x`/`50x`) across active session channels.
  - Triggers a rolling-restart drain signal (or accepts external drain timestamp) and verifies:
    - `apf_redis_pubsub_connections <= 4` per API node throughout the run.
    - Zero Nginx `worker_connections` errors (checked via optional Nginx error log / HTTP 502/503/504 counter == 0).
    - Server drains active SSE streams cleanly within `<= 15s`.
    - Client reconnect loop applies exponential backoff + full jitter so post-drain read QPS spike stays `< 2x` steady state (no `5x` read avalanche).
- **Scenario B (`scenario_b_mixed_qps.js`)**:
  - Drives `2,000+` QPS across weighted endpoints: session/document reads (50%), sync document mutations (20%), concurrent PAT-authenticated API calls sharing hot PAT keys (15%), and presigned upload URL generation + direct object PUT simulation (15%).
  - Asserts `apf_db_pool_timeout_total` delta `== 0`, throttled PAT writes (`<= 1` `last_used_at` DB update per PAT per `300s`, zero row-lock stalls), and overall HTTP P99 `< 150ms`.
- **Scenario C (`scenario_c_async_batch_mix.py`)**:
  - Sustains `50–100 req/s` interactive AI tool submissions routed to `q:io_cloud` concurrently with repeated 20-image Batch jobs routed to `q:batch_item`.
  - Measures `apf_arq_queue_wait_seconds{queue="q:io_cloud"}` P95 `< 500ms` during `q:batch_item` saturation to prove Batch workloads never block interactive tasks.
  - Injects primary provider failure (via mock/fault-injection endpoint or test profile) and measures elapsed time until `apf_provider_circuit_breaker_state{state="OPEN"} == 1` and requests route to the backup provider (`< 1s` failover SLO).
- **Scenario D (`scenario_d_chaos_worker_kill.py`)**:
  - Submits an in-flight `ToolRun` and a multi-item `BatchJob`, confirms worker lease acquisition, then sends `SIGKILL` (or `docker kill --signal=SIGKILL` / target PID kill) to the executing worker process (guarded by `--allow-chaos` flag so it never kills processes accidentally in dry-run).
  - Polls run state, lease reaper, and user concurrency quota until both the orphaned `ToolRun`/`BatchJob` item are reclaimed after the 30s lease window and the user's quota slot is freed.
  - Asserts `MTTR < 45s` (`30s` lease expiry + `< 15s` reaper/recovery headroom) and zero leaked quota slots.

### 6. Tiered SLO Gate Thresholds (`10x` / `50x` / `100x`)

| Metric / Invariant | 10x Tier | 50x Tier | 100x Tier (Release Gate) |
| :--- | :--- | :--- | :--- |
| Concurrent SSE Connections (Scenario A) | `500` | `2,500` | `>= 5,000` |
| Redis Pub/Sub Physical Conns / Node | `<= 4` | `<= 4` | `<= 4` |
| Graceful Rolling Drain Time | `<= 15s` | `<= 15s` | `<= 15s` |
| Reconnect Read Avalanche Multiplier | `< 2.0x` (never `>= 5x`) | `< 2.0x` (never `>= 5x`) | `< 2.0x` (never `>= 5x`) |
| Mixed API Throughput (Scenario B) | `200 QPS` | `1,000 QPS` | `>= 2,000 QPS` |
| Mixed API P99 Latency | `< 150ms` | `< 150ms` | `< 150ms` |
| DB `PoolTimeoutError` Count | `0` | `0` | `0` |
| PAT `last_used_at` DB Writes / PAT / 300s | `<= 1` | `<= 1` | `<= 1` |
| HTTP 5xx Error Rate | `< 0.1%` | `< 0.1%` | `< 0.1%` |
| EventLoop Lag P99 (`apf_eventloop_lag_ms`) | `< 50ms` | `< 50ms` | `< 50ms` |
| Interactive `q:io_cloud` P95 Queue Wait under Batch Load (Scenario C) | `< 500ms` | `< 500ms` | `< 500ms` |
| Provider Circuit-Breaker Failover Time | `< 1.0s` | `< 1.0s` | `< 1.0s` |
| Container RSS Stability (30m soak) | Non-monotonic (`slope <= 0.5 MB/min`, drift `< 10%`) | Non-monotonic (`slope <= 0.5 MB/min`, drift `< 10%`) | Non-monotonic (`slope <= 0.5 MB/min`, drift `< 10%`) |
| Chaos Worker `SIGKILL` / OOM MTTR (Scenario D) | `< 45s` + 0 leaked quota | `< 45s` + 0 leaked quota | `< 45s` + 0 leaked quota |

`scripts/loadtest/slo_gate.py` reads scenario JSON reports + before/after Prometheus `/metrics` snapshots (scraped internally from `api:8000/metrics`) and outputs both a human-readable Markdown summary table (ready to paste into `docs/testing/scale-100x-plan.md`) and a machine-readable JSON verdict (`exit 0` on PASS, `exit 1` on FAIL).

## Risks / Trade-offs

- **Multiprocess Uvicorn metrics aggregation**: When running multiple Uvicorn workers, in-memory Prometheus registries are per-process unless `PROMETHEUS_MULTIPROC_DIR` is configured. `metrics.py` mitigates this by auto-detecting `PROMETHEUS_MULTIPROC_DIR` and switching to `prometheus_client.multiprocess.MultiProcessCollector`, while keeping single-process mode zero-config for local dev and pytest.
- **k6 ES module syntax vs local Node**: k6 scripts use ES module `import` syntax (`k6/http`, `k6`). Verification commands prefer `k6 inspect` when `k6` is installed and fall back to `node --input-type=module --check` (rather than plain `node --check`, which fails on ESM syntax) when validating syntax in lightweight environments.
- **Chaos safety**: `scenario_d_chaos_worker_kill.py` sends `SIGKILL` to worker processes. To prevent accidental termination outside staging/loadtest environments, it requires an explicit `--allow-chaos` flag and target confirmation (`--target-pid` or `--docker-service`) and defaults to `--dry-run` simulation mode.
