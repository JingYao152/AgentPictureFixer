# observability-hardening Specification

## Purpose
TBD - created by archiving change harden-wave3-observability-loadtest. Update Purpose after archive.

## Requirements

### Requirement: Strict Metrics Endpoint Authentication and Safe Client IP Resolution
The `/metrics` router (`backend/app/core/metrics.py`) SHALL enforce constant-time Bearer token validation whenever `METRICS_BEARER_TOKEN` is configured, without allowing anonymous requests from private CIDR ranges to bypass authentication. Client IP resolution MUST rely on the ASGI peer address (`request.client.host`) rather than client-controlled leftmost `X-Forwarded-For` headers, and invalid `METRICS_ALLOWED_CIDRS` entries MUST NOT crash application startup.

#### Scenario: Anonymous private-network request is rejected when Bearer token is configured
- **WHEN** `METRICS_BEARER_TOKEN` is set to `"secret-token"` and a client from `172.18.0.5` sends `GET /metrics` without an `Authorization` header
- **THEN** the endpoint MUST return HTTP `401` rather than falling through to the RFC1918 CIDR allowlist

#### Scenario: Spoofed leftmost X-Forwarded-For header cannot bypass CIDR allowlist
- **WHEN** `METRICS_BEARER_TOKEN` is unset, `METRICS_ALLOWED_CIDRS` permits only `127.0.0.1/32`, and a client with peer IP `203.0.113.10` sends `GET /metrics` with `X-Forwarded-For: 127.0.0.1`
- **THEN** the endpoint MUST ignore the spoofed leftmost header and return HTTP `403`

#### Scenario: Malformed CIDR configuration degrades safely to loopback allowlist
- **WHEN** `parse_allowed_cidrs("not-a-cidr")` is invoked at startup
- **THEN** it MUST log a warning and fall back to loopback networks (`127.0.0.1/32`, `::1/128`) without raising an uncaught `ValueError`

### Requirement: Bounded Metric Cardinality and Live Runtime Telemetry Wiring
`MetricsMiddleware` SHALL collapse unrecognized HTTP methods to `"OTHER"`, collapse unrecognized `X-RateLimit-Scope` values to `"unknown"`, and exclude SSE long-lived streams (`text/event-stream` or `/events` routes) from `apf_http_request_duration_seconds`. Production runtime paths MUST actively update `apf_sse_active_connections`, `apf_redis_pubsub_connections`, per-scope `apf_http_rate_limited_total`, and immediate `CLOSED -> OPEN` `apf_provider_circuit_breaker_state` transitions.

#### Scenario: Arbitrary HTTP method and SSE stream lifetime do not pollute Prometheus series
- **WHEN** a request uses an unknown HTTP verb `"PROPFIND_CUSTOM"` or holds an SSE stream open on `/api/sessions/{session_id}/events`
- **THEN** `apf_http_requests_total` MUST record `method="OTHER"` for the unknown verb
- **AND** closing the SSE stream MUST NOT record its multi-minute lifetime in `apf_http_request_duration_seconds`

#### Scenario: Live SSE, Redis Pub/Sub, Rate Limit, and Circuit Breaker events emit metrics
- **WHEN** an SSE client connects/disconnects, `SSEPubSubMultiplexer` starts/stops, `RateLimitMiddleware` returns `429`, or `CloudVisionProvider` trips a breaker from `CLOSED` to `OPEN` on `record_failure`
- **THEN** `apf_sse_active_connections`, `apf_redis_pubsub_connections`, `apf_http_rate_limited_total` (with real scope), and `apf_provider_circuit_breaker_state{state="OPEN"}` MUST update immediately in runtime code

### Requirement: Non-Blocking Metrics Collection and Zero-Leak SQLAlchemy Instrumentation
Prometheus serialization in `/metrics` and `/proc/self/statm` memory polling in `BackgroundMetricsSampler` SHALL run off the asyncio event loop via `asyncio.to_thread`. PgBouncer stats polling MUST reuse a persistent connection with float timeout support, ARQ queue depth polling MUST batch `ZCARD` calls via a Redis pipeline, and SQLAlchemy slow-query instrumentation MUST store start timestamps on the execution `context` object rather than an `id(context)` dictionary.

#### Scenario: Slow-query timing does not leak memory on task cancellation
- **WHEN** `before_cursor_execute` runs and the enclosing asyncio task is cancelled before `after_cursor_execute` or `handle_error` fires
- **THEN** no entry MUST remain in any module or closure dictionary keyed by `id(context)`

#### Scenario: ARQ queue depth collection executes in a single pipelined round-trip
- **WHEN** `collect_arq_queue_depths` polls all 4 ARQ queues against a Redis client supporting `pipeline(transaction=False)`
- **THEN** it MUST issue all 4 `zcard` commands in one pipeline execution rather than 4 sequential awaits

### Requirement: Loadtest Harness Safety, Strict SLO Gating, and Pooled Async Execution
The loadtest harness (`scripts/loadtest/**`) SHALL validate all target URLs to `http`/`https`, restrict `scenario_d_chaos_worker_kill.py` `docker kill` targets to validated worker container names while protecting `os.getppid()`, eliminate hardcoded pass constants and drain-time clamping in Scenarios A & B, fail strict `slo_gate.py` evaluations when required tier metrics are missing, and execute Scenario C live HTTP traffic with pooled async clients and accurate `/api/batch-jobs` routing.

#### Scenario: SLO gate rejects artifacts missing required tier metrics
- **WHEN** `slo_gate.py` evaluates a `100x` artifact containing only `{"api_p99_ms": 10.0}` in strict mode
- **THEN** `evaluate_artifact` MUST return `passed=False` and list the missing required metrics as failed

#### Scenario: Scenario D rejects non-worker container names and parent PID
- **WHEN** `scenario_d_chaos_worker_kill.py` is given `--docker-service postgres` or `--docker-service --help`
- **THEN** it MUST reject the input before invoking `docker kill`
