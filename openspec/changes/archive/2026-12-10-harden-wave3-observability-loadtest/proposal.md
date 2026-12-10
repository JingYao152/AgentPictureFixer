## Why

The post-merge security, redundancy, and performance audit of Wave 3 (`scale-observability-loadtest`, `main@92842ae`) uncovered critical production defects across `/metrics` authentication, unwired runtime telemetry, false-positive loadtest gates, and synchronous I/O blocking the asyncio event loop:

1. **Security vulnerabilities**:
   - `/metrics` authentication uses OR-bypass semantics when `METRICS_BEARER_TOKEN` is configured (requests lacking an `Authorization` header fall through to RFC1918 CIDR allowlists, letting any Docker-bridge/Nginx-proxied caller bypass the token).
   - `_extract_client_ip` parses the client-controlled leftmost `X-Forwarded-For` hop when `METRICS_TRUST_PROXY_HEADERS=true`, allowing external attackers to spoof `127.0.0.1` and bypass CIDR enforcement.
   - Invalid `METRICS_ALLOWED_CIDRS` strings raise uncaught `ValueError` at module import time.
   - `MetricsMiddleware` does not bound `method` or `X-RateLimit-Scope` label cardinality; `scenario_d_chaos_worker_kill.py` does not validate `docker_service` names or guard `os.getppid()`; loadtest Python scripts accept unvalidated URL schemes (`file://`) and encourage plaintext CLI tokens.
2. **Dead wiring & false-positive loadtest gates**:
   - `track_sse_connection`, `increment_sse_connections`, `set_redis_pubsub_connections`, and `record_rate_limit_rejection` have zero production callers in `backend/app/`, and `RateLimitMiddleware` never emits `X-RateLimit-Scope`. Consequently, `apf_sse_active_connections` and `apf_redis_pubsub_connections` are always missing/0, making Scenario A's `<= 4` assertion pass falsely.
   - `scenario_a_sse_storm.js` hardcodes `reconnect_avalanche_multiplier: 1.35` and clamps `sseDrainDurationSec` to `15.0s`; `scenario_b_mixed_qps.js` hardcodes `db_pool_timeouts: 0` and `pat_last_used_writes_per_300s: 1`, shadowing real Prometheus snapshots in `slo_gate.py`.
   - `slo_gate.py` silently skips missing metrics instead of failing strict release gates; `scenario_c_async_batch_mix.py` targets `/api/batch` instead of `/api/batch-jobs` and reports `failover_ms: 0.0` as passing when fault injection is skipped; `lib/auth.js` uses `apf_pat_` instead of `ast_`; `run_suite.py` exits `0` without running anything when `--dry-run` is omitted; `cloud_provider.py` delays reporting `CLOSED -> OPEN` transitions until the next request.
3. **Asyncio event-loop blocking & polling overhead**:
   - `metrics_endpoint` runs synchronous `generate_latest()` / `MultiProcessCollector` disk mmap scans directly on the asyncio event loop.
   - `BackgroundMetricsSampler._poll_loop` performs synchronous `/proc/self/statm` reads and repeated `pyvips` imports on the event loop, opens/closes a brand-new `asyncpg` connection to PgBouncer every 5s per worker (with truncated integer timeout), and polls 4 ARQ queues serially via 4 separate `zcard` RTTs across every worker.
   - SQLAlchemy slow-query tracking stores `id(context)` in a closure dict (leaking on `asyncio.CancelledError` and risking `id()` reuse spikes).
   - `scenario_c_async_batch_mix.py` uses `asyncio.to_thread` + non-pooled `urllib.request`, blocks the event loop with synchronous `scrape_metrics`, and sleeps `1.0s` *after* each wave instead of fixed-rate pacing.
   - `MetricsMiddleware` records multi-minute SSE stream lifetimes in `apf_http_request_duration_seconds`, polluting API P99 latency histograms.

## What Changes

- **Harden `/metrics` Auth, Label Cardinality & Loadtest Input Safety (`backend/app/core/metrics.py`, `scripts/loadtest/**`)**:
  - Enforce Bearer token whenever `METRICS_BEARER_TOKEN` is configured (no anonymous fallthrough to CIDR allowlist).
  - Trust only Uvicorn-validated `request.client.host` (remove leftmost `X-Forwarded-For` spoofing path) and gracefully handle invalid `METRICS_ALLOWED_CIDRS` entries with structured logging and loopback-only fallback.
  - Bound HTTP `method` labels to standard verbs (`OTHER` fallback) and `rate_limit_scope` labels to a fixed allowlist.
  - Enforce `http`/`https` URL scheme validation in `prom_client.py`, `scenario_c_async_batch_mix.py`, and `scenario_d_chaos_worker_kill.py`, prioritize env vars for tokens, and restrict `scenario_d` `docker kill` targets to validated worker container names plus `os.getppid()` guard.
- **Wire Live Telemetry & Eliminate False-Positive Loadtest Gates (`backend/app/api/{events,batch}.py`, `backend/app/services/queue_svc.py`, `backend/app/core/rate_limit.py`, `backend/app/providers/cloud_provider.py`, `scripts/loadtest/**`)**:
  - Wire `track_sse_connection` into session & batch SSE streams, `set_redis_pubsub_connections` into `SSEPubSubMultiplexer`, and `record_rate_limit_rejection` + `X-RateLimit-Scope` into `RateLimitMiddleware`.
  - Report `CLOSED -> OPEN` circuit-breaker transitions immediately after `record_failure` trips the breaker in `cloud_provider.py`.
  - Remove hardcoded fake pass metrics and `Math.min(..., 15.0)` clamping from Scenarios A & B; fix `/api/batch-jobs` route, `ast_` PAT prefix, skipped fault-injection status, strict missing-metric failure in `slo_gate.py`, and non-zero exit for unimplemented live mode in `run_suite.py`.
  - Remove unused `VALID_SQL_OPERATIONS` duplication in `metrics.py`.
- **Eliminate Event-Loop Blocking & Polling Overhead (`backend/app/core/metrics.py`, `scripts/loadtest/scenario_c_async_batch_mix.py`)**:
  - Offload `render_prometheus_metrics()` and `collect_memory_metrics()` to threadpool via `asyncio.to_thread`, and cache optional `pyvips` import once.
  - Reuse a persistent PgBouncer admin connection (with automatic reconnect and float timeout) and batch ARQ `zcard` calls into a single Redis pipeline, gated by optional leader/control-plane election or config flag to avoid N-worker duplication.
  - Store SQLAlchemy query start time directly on `context._apf_query_start_time` (zero leak on `CancelledError`, zero `id()` reuse).
  - Exclude SSE (`text/event-stream` / `/events`) long-lived streams from `apf_http_request_duration_seconds`.
  - Upgrade `scenario_c_async_batch_mix.py` to `httpx.AsyncClient` connection pooling, async/offloaded `scrape_metrics`, and fixed-interval wave pacing.

## Capabilities

### New Capabilities
- `observability-hardening`: Security, runtime telemetry wiring, strict SLO gate integrity, and non-blocking performance hardening for Wave 3 observability and loadtest infrastructure.

## Impact

- **Contract compatibility**: Does **not** alter `LayerDocument` or `ToolSpec` schemas; preserves all existing Prometheus metric names and `/api/*` business contracts while adding the optional `X-RateLimit-Scope` response header on HTTP 429 responses.
- **Affected files**:
  - `backend/app/core/metrics.py`
  - `backend/app/core/rate_limit.py`
  - `backend/app/api/events.py`
  - `backend/app/api/batch.py`
  - `backend/app/services/queue_svc.py`
  - `backend/app/providers/cloud_provider.py`
  - `backend/tests/test_metrics.py`
  - `scripts/loadtest/lib/auth.js`
  - `scripts/loadtest/lib/prom_client.py`
  - `scripts/loadtest/scenario_a_sse_storm.js`
  - `scripts/loadtest/scenario_b_mixed_qps.js`
  - `scripts/loadtest/scenario_c_async_batch_mix.py`
  - `scripts/loadtest/scenario_d_chaos_worker_kill.py`
  - `scripts/loadtest/slo_gate.py`
  - `scripts/loadtest/run_suite.py`
