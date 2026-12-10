"""Unit tests for golden-signal Prometheus metrics, collectors, and /metrics auth."""

from __future__ import annotations

import asyncio
import sys
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

from fastapi import FastAPI, Response
import httpx
import pytest
from sqlalchemy import create_engine, text

from app.core.metrics import (
    ARQ_QUEUE_NAMES,
    CIRCUIT_BREAKER_STATES,
    EVENTLOOP_LAG_BUCKETS_MS,
    HTTP_DURATION_BUCKETS,
    UNMATCHED_ROUTE_LABEL,
    BackgroundMetricsSampler,
    EventLoopLagMonitor,
    MetricsMiddleware,
    MetricsRegistry,
    attach_sqlalchemy_metrics,
    classify_sql_operation,
    collect_arq_queue_depths,
    collect_memory_metrics,
    collect_pgbouncer_stats,
    create_metrics_router,
    get_process_rss_bytes,
    get_pyvips_cache_bytes,
    parse_allowed_cidrs,
    parse_pgbouncer_pools,
    record_arq_queue_depth,
    record_arq_queue_wait,
    record_db_pool_timeout,
    record_provider_call,
    render_prometheus_metrics,
    set_provider_circuit_breaker_state,
    set_redis_pubsub_connections,
    track_sse_connection,
)

if TYPE_CHECKING:
    from pathlib import Path


def _sample_value(
    registry: MetricsRegistry,
    metric_name: str,
    labels: dict[str, str] | None = None,
) -> float | None:
    """Read a single Prometheus sample value from an isolated MetricsRegistry.

    Args:
        registry: Target MetricsRegistry.
        metric_name: Full Prometheus sample name (e.g. ``apf_http_requests_total``).
        labels: Exact label dictionary to match.

    Returns:
        Sample float value if found, otherwise ``None``.
    """
    return registry.collector_registry.get_sample_value(metric_name, labels or {})


def _assert_sample(
    registry: MetricsRegistry,
    metric_name: str,
    labels: dict[str, str],
    expected: float,
) -> None:
    """Assert that a Prometheus sample equals ``expected`` via ``pytest.approx``.

    Args:
        registry: Target MetricsRegistry.
        metric_name: Full Prometheus sample name.
        labels: Exact label dictionary to match.
        expected: Expected numeric value.
    """
    actual = _sample_value(registry, metric_name, labels)
    assert actual is not None, f"Missing sample {metric_name}{labels}"
    assert actual == pytest.approx(expected)


def test_metrics_registry_isolation_and_metric_contract() -> None:
    """Verify MetricsRegistry instances are isolated and expose all 21 metrics."""
    reg_a = MetricsRegistry()
    reg_b = MetricsRegistry()

    reg_a.http_requests_total.labels(
        method="GET", route="/api/health", status_code="200"
    ).inc(3)

    _assert_sample(
        reg_a,
        "apf_http_requests_total",
        {"method": "GET", "route": "/api/health", "status_code": "200"},
        3.0,
    )
    assert (
        _sample_value(
            reg_b,
            "apf_http_requests_total",
            {"method": "GET", "route": "/api/health", "status_code": "200"},
        )
        is None
    )

    family_names = {family.name for family in reg_a.collector_registry.collect()}
    expected_families = {
        "apf_http_request_duration_seconds",
        "apf_http_requests",
        "apf_http_rate_limited",
        "apf_eventloop_lag_ms",
        "apf_eventloop_lag_current_ms",
        "apf_sse_active_connections",
        "apf_redis_pubsub_connections",
        "apf_db_pool_checked_out",
        "apf_db_pool_overflow",
        "apf_db_pool_size",
        "apf_db_pool_timeout",
        "apf_pgbouncer_clients",
        "apf_db_slow_queries",
        "apf_arq_queue_depth",
        "apf_arq_queue_wait_seconds",
        "apf_provider_requests",
        "apf_provider_request_duration_seconds",
        "apf_provider_circuit_breaker_state",
        "apf_provider_circuit_breaker_transitions",
        "apf_process_rss_bytes",
        "apf_pyvips_cache_bytes",
    }
    assert expected_families <= family_names
    assert HTTP_DURATION_BUCKETS == (
        0.005,
        0.01,
        0.025,
        0.05,
        0.1,
        0.15,
        0.25,
        0.5,
        1.0,
        2.5,
        5.0,
        10.0,
    )
    assert EVENTLOOP_LAG_BUCKETS_MS == (
        1.0,
        5.0,
        10.0,
        25.0,
        50.0,
        100.0,
        250.0,
        500.0,
        1000.0,
    )


async def test_http_middleware_route_normalization_and_rate_limit() -> None:
    """Verify matched templates collapse UUIDs, unmatched collapse, and 429 counts."""
    reg = MetricsRegistry()
    app = FastAPI()
    app.add_middleware(MetricsMiddleware, registry=reg)

    @app.get("/api/sessions/{session_id}")
    async def get_session(session_id: str) -> dict[str, str]:
        return {"session_id": session_id}

    @app.get("/api/limited")
    async def limited() -> Response:
        return Response(
            content="rate limited",
            status_code=429,
            headers={"X-RateLimit-Scope": "pat"},
        )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        uuid_a = "123e4567-e89b-12d3-a456-426614174000"
        uuid_b = "999e4567-e89b-12d3-a456-426614174999"
        resp_a = await client.get(f"/api/sessions/{uuid_a}")
        resp_b = await client.get(f"/api/sessions/{uuid_b}")
        resp_429 = await client.get("/api/limited")
        resp_404 = await client.get(f"/does-not-exist/{uuid_a}")

    assert resp_a.status_code == 200
    assert resp_b.status_code == 200
    assert resp_429.status_code == 429
    assert resp_404.status_code == 404

    _assert_sample(
        reg,
        "apf_http_requests_total",
        {
            "method": "GET",
            "route": "/api/sessions/{session_id}",
            "status_code": "200",
        },
        2.0,
    )
    _assert_sample(
        reg,
        "apf_http_request_duration_seconds_count",
        {
            "method": "GET",
            "route": "/api/sessions/{session_id}",
            "status_class": "2xx",
        },
        2.0,
    )
    _assert_sample(
        reg,
        "apf_http_rate_limited_total",
        {"route": "/api/limited", "scope": "pat"},
        1.0,
    )
    _assert_sample(
        reg,
        "apf_http_requests_total",
        {
            "method": "GET",
            "route": UNMATCHED_ROUTE_LABEL,
            "status_code": "404",
        },
        1.0,
    )

    payload, _ = render_prometheus_metrics(reg)
    text_body = payload.decode("utf-8")
    assert uuid_a not in text_body
    assert uuid_b not in text_body


async def test_eventloop_lag_monitor_detects_cpu_stall() -> None:
    """Verify EventLoopLagMonitor detects a 60ms synchronous stall >= 50ms."""
    reg = MetricsRegistry()
    monitor = EventLoopLagMonitor(
        process_role="api",
        interval_seconds=0.01,
        registry=reg,
    )
    monitor.start()
    try:
        await asyncio.sleep(0.005)
        time.sleep(0.065)
        await asyncio.sleep(0.025)
    finally:
        await monitor.stop()

    current_lag = _sample_value(
        reg, "apf_eventloop_lag_current_ms", {"process_role": "api"}
    )
    lag_sum = _sample_value(reg, "apf_eventloop_lag_ms_sum", {"process_role": "api"})
    lag_count = _sample_value(
        reg, "apf_eventloop_lag_ms_count", {"process_role": "api"}
    )
    assert current_lag is not None
    assert lag_sum is not None and lag_sum >= 50.0
    assert lag_count is not None and lag_count >= 1.0


async def test_sse_and_redis_pubsub_gauges() -> None:
    """Verify SSE active gauge increments/decrements cleanly and Pub/Sub sets value."""
    reg = MetricsRegistry()
    set_redis_pubsub_connections(2, node_id="api-1", registry=reg)
    _assert_sample(reg, "apf_redis_pubsub_connections", {"node_id": "api-1"}, 2.0)

    async with track_sse_connection(node_id="api-1", registry=reg):
        _assert_sample(reg, "apf_sse_active_connections", {"node_id": "api-1"}, 1.0)
    _assert_sample(reg, "apf_sse_active_connections", {"node_id": "api-1"}, 0.0)


def test_db_sqlalchemy_pool_and_slow_query_hooks() -> None:
    """Verify SQLAlchemy pool gauges, PoolTimeoutError counter, and verb-only SQL."""
    reg = MetricsRegistry()
    sync_engine = create_engine("sqlite:///:memory:")
    try:
        attach_sqlalchemy_metrics(
            sync_engine,
            pool_name="primary",
            slow_query_threshold_ms=0.0,
            registry=reg,
        )
        attach_sqlalchemy_metrics(
            sync_engine,
            pool_name="primary",
            slow_query_threshold_ms=0.0,
            registry=reg,
        )

        with sync_engine.connect() as conn:
            conn.execute(
                text("CREATE TABLE items (id INTEGER PRIMARY KEY, secret TEXT)")
            )
            conn.execute(
                text("INSERT INTO items (id, secret) VALUES (1, 'super-secret-value')")
            )
            conn.execute(
                text("/* leading comment */ SELECT id FROM items WHERE id = 1")
            )
            conn.execute(text("UPDATE items SET secret = 'new-secret' WHERE id = 1"))
            conn.execute(text("-- delete comment\nDELETE FROM items WHERE id = 1"))
            conn.commit()
    finally:
        sync_engine.dispose()

    record_db_pool_timeout(pool_name="primary", registry=reg)

    _assert_sample(reg, "apf_db_pool_timeout_total", {"pool_name": "primary"}, 1.0)
    _assert_sample(reg, "apf_db_slow_queries_total", {"operation": "select"}, 1.0)
    _assert_sample(reg, "apf_db_slow_queries_total", {"operation": "insert"}, 1.0)
    _assert_sample(reg, "apf_db_slow_queries_total", {"operation": "update"}, 1.0)
    _assert_sample(reg, "apf_db_slow_queries_total", {"operation": "delete"}, 1.0)
    _assert_sample(reg, "apf_db_slow_queries_total", {"operation": "other"}, 1.0)

    assert classify_sql_operation("  -- c\n/* b */ SeLeCt 1") == "select"
    assert classify_sql_operation("WITH cte AS (SELECT 1) SELECT * FROM cte") == "other"

    payload, _ = render_prometheus_metrics(reg)
    text_body = payload.decode("utf-8")
    assert "super-secret-value" not in text_body
    assert "new-secret" not in text_body
    assert "CREATE TABLE" not in text_body


async def test_pgbouncer_stats_parser_and_graceful_fallback() -> None:
    """Verify PgBouncer SHOW POOLS aggregation and failure/timeout isolation."""
    reg = MetricsRegistry()
    rows = [
        {"database": "ai_photo_studio", "cl_active": 8, "cl_waiting": 1},
        {"database": "ai_photo_studio", "cl_active": 4, "cl_waiting": 2},
        {"database": "pgbouncer", "cl_active": 1, "cl_waiting": 0},
    ]
    assert parse_pgbouncer_pools(rows) == {
        "ai_photo_studio": (12, 3),
        "pgbouncer": (1, 0),
    }

    async def fake_query() -> list[dict[str, Any]]:
        await asyncio.sleep(0)
        return rows

    result = await collect_pgbouncer_stats(registry=reg, query_fn=fake_query)
    assert result["ai_photo_studio"] == (12, 3)
    _assert_sample(
        reg,
        "apf_pgbouncer_clients",
        {"database": "ai_photo_studio", "state": "active"},
        12.0,
    )
    _assert_sample(
        reg,
        "apf_pgbouncer_clients",
        {"database": "ai_photo_studio", "state": "waiting"},
        3.0,
    )

    async def failing_query() -> list[dict[str, Any]]:
        await asyncio.sleep(0)
        raise ConnectionRefusedError("pgbouncer unreachable")

    degraded = await collect_pgbouncer_stats(registry=reg, query_fn=failing_query)
    assert degraded == {}


async def test_arq_four_queue_metrics_and_collector() -> None:
    """Verify all 4 ARQ queues publish independent depth and wait-time series."""
    reg = MetricsRegistry()

    class FakeRedis:
        def __init__(self, counts: dict[str, int]) -> None:
            self._counts = counts

        async def zcard(self, name: str) -> int:
            await asyncio.sleep(0)
            return self._counts.get(name, 0)

    expected_depths = {
        "q:io_cloud": 7,
        "q:local_cv": 2,
        "q:batch_item": 45,
        "q:control": 1,
    }
    depths = await collect_arq_queue_depths(FakeRedis(expected_depths), registry=reg)
    assert depths == expected_depths

    for idx, queue_name in enumerate(ARQ_QUEUE_NAMES, start=1):
        record_arq_queue_wait(queue_name, 0.05 * idx, registry=reg)
        _assert_sample(
            reg,
            "apf_arq_queue_depth",
            {"queue": queue_name},
            float(expected_depths[queue_name]),
        )
        _assert_sample(
            reg,
            "apf_arq_queue_wait_seconds_count",
            {"queue": queue_name},
            1.0,
        )

    record_arq_queue_depth("q:io_cloud", 3, registry=reg)
    _assert_sample(reg, "apf_arq_queue_depth", {"queue": "q:io_cloud"}, 3.0)

    class FailingRedis:
        async def zcard(self, name: str) -> int:
            _ = name
            await asyncio.sleep(0)
            raise RuntimeError("redis unavailable")

    assert await collect_arq_queue_depths(FailingRedis(), registry=reg) == {}


def test_provider_metrics_and_circuit_breaker_transitions() -> None:
    """Verify provider call outcomes, latency, and one-hot CB state transitions."""
    reg = MetricsRegistry()
    record_provider_call("flux-primary", "generate", "success", 0.85, registry=reg)
    record_provider_call("flux-primary", "generate", "timeout", 5.0, registry=reg)
    record_provider_call("flux-primary", "generate", "circuit_open", None, registry=reg)

    _assert_sample(
        reg,
        "apf_provider_requests_total",
        {"provider": "flux-primary", "task": "generate", "outcome": "success"},
        1.0,
    )
    _assert_sample(
        reg,
        "apf_provider_requests_total",
        {"provider": "flux-primary", "task": "generate", "outcome": "timeout"},
        1.0,
    )
    _assert_sample(
        reg,
        "apf_provider_requests_total",
        {"provider": "flux-primary", "task": "generate", "outcome": "circuit_open"},
        1.0,
    )
    _assert_sample(
        reg,
        "apf_provider_request_duration_seconds_count",
        {"provider": "flux-primary", "task": "generate"},
        2.0,
    )

    set_provider_circuit_breaker_state("flux-primary", "CLOSED", registry=reg)
    set_provider_circuit_breaker_state("flux-primary", "OPEN", registry=reg)
    set_provider_circuit_breaker_state("flux-primary", "HALF_OPEN", registry=reg)

    for state_name in CIRCUIT_BREAKER_STATES:
        expected = 1.0 if state_name == "HALF_OPEN" else 0.0
        _assert_sample(
            reg,
            "apf_provider_circuit_breaker_state",
            {"provider": "flux-primary", "state": state_name},
            expected,
        )

    _assert_sample(
        reg,
        "apf_provider_circuit_breaker_transitions_total",
        {"provider": "flux-primary", "from_state": "CLOSED", "to_state": "OPEN"},
        1.0,
    )
    _assert_sample(
        reg,
        "apf_provider_circuit_breaker_transitions_total",
        {"provider": "flux-primary", "from_state": "OPEN", "to_state": "HALF_OPEN"},
        1.0,
    )

    with pytest.raises(ValueError, match="Unsupported circuit breaker state"):
        set_provider_circuit_breaker_state("flux-primary", "BROKEN", registry=reg)


def test_memory_rss_and_pyvips_fallback() -> None:
    """Verify RSS reports positive bytes and pyvips handles presence and absence."""
    reg = MetricsRegistry()
    assert get_process_rss_bytes() > 0

    fake_pyvips = SimpleNamespace(vips_tracked_get_mem=lambda: 8_388_608)
    with patch.dict(sys.modules, {"pyvips": fake_pyvips}):
        rss, vips_mem = collect_memory_metrics("worker", registry=reg)
    assert rss > 0
    assert vips_mem == 8_388_608
    _assert_sample(reg, "apf_process_rss_bytes", {"process_role": "worker"}, float(rss))
    _assert_sample(
        reg, "apf_pyvips_cache_bytes", {"process_role": "worker"}, 8_388_608.0
    )

    with patch.dict(sys.modules, {"pyvips": None}):
        assert get_pyvips_cache_bytes() == 0


async def test_background_metrics_sampler_lifecycle() -> None:
    """Verify BackgroundMetricsSampler starts, collects, and stops cleanly."""
    reg = MetricsRegistry()
    sampler = BackgroundMetricsSampler(
        process_role="api",
        lag_interval_seconds=0.01,
        poll_interval_seconds=0.2,
        registry=reg,
    )
    sampler.start()
    try:
        await asyncio.sleep(0.03)
    finally:
        await sampler.stop()

    rss = _sample_value(reg, "apf_process_rss_bytes", {"process_role": "api"})
    assert rss is not None and rss > 0


async def _request_metrics_with_client_ip(
    app: FastAPI,
    client_ip: str,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """Send GET /metrics to an ASGI app with a controlled client IP address.

    Args:
        app: FastAPI application exposing ``/metrics``.
        client_ip: Simulated peer IP address.
        headers: Optional request headers.

    Returns:
        HTTPX response object.
    """
    transport = httpx.ASGITransport(app=app, client=(client_ip, 54321))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://api:8000"
    ) as client:
        return await client.get("/metrics", headers=headers or {})


async def test_metrics_endpoint_auth_and_cidr_security(tmp_path: Path) -> None:
    """Verify fail-closed /metrics CIDR allowlist, Bearer auth, and proxy trust."""
    reg = MetricsRegistry()
    reg.http_requests_total.labels(
        method="GET", route="/api/health", status_code="200"
    ).inc()

    app_with_token = FastAPI()
    app_with_token.include_router(
        create_metrics_router(
            registry=reg,
            bearer_token="secret-scrape-token",
            trust_proxy_headers=False,
        )
    )

    resp_public_no_auth = await _request_metrics_with_client_ip(
        app_with_token, "203.0.113.42"
    )
    assert resp_public_no_auth.status_code == 401
    assert "apf_" not in resp_public_no_auth.text
    assert "secret-scrape-token" not in resp_public_no_auth.text

    resp_spoofed = await _request_metrics_with_client_ip(
        app_with_token,
        "203.0.113.42",
        headers={"X-Forwarded-For": "10.0.1.25"},
    )
    assert resp_spoofed.status_code == 401
    assert "apf_" not in resp_spoofed.text

    resp_wrong_token = await _request_metrics_with_client_ip(
        app_with_token,
        "203.0.113.42",
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert resp_wrong_token.status_code == 401
    assert "apf_" not in resp_wrong_token.text

    resp_valid_token = await _request_metrics_with_client_ip(
        app_with_token,
        "203.0.113.42",
        headers={"Authorization": "Bearer secret-scrape-token"},
    )
    assert resp_valid_token.status_code == 200
    assert resp_valid_token.headers["content-type"].startswith("text/plain")
    assert "apf_http_requests_total" in resp_valid_token.text

    resp_internal_no_auth = await _request_metrics_with_client_ip(
        app_with_token, "10.0.1.25"
    )
    assert resp_internal_no_auth.status_code == 401
    assert "apf_" not in resp_internal_no_auth.text

    app_cidr_only = FastAPI()
    app_cidr_only.include_router(
        create_metrics_router(
            registry=reg,
            bearer_token=None,
            trust_proxy_headers=True,
        )
    )
    resp_forbidden = await _request_metrics_with_client_ip(
        app_cidr_only, "203.0.113.42"
    )
    assert resp_forbidden.status_code == 403
    assert "apf_" not in resp_forbidden.text

    resp_spoofed_xff = await _request_metrics_with_client_ip(
        app_cidr_only,
        "203.0.113.42",
        headers={"X-Forwarded-For": "10.0.1.25, 198.51.100.1"},
    )
    assert resp_spoofed_xff.status_code == 403
    assert "apf_" not in resp_spoofed_xff.text

    resp_internal_cidr = await _request_metrics_with_client_ip(
        app_cidr_only, "10.0.1.25"
    )
    assert resp_internal_cidr.status_code == 200
    assert resp_internal_cidr.headers["content-type"].startswith("text/plain")
    assert "apf_http_requests_total" in resp_internal_cidr.text

    fallback_cidrs = parse_allowed_cidrs("not-a-valid-cidr")
    assert len(fallback_cidrs) == 2
    assert str(fallback_cidrs[0]) == "127.0.0.1/32"
    assert parse_allowed_cidrs(()) == ()

    mp_dir = tmp_path / "prom_mp"
    mp_dir.mkdir()
    mp_payload, mp_content_type = render_prometheus_metrics(
        reg, multiproc_dir=str(mp_dir)
    )
    assert mp_content_type.startswith("text/plain")
    assert isinstance(mp_payload, bytes)


async def test_middleware_bounds_method_scope_and_skips_sse_duration() -> None:
    """Verify unknown HTTP verbs/scopes collapse and SSE streams skip duration."""
    reg = MetricsRegistry()
    app = FastAPI()
    app.add_middleware(MetricsMiddleware, registry=reg)

    @app.api_route("/api/custom", methods=["GET", "POST", "CUSTOMVERB"])
    def _custom() -> dict[str, str]:
        return {"ok": "true"}

    @app.get("/api/sessions/{session_id}/events")
    def _sse_events(session_id: str) -> Response:
        _ = session_id
        return Response(content="data: ping\n\n", media_type="text/event-stream")

    @app.get("/api/limited")
    def _limited() -> Response:
        return Response(
            status_code=429,
            headers={"X-RateLimit-Scope": "attacker-unbounded-scope"},
        )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        resp_verb = await client.request("CUSTOMVERB", "/api/custom")
        assert resp_verb.status_code == 200

        resp_sse = await client.get(
            "/api/sessions/123e4567-e89b-12d3-a456-426614174000/events"
        )
        assert resp_sse.status_code == 200

        resp_429 = await client.get("/api/limited")
        assert resp_429.status_code == 429

    _assert_sample(
        reg,
        "apf_http_requests_total",
        {"method": "OTHER", "route": "/api/custom", "status_code": "200"},
        1.0,
    )
    _assert_sample(
        reg,
        "apf_http_rate_limited_total",
        {"route": "/api/limited", "scope": "unknown"},
        1.0,
    )
    sse_duration_count = _sample_value(
        reg,
        "apf_http_request_duration_seconds_count",
        {
            "method": "GET",
            "route": "/api/sessions/{session_id}/events",
            "status_class": "2xx",
        },
    )
    assert sse_duration_count is None


async def test_arq_queue_depths_uses_redis_pipeline() -> None:
    """Verify ARQ queue depth polling batches all 4 zcard calls in 1 pipeline."""
    reg = MetricsRegistry()
    execute_calls = 0

    class FakePipeline:
        def __init__(self, counts: dict[str, int]) -> None:
            self._counts = counts
            self._keys: list[str] = []

        async def __aenter__(self) -> FakePipeline:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        def zcard(self, key: str) -> None:
            self._keys.append(key)

        async def execute(self) -> list[int]:
            nonlocal execute_calls
            execute_calls += 1
            return [self._counts.get(k, 0) for k in self._keys]

    class PipelinedRedis:
        def __init__(self, counts: dict[str, int]) -> None:
            self._counts = counts

        async def zcard(self, name: str) -> int:
            _ = name
            raise AssertionError("zcard should not be called directly when pipelined")

        def pipeline(self, *, transaction: bool = False) -> FakePipeline:
            assert transaction is False
            return FakePipeline(self._counts)

    expected = {
        "q:io_cloud": 4,
        "q:local_cv": 1,
        "q:batch_item": 9,
        "q:control": 0,
    }
    depths = await collect_arq_queue_depths(PipelinedRedis(expected), registry=reg)
    assert depths == expected
    assert execute_calls == 1
