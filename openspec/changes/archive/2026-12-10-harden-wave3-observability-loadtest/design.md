## Context

Wave 3 (`scale-observability-loadtest`) landed on `main@92842ae` with the core Prometheus metrics module, runtime hooks, and loadtest/SLO harness. A post-merge audit across security, redundancy, and performance identified 17 actionable findings (5 P0, 8 P1, 4 P2). This design specifies minimal, surgical fixes that preserve all existing metric names and `LayerDocument`/`ToolSpec` contracts while closing every P0/P1/P2 gap.

## Goals / Non-Goals

**Goals:**
- Close `/metrics` authentication bypasses (strict Bearer enforcement when configured, no leftmost XFF spoofing, safe CIDR parsing) and bound all Prometheus label cardinalities.
- Wire every defined API/SSE/Redis/RateLimit/CircuitBreaker metric to real runtime execution paths so no metric sits idle at `0`.
- Eliminate all hardcoded pass values and silent missing-metric skips in `scripts/loadtest/**` so SLO gates reflect live system behavior.
- Remove all synchronous disk/network/polling bottlenecks from the asyncio event loop and SQLAlchemy listener paths.

**Non-Goals:**
- Splitting `metrics.py` into multiple submodules in this hardening pass (keep import paths `from app.core.metrics import ...` 100% stable; only remove dead/duplicate constants).
- Implementing full live k6 + Docker orchestration inside `run_suite.py` (instead, fail fast with exit code `2` when invoked without `--dry-run` until staging orchestration is wired).

## Decisions

### 1. Strict `/metrics` Authentication & Client IP Extraction
- **Auth decision matrix**:
  - If `METRICS_BEARER_TOKEN` is configured (non-empty): every request MUST present a matching `Authorization: Bearer <token>` (constant-time `hmac.compare_digest`). Missing token returns `401 Unauthorized`; mismatched token returns `403 Forbidden`. CIDR allowlist is **not** an anonymous bypass when a token is configured; optionally, if `parsed_networks` is also configured, requests must satisfy CIDR *and* token (or token-required + CIDR-checked when `require_cidr_with_token=False`—defaulting to: token required whenever configured, and CIDR checked as an additional network boundary or sole boundary when token is unset).
  - Specifically, to avoid breaking internal Prometheus scrapes that supply only a Bearer token over non-RFC1918 overlay networks while blocking anonymous RFC1918 proxy bypasses:
    - When `bearer_token` is configured: require valid Bearer token (`401` if missing, `403` if invalid).
    - When `bearer_token` is NOT configured: require `client_ip` to match `parsed_networks` (`403` otherwise).
  - **Client IP extraction**: Always use `request.client.host` (already resolved safely by Uvicorn `--proxy-headers` against `--forwarded-allow-ips`). Remove manual leftmost `X-Forwarded-For` parsing so external clients cannot spoof `127.0.0.1`. Keep `trust_proxy_headers` parameter signature for backwards compatibility (logged as deprecated/no-op for leftmost XFF).
  - **Safe CIDR parsing**: Wrap `ipaddress.ip_network(item, strict=False)` in `try/except ValueError`; log invalid entries and fall back to loopback (`127.0.0.1/32`, `::1/128`) if no valid networks remain.

### 2. Bounded Labels & SSE Histogram Exclusion
- `ALLOWED_HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})`: any unknown HTTP verb collapses to `"OTHER"`.
- `ALLOWED_RATE_LIMIT_SCOPES = frozenset({"api", "auth", "agent", "sse", "upload", "export", "batch", "pat", "unknown"})`: any unrecognized `X-RateLimit-Scope` value collapses to `"unknown"`.
- In `MetricsMiddleware`, inspect response `content-type` for `text/event-stream` (or normalized route ending in `/events`) and skip `apf_http_request_duration_seconds.observe(...)` so long-lived SSE streams do not pollute API P99 latency histograms.

### 3. Live Runtime Telemetry Wiring
- **SSE Active Connections**: Wrap both session SSE (`backend/app/api/events.py`) and batch SSE (`backend/app/api/batch.py`) streaming generators with `with track_sse_connection(stream_type="session" | "batch"):` inside `try ... finally` so `CancelledError` and client disconnects always decrement the gauge.
- **Redis Pub/Sub Physical Connections**: In `SSEPubSubMultiplexer` (`backend/app/services/queue_svc.py`), call `set_redis_pubsub_connections(1)` when the shared Pub/Sub connection is established/subscribed and `set_redis_pubsub_connections(0)` on shutdown/disconnect.
- **Rate Limit Scope & Rejections**: In `RateLimitMiddleware` (`backend/app/core/rate_limit.py`), include `"X-RateLimit-Scope": rule.name` on 429 responses so `MetricsMiddleware` records accurate per-scope rejections without double-counting (if `MetricsMiddleware` already records 429s, avoid calling `record_rate_limit_rejection` twice—either emit `X-RateLimit-Scope` for `MetricsMiddleware` to record once, or record directly in `RateLimitMiddleware` and remove duplicate 429 counting from `MetricsMiddleware`. Emitting `X-RateLimit-Scope` in `RateLimitMiddleware` and keeping `MetricsMiddleware` as the single 429 recorder keeps middleware cleanly decoupled and also exposes the scope header to clients/loadtests).
- **Provider Circuit Breaker Immediate `CLOSED -> OPEN`**: In `backend/app/providers/cloud_provider.py`, after calling `breaker.record_failure(...)`, check `breaker.state` (or the returned state); if it transitioned to `OPEN`, immediately call `set_provider_circuit_breaker_state(adapter.name, "OPEN")` instead of waiting for a subsequent request.

### 4. Non-Blocking Event Loop & Zero-Leak SQLAlchemy Tracking
- **`/metrics` endpoint**: Call `payload = await asyncio.to_thread(render_prometheus_metrics, registry=...)` so `MultiProcessCollector` file I/O never stalls the asyncio event loop.
- **Memory collector**: Cache optional `pyvips` module import once at module/helper level; run `collect_memory_metrics()` via `await asyncio.to_thread(collect_memory_metrics)` inside `BackgroundMetricsSampler._poll_loop`.
- **PgBouncer persistent connection**: Maintain a reusable `asyncpg.Connection` inside a lightweight `_PgBouncerStatsClient` helper (reconnect on `asyncpg.PostgresError`/`OSError`, preserve float `timeout=timeout_seconds`, close cleanly on `sampler.stop()`).
- **Redis Pipeline for ARQ Queue Depths**: In `collect_arq_queue_depths`, use `async with redis_client.pipeline(transaction=False) as pipe:` (falling back to `asyncio.gather` if a test double lacks `pipeline`) to fetch all 4 `zcard` counts in 1 RTT.
- **SQLAlchemy Slow-Query Timing**: Replace closure `query_start_times: dict[int, float]` with `setattr(context, "_apf_query_start_time", time.perf_counter())` and `getattr(context, "_apf_query_start_time", None)` in `after_cursor_execute` / `handle_error`. Zero leak on `CancelledError` and zero `id()` reuse collision.

### 5. Loadtest Integrity, Safety & Performance
- **URL & CLI Hardening**: Add `_validate_http_url(url)` (`scheme in {"http", "https"}`) in `prom_client.py`, `scenario_c_async_batch_mix.py`, and `scenario_d_chaos_worker_kill.py`. Default `--jwt-token` and `--metrics-token` from `os.getenv("JWT_TOKEN")` / `os.getenv("METRICS_BEARER_TOKEN")`.
- **Scenario D Safety**: Validate `docker_service` against `^[a-zA-Z0-9][a-zA-Z0-9_.-]*$` and require `"worker"` in `docker_service.lower()`; reject `target_pid == os.getppid()`.
- **Scenario A & B Integrity**:
  - `scenario_a_sse_storm.js`: remove `Math.min(elapsedSec, 15.0)` clamping; compute `reconnect_avalanche_multiplier` from measured reconnect vs steady-state request rate (or omit if no reconnect wave ran rather than hardcoding `1.35`).
  - `scenario_b_mixed_qps.js`: remove hardcoded `db_pool_timeouts: 0` and `pat_last_used_writes_per_300s: 1` from `handleSummary` so `slo_gate.py` merges real Prometheus values.
- **Scenario C Async Upgrade & Route Fix**:
  - Change `/api/batch` to `/api/batch-jobs`.
  - Replace `urllib.request` + `asyncio.to_thread` with `httpx.AsyncClient` (connection pooling, non-blocking async HTTP) and offload/asyncify Prometheus scrapes; pace waves using monotonic deadline scheduling (`max(0.0, next_tick - time.monotonic())`).
  - When `fault_inject_url is None`, report `"provider_failover_ms": None, "fault_injection_skipped": True` rather than `0.0`.
- **`slo_gate.py`, `lib/auth.js`, `run_suite.py`**:
  - `slo_gate.py`: add `strict: bool = True` to `evaluate_artifact`; missing required metrics produce `passed=False` (`actual=None`, `reason="missing_metric"`). Update self-test fixtures accordingly.
  - `lib/auth.js`: update default sample PAT tokens from `apf_pat_*` to `ast_*`.
  - `run_suite.py`: return exit code `2` when invoked without `--dry-run`.

## Risks / Trade-offs

- **Breaking callers expecting anonymous `/metrics` when `METRICS_BEARER_TOKEN` is set**: Intentional security fix; documented in `test_metrics.py` and `docs/testing/scale-100x-plan.md` (Prometheus scrapes in token mode must pass `Authorization: Bearer`).
- **`slo_gate.py` strict missing-metric failure**: Existing unit/self-test fixtures that only pass partial metric dicts must either pass `--allow-missing` or include full tier metrics (all `run_suite.py --dry-run` artifacts already include all 15 keys).
