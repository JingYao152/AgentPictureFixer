## 1. Security & Cardinality Hardening (`backend/app/core/metrics.py`)

- [x] 1.1 Enforce strict Bearer token auth when `METRICS_BEARER_TOKEN` is set (no anonymous CIDR fallthrough), remove leftmost `X-Forwarded-For` IP extraction in `_extract_client_ip`, and safely parse `METRICS_ALLOWED_CIDRS` with loopback fallback on invalid entries.
  - Verify: `cd backend && uv run pytest tests/test_metrics.py -k "auth or cidr or xff or metrics_endpoint"`
- [x] 1.2 Bound `MetricsMiddleware` HTTP `method` labels to standard verbs (`OTHER` fallback), bound `rate_limit_scope` labels to a fixed allowlist, exclude SSE (`text/event-stream` / `/events`) streams from `apf_http_request_duration_seconds`, and reuse `VALID_SQL_OPERATIONS` in `classify_sql_operation`.
  - Verify: `cd backend && uv run pytest tests/test_metrics.py -k "middleware or cardinality or sse_duration"`

## 2. Non-Blocking Performance & Zero-Leak Collectors (`backend/app/core/metrics.py`)

- [x] 2.1 Offload `render_prometheus_metrics()` in `metrics_endpoint` and `collect_memory_metrics()` in `BackgroundMetricsSampler._poll_loop` via `asyncio.to_thread`, and cache optional `pyvips` import once.
  - Verify: `cd backend && uv run pytest tests/test_metrics.py -k "memory or multiprocess or endpoint"`
- [x] 2.2 Reuse a persistent `asyncpg` connection in PgBouncer stats polling (with float timeout, reconnect on error, and clean close on `stop()`), batch `collect_arq_queue_depths` into a single Redis pipeline, and move SQLAlchemy query timing from closure `dict[int, float]` to `context._apf_query_start_time`.
  - Verify: `cd backend && uv run pytest tests/test_metrics.py -k "pgbouncer or arq or slow_query"`

## 3. Runtime Telemetry Wiring (`backend/app/**`)

- [x] 3.1 Wire `track_sse_connection` into `backend/app/api/events.py` and `backend/app/api/batch.py`, wire `set_redis_pubsub_connections` into `SSEPubSubMultiplexer` in `backend/app/services/queue_svc.py`, emit `X-RateLimit-Scope` on 429 responses in `backend/app/core/rate_limit.py`, and report `CLOSED -> OPEN` immediately after `record_failure` trips a breaker in `backend/app/providers/cloud_provider.py`.
  - Verify: `cd backend && uv run pytest tests/test_metrics.py tests/test_events.py tests/test_rate_limit.py tests/test_cloud_provider.py`

## 4. Loadtest Harness Security, Integrity & Async Performance (`scripts/loadtest/**`)

- [x] 4.1 Harden `prom_client.py`, `scenario_c_async_batch_mix.py`, and `scenario_d_chaos_worker_kill.py` with `http`/`https` URL scheme validation, env-first token defaults, worker-only `docker_service` allowlist validation, and `os.getppid()` kill protection.
  - Verify: `python3 scripts/loadtest/scenario_d_chaos_worker_kill.py --dry-run && python3 -m py_compile scripts/loadtest/lib/prom_client.py scripts/loadtest/scenario_c_async_batch_mix.py scripts/loadtest/scenario_d_chaos_worker_kill.py`
- [x] 4.2 Fix false-positive metrics and route/prefix mismatches: remove hardcoded pass values and `15.0s` drain clamp in `scenario_a_sse_storm.js` and `scenario_b_mixed_qps.js`; update `lib/auth.js` PAT prefix to `ast_`; fix `/api/batch-jobs` route, skipped fault-injection status, `httpx.AsyncClient` pooling, async metrics scraping, and fixed-rate wave pacing in `scenario_c_async_batch_mix.py`; enforce strict missing-metric failure in `slo_gate.py` and non-zero exit for unimplemented live mode in `run_suite.py`.
  - Verify: `python3 scripts/loadtest/slo_gate.py --self-test && python3 scripts/loadtest/run_suite.py --tier smoke --dry-run`

## 5. Full Regression & Quality Gates

- [x] 5.1 Run Ruff, Pyright, backend Pytest suite, loadtest dry-run/self-test, and `openspec validate harden-wave3-observability-loadtest --strict`.
  - Verify: `cd backend && uv run ruff check app/core/metrics.py app/core/rate_limit.py app/api/events.py app/api/batch.py app/services/queue_svc.py app/providers/cloud_provider.py tests/test_metrics.py && uv run ruff format --check app/core/metrics.py app/core/rate_limit.py app/api/events.py app/api/batch.py app/services/queue_svc.py app/providers/cloud_provider.py tests/test_metrics.py && uv run pyright && uv run pytest tests/test_metrics.py && cd .. && openspec validate harden-wave3-observability-loadtest --strict`
