# observability-and-loadtest Specification

## Purpose
TBD - created by archiving change scale-observability-loadtest. Update Purpose after archive.

## Requirements

### Requirement: API Plane Golden-Signal Metrics and EventLoop Lag Monitoring
The observability module (`backend/app/core/metrics.py`) SHALL expose Prometheus/OpenTelemetry-compatible API metrics for HTTP latency histograms, status code counters, asyncio EventLoop lag (ms), active SSE connections, Redis Pub/Sub physical connections, and HTTP 429 rate-limit rejections. Unmatched routes MUST collapse to a bounded sentinel label (`__unmatched__`) to prevent cardinality explosion.

#### Scenario: HTTP requests record normalized route latency, status code, and 429 rejections
- **WHEN** an HTTP client sends `GET /api/sessions/123e4567-e89b-12d3-a456-426614174000` returning `200` and another request returns `429`
- **THEN** `apf_http_request_duration_seconds` and `apf_http_requests_total` MUST record the normalized template `/api/sessions/{session_id}` rather than the raw UUID path
- **AND** `apf_http_rate_limited_total` MUST increment by `1` for the `429` response

#### Scenario: EventLoop lag monitor detects scheduling stalls in milliseconds
- **WHEN** the asyncio EventLoop lag monitor is running and a synchronous CPU pause of `60ms` blocks the event loop
- **THEN** `apf_eventloop_lag_ms` and `apf_eventloop_lag_current_ms` MUST record a lag sample `>= 50.0` ms without crashing or blocking subsequent scrapes

#### Scenario: SSE and Redis Pub/Sub connection gauges track live concurrency accurately
- **WHEN** an SSE client connects to a session stream and later disconnects while the node holds `2` physical Redis Pub/Sub connections
- **THEN** `apf_sse_active_connections` MUST increment on connect and decrement back to `0` on disconnect
- **AND** `apf_redis_pubsub_connections` MUST report `2`

### Requirement: Database, PgBouncer, and Slow-Query Observability
The observability module SHALL instrument SQLAlchemy pool utilization (`checked_out`, `overflow`, `pool_size`), `PoolTimeoutError` counters, PgBouncer active and waiting client gauges, and slow SQL query counters above a configurable millisecond threshold. Slow-query metrics MUST NEVER expose raw SQL text or bind parameters in metric labels.

#### Scenario: SQLAlchemy pool gauges and PoolTimeoutError counter reflect pool pressure
- **WHEN** database connections are checked out, overflowed, or raise `PoolTimeoutError`
- **THEN** `apf_db_pool_checked_out` and `apf_db_pool_overflow` MUST reflect the live pool state
- **AND** `apf_db_pool_timeout_total` MUST increment by `1` for each `PoolTimeoutError`

#### Scenario: Slow queries increment counter with verb-only label
- **WHEN** a SQL `SELECT` query takes `250ms` with `slow_query_threshold_ms=200`
- **THEN** `apf_db_slow_queries_total{operation="select"}` MUST increment by `1`
- **AND** no raw SQL text or bind parameters MUST appear in any Prometheus label

#### Scenario: PgBouncer stats collector updates active and waiting client gauges safely
- **WHEN** the PgBouncer stats collector parses `SHOW POOLS` output reporting `cl_active=12` and `cl_waiting=3`
- **THEN** `apf_pgbouncer_clients{state="active"}` MUST report `12` and `apf_pgbouncer_clients{state="waiting"}` MUST report `3`
- **AND** if PgBouncer is unreachable, the collector MUST degrade gracefully without raising unhandled exceptions

### Requirement: Worker 4-Queue, Provider Circuit-Breaker, and Memory Telemetry
The observability module SHALL expose queue depth and enqueue-to-start wait latency across all four ARQ queues (`q:io_cloud`, `q:local_cv`, `q:batch_item`, `q:control`), provider call outcomes/latencies and circuit-breaker states (`CLOSED`, `OPEN`, `HALF_OPEN`), process RSS bytes, and `pyvips` cache memory bytes.

#### Scenario: All 4 ARQ queues expose independent depth and wait-time metrics
- **WHEN** queue depths and enqueue-to-start durations are recorded for `q:io_cloud`, `q:local_cv`, `q:batch_item`, and `q:control`
- **THEN** `apf_arq_queue_depth` and `apf_arq_queue_wait_seconds` MUST publish distinct series for each of the 4 queue names

#### Scenario: Provider circuit breaker exposes one-hot state and transition counts
- **WHEN** provider `flux-primary` transitions from `CLOSED` to `OPEN` and later to `HALF_OPEN`
- **THEN** `apf_provider_circuit_breaker_state` MUST set only the active state to `1` and the other two states to `0`
- **AND** `apf_provider_circuit_breaker_transitions_total` MUST record both `CLOSED->OPEN` and `OPEN->HALF_OPEN` transitions

#### Scenario: Memory collector reports RSS and handles optional pyvips gracefully
- **WHEN** the memory collector runs in an environment with or without `pyvips` installed
- **THEN** `apf_process_rss_bytes` MUST report a positive integer byte count
- **AND** `apf_pyvips_cache_bytes` MUST report `pyvips` tracked memory bytes when available or `0` without raising `ImportError`

### Requirement: Authenticated and Network-Restricted Metrics Endpoint
`GET /metrics` SHALL be scraped directly over the internal network at `api:8000/metrics` (bypassing public Nginx `location /` SPA fallback) and MUST be fail-closed against public exposure. Access MUST require either a valid `Authorization: Bearer <token>` verified via `hmac.compare_digest` OR an allowlisted internal CIDR; unauthorized requests MUST return `401` or `403`.

#### Scenario: Public request without valid Bearer token is rejected
- **WHEN** a client from public IP `203.0.113.42` requests `GET /metrics` without a valid Bearer token
- **THEN** the endpoint MUST return HTTP `401` or `403`
- **AND** the response body MUST NOT contain any Prometheus metric lines

#### Scenario: Internal direct scrape or valid Bearer token succeeds
- **WHEN** Prometheus scrapes `http://api:8000/metrics` directly from internal CIDR `10.0.1.25` OR an authorized client supplies the valid `Authorization: Bearer <METRICS_BEARER_TOKEN>` header
- **THEN** the endpoint MUST return HTTP `200` with `Content-Type` starting with `text/plain` and valid Prometheus exposition text without routing through Nginx `location /`

### Requirement: 100x Load Test Suite (Scenarios A, B, and C)
`scripts/loadtest/` SHALL provide parameterized load test scripts for Scenario A (5,000+ SSE long connections and reconnect storm), Scenario B (2,000+ QPS mixed read/write/PAT/presigned upload), and Scenario C (50–100 req/s async AI tasks mixed with 20-image Batch jobs and provider fault injection), plus a `--dry-run` validation mode.

#### Scenario: Scenario A validates SSE concurrency, Redis Pub/Sub cap, graceful drain, and jittered reconnect
- **WHEN** `scenario_a_sse_storm.js` runs at the `100x` tier (`5,000+` SSE connections) through a rolling-restart drain
- **THEN** per-node `apf_redis_pubsub_connections` MUST remain `<= 4`, Nginx MUST report zero `worker_connections` errors, server drain MUST finish within `<= 15s`, and jittered client reconnects MUST NOT trigger a `5x` read avalanche

#### Scenario: Scenario B validates 2,000+ QPS mixed traffic with zero PoolTimeoutError and throttled PAT writes
- **WHEN** `scenario_b_mixed_qps.js` drives `2,000+` QPS across reads, sync writes, concurrent hot-PAT auth, and presigned uploads
- **THEN** `apf_db_pool_timeout_total` delta MUST be `0` and overall API P99 latency MUST stay `< 150ms`
- **AND** each PAT MUST execute `<= 1` `last_used_at` database write per `300s` window with zero row-lock blocking

#### Scenario: Scenario C validates Batch queue isolation and sub-second circuit-breaker failover
- **WHEN** `scenario_c_async_batch_mix.py` runs `50–100 req/s` interactive AI tasks alongside 20-image Batch jobs and injects primary provider failures
- **THEN** `q:batch_item` saturation MUST NOT block `q:io_cloud`, keeping interactive `apf_arq_queue_wait_seconds{queue="q:io_cloud"}` P95 `< 500ms` (`0.5s`)
- **AND** the circuit breaker MUST fail over to the backup provider in `< 1s`

#### Scenario: Dry-run validates all load scripts without live infrastructure
- **WHEN** a developer runs `python3 scripts/loadtest/run_suite.py --tier smoke --dry-run`
- **THEN** the runner MUST validate tier config schemas, script parameters, and SLO gate fixtures and exit with code `0`

### Requirement: Chaos Worker SIGKILL Recovery Suite (Scenario D)
`scripts/loadtest/scenario_d_chaos_worker_kill.py` SHALL verify `SIGKILL`/OOM recovery of workers actively executing `ToolRun` and `BatchJob` workloads, validating 30s lease expiry auto-reclaim and user quota release within `MTTR < 45s`. Live process termination MUST be gated behind an explicit `--allow-chaos` flag.

#### Scenario: SIGKILL during active ToolRun and BatchJob recovers within MTTR < 45s
- **WHEN** `scenario_d_chaos_worker_kill.py --allow-chaos` sends `SIGKILL` to a worker executing an in-flight `ToolRun` and `BatchJob`
- **THEN** orphaned runs MUST be reclaimed automatically after the 30s lease expires and user concurrency/queued quotas MUST be released with `MTTR < 45s`

#### Scenario: Chaos worker kill refuses live SIGKILL without explicit safety opt-in
- **WHEN** `scenario_d_chaos_worker_kill.py` is invoked without `--allow-chaos`
- **THEN** the script MUST NOT send `SIGKILL` to any host PID or container and MUST run in safe dry-run mode

### Requirement: Tiered 10x / 50x / 100x SLO Gate and Acceptance Report Template
`docs/testing/scale-100x-plan.md` and `scripts/loadtest/slo_gate.py` SHALL define and enforce tiered 10x/50x/100x SLO thresholds—including error rate `< 0.1%`, EventLoop lag P99 `< 50ms`, non-monotonic RSS stability, `MTTR < 45s`, and scenario-specific invariants—exiting non-zero on any breach.

#### Scenario: SLO gate passes when all 100x metrics satisfy thresholds
- **WHEN** `scripts/loadtest/slo_gate.py --tier 100x` evaluates a run artifact with `error_rate=0.02%`, `eventloop_lag_p99_ms=18.5`, `api_p99_ms=112`, `db_pool_timeouts=0`, `pat_last_used_writes_per_300s=1`, `redis_pubsub_connections=3`, `q_io_cloud_wait_p95_ms=180`, `failover_ms=420`, `rss_growth_slope_mb_per_min=0.05`, and `mttr_seconds=36.2`
- **THEN** `slo_gate.py` MUST exit with code `0` and emit a Markdown & JSON PASS report

#### Scenario: SLO gate fails non-zero when any threshold is breached
- **WHEN** `scripts/loadtest/slo_gate.py --tier 100x` evaluates a run artifact where `eventloop_lag_p99_ms=72.0` OR `db_pool_timeouts=1` OR `q_io_cloud_wait_p95_ms=650` OR `pat_last_used_writes_per_300s=12` OR `mttr_seconds=52.0` OR RSS grows monotonically beyond threshold
- **THEN** `slo_gate.py` MUST exit with non-zero status code `1` and list every breached SLO rule with actual vs. threshold values
