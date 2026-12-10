"""Golden-signal Prometheus/OpenTelemetry observability metrics and collectors."""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field
import hmac
import ipaddress
import logging
import os
from pathlib import Path
import re
import resource
import sys
import time
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast
import weakref

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import JSONResponse
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
    multiprocess,
)
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncEngine

if TYPE_CHECKING:
    from collections.abc import (
        AsyncGenerator,
        Awaitable,
        Callable,
        Mapping,
        MutableMapping,
        Sequence,
    )

    ASGIApp = Callable[
        [
            MutableMapping[str, Any],
            Callable[[], Awaitable[MutableMapping[str, Any]]],
            Callable[[MutableMapping[str, Any]], Awaitable[None]],
        ],
        Awaitable[None],
    ]

logger = logging.getLogger(__name__)

# Bounded label vocabularies to prevent high-cardinality explosion.
UNMATCHED_ROUTE_LABEL = "__unmatched__"
HTTP_DURATION_BUCKETS: tuple[float, ...] = (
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
EVENTLOOP_LAG_BUCKETS_MS: tuple[float, ...] = (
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
ARQ_QUEUE_WAIT_BUCKETS_SECONDS: tuple[float, ...] = (
    0.01,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    15.0,
    30.0,
    60.0,
)
PROVIDER_DURATION_BUCKETS_SECONDS: tuple[float, ...] = (
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
    30.0,
    60.0,
    120.0,
)

ARQ_QUEUE_NAMES: tuple[str, ...] = (
    "q:io_cloud",
    "q:local_cv",
    "q:batch_item",
    "q:control",
)
CIRCUIT_BREAKER_STATES: tuple[str, ...] = ("CLOSED", "OPEN", "HALF_OPEN")
VALID_PROVIDER_OUTCOMES: frozenset[str] = frozenset(
    {"success", "error", "timeout", "circuit_open"}
)
VALID_SQL_OPERATIONS: frozenset[str] = frozenset(
    {"select", "insert", "update", "delete", "other"}
)
ALLOWED_HTTP_METHODS: frozenset[str] = frozenset(
    {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
)
ALLOWED_RATE_LIMIT_SCOPES: frozenset[str] = frozenset(
    {"api", "auth", "agent", "sse", "upload", "export", "batch", "pat", "unknown"}
)
LOOPBACK_METRICS_CIDRS: tuple[str, ...] = (
    "127.0.0.1/32",
    "::1/128",
)
DEFAULT_METRICS_ALLOWED_CIDRS: tuple[str, ...] = (
    "127.0.0.1/32",
    "::1/128",
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
)

_PYVIPS_IMPORT_ATTEMPTED: bool = False

_SQL_LEADING_COMMENTS_RE = re.compile(
    r"^(?:\s+|--[^\n]*(?:\n|$)|/\*.*?\*/)+", re.DOTALL
)
_SQL_FIRST_WORD_RE = re.compile(r"^([a-zA-Z]+)")

SQLOperation = Literal["select", "insert", "update", "delete", "other"]
CircuitBreakerState = Literal["CLOSED", "OPEN", "HALF_OPEN"]
ProviderOutcome = Literal["success", "error", "timeout", "circuit_open"]
IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network

_ATTACHED_ENGINES: weakref.WeakKeyDictionary[object, set[int]] = (
    weakref.WeakKeyDictionary()
)


@dataclass
class MetricsRegistry:
    """Isolated container holding all 21 APF golden-signal Prometheus metrics."""

    collector_registry: CollectorRegistry = field(default_factory=CollectorRegistry)
    http_request_duration_seconds: Histogram = field(init=False)
    http_requests_total: Counter = field(init=False)
    http_rate_limited_total: Counter = field(init=False)
    eventloop_lag_ms: Histogram = field(init=False)
    eventloop_lag_current_ms: Gauge = field(init=False)
    sse_active_connections: Gauge = field(init=False)
    redis_pubsub_connections: Gauge = field(init=False)
    db_pool_checked_out: Gauge = field(init=False)
    db_pool_overflow: Gauge = field(init=False)
    db_pool_size: Gauge = field(init=False)
    db_pool_timeout_total: Counter = field(init=False)
    pgbouncer_clients: Gauge = field(init=False)
    db_slow_queries_total: Counter = field(init=False)
    arq_queue_depth: Gauge = field(init=False)
    arq_queue_wait_seconds: Histogram = field(init=False)
    provider_requests_total: Counter = field(init=False)
    provider_request_duration_seconds: Histogram = field(init=False)
    provider_circuit_breaker_state: Gauge = field(init=False)
    provider_circuit_breaker_transitions_total: Counter = field(init=False)
    process_rss_bytes: Gauge = field(init=False)
    pyvips_cache_bytes: Gauge = field(init=False)
    _circuit_breaker_last_state: dict[str, str] = field(
        default_factory=dict, init=False, repr=False
    )

    def __post_init__(self) -> None:
        """Register all API, DB, Worker, Provider, and Memory metrics."""
        reg = self.collector_registry

        # API plane
        self.http_request_duration_seconds = Histogram(
            "apf_http_request_duration_seconds",
            "HTTP request latency in seconds",
            labelnames=("method", "route", "status_class"),
            buckets=HTTP_DURATION_BUCKETS,
            registry=reg,
        )
        self.http_requests_total = Counter(
            "apf_http_requests_total",
            "Total HTTP requests by method, normalized route, and status code",
            labelnames=("method", "route", "status_code"),
            registry=reg,
        )
        self.http_rate_limited_total = Counter(
            "apf_http_rate_limited_total",
            "Total HTTP 429 rate-limit rejections",
            labelnames=("route", "scope"),
            registry=reg,
        )
        self.eventloop_lag_ms = Histogram(
            "apf_eventloop_lag_ms",
            "Asyncio event loop scheduling drift in milliseconds",
            labelnames=("process_role",),
            buckets=EVENTLOOP_LAG_BUCKETS_MS,
            registry=reg,
        )
        self.eventloop_lag_current_ms = Gauge(
            "apf_eventloop_lag_current_ms",
            "Latest sampled asyncio event loop lag in milliseconds",
            labelnames=("process_role",),
            registry=reg,
        )
        self.sse_active_connections = Gauge(
            "apf_sse_active_connections",
            "Current open SSE client connections",
            labelnames=("node_id",),
            registry=reg,
        )
        self.redis_pubsub_connections = Gauge(
            "apf_redis_pubsub_connections",
            "Physical Redis Pub/Sub connections held by this node",
            labelnames=("node_id",),
            registry=reg,
        )

        # Database plane
        self.db_pool_checked_out = Gauge(
            "apf_db_pool_checked_out",
            "Checked-out SQLAlchemy pool connections",
            labelnames=("pool_name",),
            registry=reg,
        )
        self.db_pool_overflow = Gauge(
            "apf_db_pool_overflow",
            "Current SQLAlchemy pool overflow connections",
            labelnames=("pool_name",),
            registry=reg,
        )
        self.db_pool_size = Gauge(
            "apf_db_pool_size",
            "Configured SQLAlchemy pool capacity",
            labelnames=("pool_name",),
            registry=reg,
        )
        self.db_pool_timeout_total = Counter(
            "apf_db_pool_timeout_total",
            "Total SQLAlchemy PoolTimeoutError occurrences",
            labelnames=("pool_name",),
            registry=reg,
        )
        self.pgbouncer_clients = Gauge(
            "apf_pgbouncer_clients",
            "PgBouncer client connection counts by database and state",
            labelnames=("database", "state"),
            registry=reg,
        )
        self.db_slow_queries_total = Counter(
            "apf_db_slow_queries_total",
            "Total SQL queries exceeding slow_query_threshold_ms by SQL verb",
            labelnames=("operation",),
            registry=reg,
        )

        # Worker plane
        self.arq_queue_depth = Gauge(
            "apf_arq_queue_depth",
            "Current queued job count per ARQ queue",
            labelnames=("queue",),
            registry=reg,
        )
        self.arq_queue_wait_seconds = Histogram(
            "apf_arq_queue_wait_seconds",
            "Enqueue-to-worker-start wait duration in seconds per ARQ queue",
            labelnames=("queue",),
            buckets=ARQ_QUEUE_WAIT_BUCKETS_SECONDS,
            registry=reg,
        )

        # Provider plane
        self.provider_requests_total = Counter(
            "apf_provider_requests_total",
            "Total upstream vision provider requests by provider, task, and outcome",
            labelnames=("provider", "task", "outcome"),
            registry=reg,
        )
        self.provider_request_duration_seconds = Histogram(
            "apf_provider_request_duration_seconds",
            "Upstream vision provider request duration in seconds",
            labelnames=("provider", "task"),
            buckets=PROVIDER_DURATION_BUCKETS_SECONDS,
            registry=reg,
        )
        self.provider_circuit_breaker_state = Gauge(
            "apf_provider_circuit_breaker_state",
            "One-hot circuit breaker state (1=active, 0=inactive) per provider",
            labelnames=("provider", "state"),
            registry=reg,
        )
        self.provider_circuit_breaker_transitions_total = Counter(
            "apf_provider_circuit_breaker_transitions_total",
            "Total provider circuit breaker state transitions",
            labelnames=("provider", "from_state", "to_state"),
            registry=reg,
        )

        # Memory plane
        self.process_rss_bytes = Gauge(
            "apf_process_rss_bytes",
            "Process Resident Set Size (RSS) in bytes",
            labelnames=("process_role",),
            registry=reg,
        )
        self.pyvips_cache_bytes = Gauge(
            "apf_pyvips_cache_bytes",
            "pyvips tracked memory / cache usage in bytes (0 when unavailable)",
            labelnames=("process_role",),
            registry=reg,
        )


default_metrics = MetricsRegistry()


def normalize_route_label(scope: Mapping[str, Any]) -> str:
    """Extract the bounded FastAPI route template from an ASGI scope.

    Args:
        scope: ASGI connection scope dictionary.

    Returns:
        Matched route template (e.g. ``/api/sessions/{session_id}``) or
        ``__unmatched__`` when no route matched.
    """
    route = scope.get("route")
    if route is not None:
        route_path = getattr(route, "path", None)
        if isinstance(route_path, str) and route_path:
            return route_path
    return UNMATCHED_ROUTE_LABEL


def status_code_to_class(status_code: int) -> str:
    """Map an HTTP status code to a bounded status class label.

    Args:
        status_code: Numeric HTTP status code.

    Returns:
        Class label such as ``"2xx"``, ``"4xx"``, or ``"5xx"``.
    """
    if 100 <= status_code <= 599:
        return f"{status_code // 100}xx"
    return "unknown"


class MetricsMiddleware:
    """Low-overhead pure-ASGI middleware recording API plane golden signals."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        registry: MetricsRegistry | None = None,
        default_rate_limit_scope: str = "api",
    ) -> None:
        """Initialize the ASGI metrics middleware.

        Args:
            app: Downstream ASGI application.
            registry: Optional metrics registry (defaults to ``default_metrics``).
            default_rate_limit_scope: Fallback ``scope`` label for 429 responses
                when ``X-RateLimit-Scope`` is absent.
        """
        self.app = app
        self.registry = registry or default_metrics
        self.default_rate_limit_scope = default_rate_limit_scope

    async def __call__(
        self,
        scope: MutableMapping[str, Any],
        receive: Callable[[], Awaitable[MutableMapping[str, Any]]],
        send: Callable[[MutableMapping[str, Any]], Awaitable[None]],
    ) -> None:
        """Measure HTTP request latency, status code counts, and 429 rejections.

        Args:
            scope: ASGI request scope.
            receive: ASGI receive callable.
            send: ASGI send callable.
        """
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        status_code = 500
        rate_limit_scope = (
            self.default_rate_limit_scope
            if self.default_rate_limit_scope in ALLOWED_RATE_LIMIT_SCOPES
            else "unknown"
        )
        is_sse_response = False

        async def send_wrapper(message: MutableMapping[str, Any]) -> None:
            nonlocal status_code, rate_limit_scope, is_sse_response
            if message.get("type") == "http.response.start":
                raw_status = message.get("status")
                if isinstance(raw_status, int):
                    status_code = raw_status
                raw_headers = message.get("headers") or ()
                for key, value in raw_headers:
                    if not isinstance(key, bytes) or not isinstance(value, bytes):
                        continue
                    key_lower = key.lower()
                    if (
                        key_lower == b"content-type"
                        and b"text/event-stream" in value.lower()
                    ):
                        is_sse_response = True
                    elif (
                        status_code == status.HTTP_429_TOO_MANY_REQUESTS
                        and key_lower == b"x-ratelimit-scope"
                    ):
                        decoded = value.decode("latin-1").strip().lower()
                        if decoded:
                            rate_limit_scope = (
                                decoded
                                if decoded in ALLOWED_RATE_LIMIT_SCOPES
                                else "unknown"
                            )
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = max(0.0, time.perf_counter() - started)
            raw_method = str(scope.get("method", "OTHER")).upper()
            method = raw_method if raw_method in ALLOWED_HTTP_METHODS else "OTHER"
            route_label = normalize_route_label(scope)
            status_class = status_code_to_class(status_code)

            if not is_sse_response and not route_label.endswith("/events"):
                self.registry.http_request_duration_seconds.labels(
                    method=method,
                    route=route_label,
                    status_class=status_class,
                ).observe(elapsed)
            self.registry.http_requests_total.labels(
                method=method,
                route=route_label,
                status_code=str(status_code),
            ).inc()
            if status_code == status.HTTP_429_TOO_MANY_REQUESTS:
                self.registry.http_rate_limited_total.labels(
                    route=route_label,
                    scope=rate_limit_scope,
                ).inc()


def record_rate_limit_rejection(
    route: str,
    *,
    scope: str = "api",
    registry: MetricsRegistry | None = None,
) -> None:
    """Increment the HTTP 429 rate-limit rejection counter.

    Args:
        route: Normalized route label.
        scope: Rate-limit bucket scope (e.g. ``"api"``, ``"auth"``, ``"sse"``).
        registry: Optional metrics registry override.
    """
    target = registry or default_metrics
    target.http_rate_limited_total.labels(
        route=route or UNMATCHED_ROUTE_LABEL,
        scope=scope or "api",
    ).inc()


def increment_sse_connections(
    node_id: str = "default",
    *,
    registry: MetricsRegistry | None = None,
) -> None:
    """Increment active SSE connections for a node.

    Args:
        node_id: Logical API node identifier.
        registry: Optional metrics registry override.
    """
    target = registry or default_metrics
    target.sse_active_connections.labels(node_id=node_id).inc()


def decrement_sse_connections(
    node_id: str = "default",
    *,
    registry: MetricsRegistry | None = None,
) -> None:
    """Decrement active SSE connections for a node.

    Args:
        node_id: Logical API node identifier.
        registry: Optional metrics registry override.
    """
    target = registry or default_metrics
    target.sse_active_connections.labels(node_id=node_id).dec()


@contextlib.asynccontextmanager
async def track_sse_connection(
    node_id: str = "default",
    *,
    registry: MetricsRegistry | None = None,
) -> AsyncGenerator[None]:
    """Async context manager tracking an SSE client connection lifecycle.

    Args:
        node_id: Logical API node identifier.
        registry: Optional metrics registry override.

    Yields:
        Control to the active SSE streaming block.
    """
    increment_sse_connections(node_id=node_id, registry=registry)
    try:
        yield
    finally:
        decrement_sse_connections(node_id=node_id, registry=registry)


def set_redis_pubsub_connections(
    count: int,
    *,
    node_id: str = "default",
    registry: MetricsRegistry | None = None,
) -> None:
    """Set the current physical Redis Pub/Sub connection count for a node.

    Args:
        count: Number of open physical Redis Pub/Sub connections.
        node_id: Logical API node identifier.
        registry: Optional metrics registry override.
    """
    target = registry or default_metrics
    target.redis_pubsub_connections.labels(node_id=node_id).set(max(0, count))


class EventLoopLagMonitor:
    """Low-overhead asyncio background sampler measuring event loop scheduling lag."""

    def __init__(
        self,
        *,
        process_role: str = "api",
        interval_seconds: float = 0.1,
        registry: MetricsRegistry | None = None,
    ) -> None:
        """Configure the EventLoop lag sampler.

        Args:
            process_role: Role label (``"api"`` or ``"worker"``).
            interval_seconds: Sleep cadence in seconds (default ``0.1``).
            registry: Optional metrics registry override.
        """
        self.process_role = process_role
        self.interval_seconds = max(0.005, interval_seconds)
        self.registry = registry or default_metrics
        self._task: asyncio.Task[None] | None = None

    def start(self) -> asyncio.Task[None]:
        """Start the background lag monitoring task if not already running.

        Returns:
            Running asyncio Task handle.
        """
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(
                self._run_loop(),
                name=f"apf-eventloop-lag-{self.process_role}",
            )
        return self._task

    async def stop(self) -> None:
        """Cancel and cleanly await the background lag monitoring task."""
        task = self._task
        self._task = None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def sample_once(self) -> float:
        """Sleep for one interval and record the observed scheduling drift in ms.

        Returns:
            Measured event loop lag in milliseconds (``>= 0.0``).
        """
        loop = asyncio.get_running_loop()
        expected = loop.time() + self.interval_seconds
        await asyncio.sleep(self.interval_seconds)
        lag_ms = max(0.0, (loop.time() - expected) * 1000.0)
        self.registry.eventloop_lag_ms.labels(process_role=self.process_role).observe(
            lag_ms
        )
        self.registry.eventloop_lag_current_ms.labels(
            process_role=self.process_role
        ).set(lag_ms)
        return lag_ms

    async def _run_loop(self) -> None:
        """Continuously sample event loop lag until cancelled."""
        while True:
            await self.sample_once()


# ---------------------------------------------------------------------------
# Database & PgBouncer observability (Task 1.2)
# ---------------------------------------------------------------------------


def classify_sql_operation(statement: str) -> SQLOperation:
    """Classify a SQL statement into a bounded verb label without leaking SQL text.

    Args:
        statement: Raw SQL statement string.

    Returns:
        One of ``select``, ``insert``, ``update``, ``delete``, or ``other``.
    """
    cleaned = _SQL_LEADING_COMMENTS_RE.sub("", statement or "")
    match = _SQL_FIRST_WORD_RE.match(cleaned)
    if match is None:
        return "other"
    verb = match.group(1).lower()
    if verb in VALID_SQL_OPERATIONS:
        return cast("SQLOperation", verb)
    return "other"


def update_sqlalchemy_pool_metrics(
    pool: object,
    *,
    pool_name: str = "primary",
    registry: MetricsRegistry | None = None,
) -> None:
    """Refresh SQLAlchemy pool utilization gauges from a pool instance.

    Args:
        pool: SQLAlchemy ``Pool`` object exposing ``checkedout``, ``overflow``,
            and ``size`` callables.
        pool_name: Logical pool label (e.g. ``"primary"`` or ``"worker"``).
        registry: Optional metrics registry override.
    """
    target = registry or default_metrics
    checked_out_fn = getattr(pool, "checkedout", None)
    overflow_fn = getattr(pool, "overflow", None)
    size_fn = getattr(pool, "size", None)

    if callable(checked_out_fn):
        with contextlib.suppress(Exception):
            raw_checked = checked_out_fn()
            if isinstance(raw_checked, int | float):
                target.db_pool_checked_out.labels(pool_name=pool_name).set(
                    max(0.0, float(raw_checked))
                )
    if callable(overflow_fn):
        with contextlib.suppress(Exception):
            raw_overflow = overflow_fn()
            if isinstance(raw_overflow, int | float):
                target.db_pool_overflow.labels(pool_name=pool_name).set(
                    max(0.0, float(raw_overflow))
                )
    if callable(size_fn):
        with contextlib.suppress(Exception):
            raw_size = size_fn()
            if isinstance(raw_size, int | float):
                target.db_pool_size.labels(pool_name=pool_name).set(
                    max(0.0, float(raw_size))
                )


def record_db_pool_timeout(
    pool_name: str = "primary",
    *,
    registry: MetricsRegistry | None = None,
) -> None:
    """Increment the SQLAlchemy ``PoolTimeoutError`` counter.

    Args:
        pool_name: Logical pool label.
        registry: Optional metrics registry override.
    """
    target = registry or default_metrics
    target.db_pool_timeout_total.labels(pool_name=pool_name).inc()


def attach_sqlalchemy_metrics(
    engine: AsyncEngine | Engine,
    *,
    pool_name: str = "primary",
    slow_query_threshold_ms: float = 200.0,
    registry: MetricsRegistry | None = None,
) -> None:
    """Attach pool utilization and slow-query SQLAlchemy listeners to an engine.

    Idempotent per ``(engine, registry)`` pair so repeated calls never register
    duplicate listeners.

    Args:
        engine: SQLAlchemy ``AsyncEngine`` or sync ``Engine``.
        pool_name: Logical pool label (default ``"primary"``).
        slow_query_threshold_ms: Threshold in milliseconds above which queries
            increment ``apf_db_slow_queries_total``.
        registry: Optional metrics registry override.
    """
    target = registry or default_metrics
    sync_engine = engine.sync_engine if isinstance(engine, AsyncEngine) else engine
    if not isinstance(sync_engine, Engine):
        return
    reg_key = id(target)

    attached = _ATTACHED_ENGINES.get(sync_engine)
    if attached is not None and reg_key in attached:
        return
    if attached is None:
        attached = set()
        _ATTACHED_ENGINES[sync_engine] = attached
    attached.add(reg_key)

    def _on_pool_event(*_args: object, **_kwargs: object) -> None:
        update_sqlalchemy_pool_metrics(
            sync_engine.pool, pool_name=pool_name, registry=target
        )

    def _before_cursor_execute(
        _conn: object,
        _cursor: object,
        _statement: str,
        _parameters: object,
        context: object,
        _executemany: bool,
    ) -> None:
        if context is not None:
            with contextlib.suppress(AttributeError, TypeError):
                cast("Any", context)._apf_query_start_time = time.perf_counter()

    def _after_cursor_execute(
        _conn: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        context: object,
        _executemany: bool,
    ) -> None:
        started = (
            getattr(context, "_apf_query_start_time", None)
            if context is not None
            else None
        )
        if not isinstance(started, float):
            return
        with contextlib.suppress(AttributeError, TypeError):
            del cast("Any", context)._apf_query_start_time
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        if elapsed_ms >= slow_query_threshold_ms:
            operation = classify_sql_operation(statement)
            target.db_slow_queries_total.labels(operation=operation).inc()

    def _on_handle_error(exception_context: object) -> None:
        exec_ctx: Any = getattr(exception_context, "execution_context", None)
        if exec_ctx is not None:
            with contextlib.suppress(AttributeError, TypeError):
                del exec_ctx._apf_query_start_time

    event.listen(sync_engine, "connect", _on_pool_event)
    event.listen(sync_engine, "checkout", _on_pool_event)
    event.listen(sync_engine, "checkin", _on_pool_event)
    event.listen(sync_engine, "before_cursor_execute", _before_cursor_execute)
    event.listen(sync_engine, "after_cursor_execute", _after_cursor_execute)
    event.listen(sync_engine, "handle_error", _on_handle_error)

    # Emit initial pool capacity immediately.
    update_sqlalchemy_pool_metrics(
        sync_engine.pool, pool_name=pool_name, registry=target
    )


def parse_pgbouncer_pools(
    rows: Sequence[Mapping[str, Any]],
) -> dict[str, tuple[int, int]]:
    """Aggregate ``SHOW POOLS`` rows into ``{database: (cl_active, cl_waiting)}``.

    Args:
        rows: Sequence of row mappings returned by PgBouncer ``SHOW POOLS``.

    Returns:
        Dictionary mapping each database name to ``(active_clients, waiting_clients)``.
    """
    totals: dict[str, tuple[int, int]] = {}
    for row in rows:
        database = str(row.get("database") or "unknown").strip() or "unknown"
        try:
            active = max(0, int(row.get("cl_active", 0)))
        except (TypeError, ValueError):
            active = 0
        try:
            waiting = max(0, int(row.get("cl_waiting", 0)))
        except (TypeError, ValueError):
            waiting = 0
        prev_active, prev_waiting = totals.get(database, (0, 0))
        totals[database] = (prev_active + active, prev_waiting + waiting)
    return totals


class _PgBouncerStatsClient:
    """Persistent asyncpg client for PgBouncer ``SHOW POOLS`` polling."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._conn: Any | None = None

    async def query_pools(
        self, timeout_seconds: float = 1.0
    ) -> list[Mapping[str, Any]]:
        """Execute ``SHOW POOLS`` reusing a persistent connection.

        Args:
            timeout_seconds: Connection and query timeout in seconds.

        Returns:
            List of row mappings from ``SHOW POOLS``.
        """
        import asyncpg

        conn = self._conn
        if conn is None or conn.is_closed():
            conn = await asyncio.wait_for(
                asyncpg.connect(dsn=self._dsn),
                timeout=timeout_seconds,
            )
            self._conn = conn
        try:
            records = await conn.fetch("SHOW POOLS", timeout=timeout_seconds)
            return [dict(rec) for rec in records]
        except Exception:
            await self.close()
            raise

    async def close(self) -> None:
        """Close the persistent PgBouncer connection if open."""
        conn = self._conn
        self._conn = None
        if conn is not None:
            with contextlib.suppress(Exception):
                await conn.close()


async def _default_pgbouncer_show_pools(
    dsn: str, timeout_seconds: float
) -> list[Mapping[str, Any]]:
    """Execute ``SHOW POOLS`` against the PgBouncer admin database via asyncpg.

    Args:
        dsn: PostgreSQL/PgBouncer admin DSN.
        timeout_seconds: Connection and query timeout in seconds.

    Returns:
        List of row mappings from ``SHOW POOLS``.
    """
    import asyncpg

    conn = await asyncio.wait_for(
        asyncpg.connect(dsn=dsn),
        timeout=timeout_seconds,
    )
    try:
        records = await conn.fetch("SHOW POOLS", timeout=timeout_seconds)
        return [dict(rec) for rec in records]
    finally:
        await conn.close()


async def collect_pgbouncer_stats(
    dsn: str | None = None,
    *,
    registry: MetricsRegistry | None = None,
    timeout_seconds: float = 1.0,
    query_fn: Callable[[], Awaitable[Sequence[Mapping[str, Any]]]] | None = None,
) -> dict[str, tuple[int, int]]:
    """Collect PgBouncer ``cl_active`` and ``cl_waiting`` metrics with fault isolation.

    Args:
        dsn: Optional PgBouncer admin database DSN (ignored when ``query_fn``
            is supplied).
        registry: Optional metrics registry override.
        timeout_seconds: Strict async timeout in seconds (default ``1.0``).
        query_fn: Optional injectable async callable returning ``SHOW POOLS`` rows.

    Returns:
        Aggregated ``{database: (active, waiting)}`` map, or ``{}`` on failure.
    """
    target = registry or default_metrics
    if query_fn is None and not dsn:
        return {}

    try:
        if query_fn is not None:
            rows = await asyncio.wait_for(query_fn(), timeout=timeout_seconds)
        else:
            assert dsn is not None
            rows = await asyncio.wait_for(
                _default_pgbouncer_show_pools(dsn, timeout_seconds),
                timeout=timeout_seconds,
            )
    except Exception:
        logger.warning("PgBouncer SHOW POOLS collection failed; degrading gracefully")
        return {}

    aggregated = parse_pgbouncer_pools(rows)
    for database, (active, waiting) in aggregated.items():
        target.pgbouncer_clients.labels(database=database, state="active").set(active)
        target.pgbouncer_clients.labels(database=database, state="waiting").set(waiting)
    return aggregated


# ---------------------------------------------------------------------------
# Worker 4-Queue, Provider Circuit-Breaker & Memory Telemetry (Task 1.3)
# ---------------------------------------------------------------------------


def record_arq_queue_depth(
    queue: str,
    depth: int,
    *,
    registry: MetricsRegistry | None = None,
) -> None:
    """Update the depth gauge for one ARQ queue.

    Args:
        queue: ARQ queue name (e.g. ``q:io_cloud``, ``q:local_cv``,
            ``q:batch_item``, ``q:control``).
        depth: Current number of queued jobs.
        registry: Optional metrics registry override.
    """
    target = registry or default_metrics
    target.arq_queue_depth.labels(queue=queue).set(max(0, depth))


def record_arq_queue_wait(
    queue: str,
    wait_seconds: float,
    *,
    registry: MetricsRegistry | None = None,
) -> None:
    """Observe enqueue-to-worker-start queueing latency for an ARQ queue.

    Args:
        queue: ARQ queue name.
        wait_seconds: Elapsed wait time in seconds.
        registry: Optional metrics registry override.
    """
    target = registry or default_metrics
    target.arq_queue_wait_seconds.labels(queue=queue).observe(max(0.0, wait_seconds))


class _AsyncZCardClient(Protocol):
    """Minimal async Redis protocol required for ARQ queue depth polling."""

    def zcard(self, name: str) -> Awaitable[int]:
        """Return cardinality of a Redis sorted set."""
        ...


async def collect_arq_queue_depths(
    redis_client: _AsyncZCardClient | None,
    *,
    queues: Sequence[str] = ARQ_QUEUE_NAMES,
    registry: MetricsRegistry | None = None,
    timeout_seconds: float = 1.0,
) -> dict[str, int]:
    """Poll ARQ sorted-set depths for all configured queues with strict timeout.

    Args:
        redis_client: Async Redis client exposing ``zcard``.
        queues: Sequence of ARQ queue names to inspect.
        registry: Optional metrics registry override.
        timeout_seconds: Strict total timeout in seconds.

    Returns:
        Dictionary mapping each polled queue name to its integer depth.
    """
    target = registry or default_metrics
    if redis_client is None:
        return {}

    async def _poll_all() -> dict[str, int]:
        depths: dict[str, int] = {}
        queue_list = tuple(queues)
        if not queue_list:
            return depths

        pipeline_fn = cast(
            "Callable[..., Any] | None", getattr(redis_client, "pipeline", None)
        )
        if callable(pipeline_fn):
            async with pipeline_fn(transaction=False) as pipe:
                for queue_name in queue_list:
                    pipe.zcard(queue_name)
                raw_depths = await pipe.execute()
        else:
            raw_depths = await asyncio.gather(
                *(redis_client.zcard(queue_name) for queue_name in queue_list)
            )

        for queue_name, raw_depth in zip(queue_list, raw_depths, strict=True):
            depth = max(0, int(raw_depth))
            depths[queue_name] = depth
            target.arq_queue_depth.labels(queue=queue_name).set(depth)
        return depths

    try:
        return await asyncio.wait_for(_poll_all(), timeout=timeout_seconds)
    except Exception:
        logger.warning("ARQ queue depth collection failed; degrading gracefully")
        return {}


def record_provider_call(
    provider: str,
    task: str,
    outcome: str,
    duration_seconds: float | None = None,
    *,
    registry: MetricsRegistry | None = None,
) -> None:
    """Record an upstream vision provider call outcome and optional latency.

    Args:
        provider: Provider identifier (e.g. ``"flux-primary"``).
        task: Vision task name (e.g. ``"generate"``, ``"inpaint"``).
        outcome: Call outcome (``success``, ``error``, ``timeout``, ``circuit_open``).
        duration_seconds: Optional elapsed call latency in seconds.
        registry: Optional metrics registry override.
    """
    target = registry or default_metrics
    normalized_outcome = outcome if outcome in VALID_PROVIDER_OUTCOMES else "error"
    target.provider_requests_total.labels(
        provider=provider,
        task=task,
        outcome=normalized_outcome,
    ).inc()
    if duration_seconds is not None:
        target.provider_request_duration_seconds.labels(
            provider=provider,
            task=task,
        ).observe(max(0.0, duration_seconds))


def set_provider_circuit_breaker_state(
    provider: str,
    state: str,
    *,
    previous_state: str | None = None,
    registry: MetricsRegistry | None = None,
) -> None:
    """Set one-hot circuit breaker state gauge and record state transitions.

    Args:
        provider: Provider identifier.
        state: New circuit breaker state (``CLOSED``, ``OPEN``, ``HALF_OPEN``).
        previous_state: Optional explicit prior state; when omitted, the last
            recorded state in ``registry`` is used to detect transitions.
        registry: Optional metrics registry override.

    Raises:
        ValueError: If ``state`` is not one of ``CLOSED``, ``OPEN``, ``HALF_OPEN``.
    """
    normalized = state.strip().upper()
    if normalized not in CIRCUIT_BREAKER_STATES:
        raise ValueError(
            f"Unsupported circuit breaker state '{state}'; "
            f"expected one of {CIRCUIT_BREAKER_STATES}"
        )

    target = registry or default_metrics
    for candidate in CIRCUIT_BREAKER_STATES:
        target.provider_circuit_breaker_state.labels(
            provider=provider,
            state=candidate,
        ).set(1.0 if candidate == normalized else 0.0)

    prior = (
        previous_state.strip().upper()
        if previous_state is not None
        else target._circuit_breaker_last_state.get(provider)
    )
    if prior in CIRCUIT_BREAKER_STATES and prior != normalized:
        target.provider_circuit_breaker_transitions_total.labels(
            provider=provider,
            from_state=prior,
            to_state=normalized,
        ).inc()

    target._circuit_breaker_last_state[provider] = normalized


def get_process_rss_bytes() -> int:
    """Read current process Resident Set Size (RSS) in bytes.

    Uses ``/proc/self/statm`` on Linux and falls back to ``resource.getrusage``
    (normalizing macOS bytes vs Linux KiB).

    Returns:
        Positive integer RSS byte count (or ``0`` if unreadable).
    """
    statm_path = Path("/proc/self/statm")
    if statm_path.is_file():
        with contextlib.suppress(OSError, ValueError):
            parts = statm_path.read_text(encoding="utf-8").split()
            if len(parts) >= 2:
                rss_pages = int(parts[1])
                page_size = os.sysconf("SC_PAGE_SIZE")
                if rss_pages > 0 and page_size > 0:
                    return rss_pages * page_size

    usage = resource.getrusage(resource.RUSAGE_SELF)
    raw_rss = int(usage.ru_maxrss)
    if raw_rss <= 0:
        return 0
    if sys.platform == "darwin":
        return raw_rss
    return raw_rss * 1024


def get_pyvips_cache_bytes() -> int:
    """Read ``pyvips`` tracked memory in bytes, returning ``0`` when unavailable.

    Returns:
        Non-negative tracked byte count from ``pyvips``, or ``0`` if ``pyvips``
        is not installed or raises an error.
    """
    global _PYVIPS_IMPORT_ATTEMPTED
    if "pyvips" in sys.modules:
        pyvips_mod = sys.modules["pyvips"]
        if pyvips_mod is None:
            return 0
    elif _PYVIPS_IMPORT_ATTEMPTED:
        return 0
    else:
        _PYVIPS_IMPORT_ATTEMPTED = True
        try:
            import pyvips as pyvips_mod
        except Exception:
            return 0

    try:
        tracked_fn = getattr(pyvips_mod, "vips_tracked_get_mem", None)
        if callable(tracked_fn):
            value = tracked_fn()
            if isinstance(value, int | float):
                return max(0, int(value))
    except Exception:
        return 0
    return 0


def collect_memory_metrics(
    process_role: str = "api",
    *,
    registry: MetricsRegistry | None = None,
) -> tuple[int, int]:
    """Sample process RSS and ``pyvips`` cache memory gauges.

    Args:
        process_role: Role label (``"api"`` or ``"worker"``).
        registry: Optional metrics registry override.

    Returns:
        Tuple ``(rss_bytes, pyvips_bytes)``.
    """
    target = registry or default_metrics
    rss_bytes = get_process_rss_bytes()
    pyvips_bytes = get_pyvips_cache_bytes()
    target.process_rss_bytes.labels(process_role=process_role).set(rss_bytes)
    target.pyvips_cache_bytes.labels(process_role=process_role).set(pyvips_bytes)
    return rss_bytes, pyvips_bytes


class BackgroundMetricsSampler:
    """Lifecycle manager for EventLoop lag and periodic memory/queue/PgBouncer tasks."""

    def __init__(
        self,
        *,
        process_role: str = "api",
        lag_interval_seconds: float = 0.1,
        poll_interval_seconds: float = 5.0,
        registry: MetricsRegistry | None = None,
        redis_client_getter: Callable[[], Any] | None = None,
        pgbouncer_dsn: str | None = None,
        queues: Sequence[str] = ARQ_QUEUE_NAMES,
    ) -> None:
        """Configure periodic background telemetry collectors.

        Args:
            process_role: Role label (``"api"`` or ``"worker"``).
            lag_interval_seconds: EventLoop lag sampling cadence in seconds.
            poll_interval_seconds: Memory / queue / PgBouncer polling cadence.
            registry: Optional metrics registry override.
            redis_client_getter: Optional callable returning an async Redis client
                for polling ARQ queue depths.
            pgbouncer_dsn: Optional PgBouncer admin DSN for ``SHOW POOLS`` polling.
            queues: ARQ queue names to poll when ``redis_client_getter`` is set.
        """
        self.process_role = process_role
        self.poll_interval_seconds = max(0.2, poll_interval_seconds)
        self.registry = registry or default_metrics
        self._redis_client_getter = redis_client_getter
        self._pgbouncer_dsn = pgbouncer_dsn
        self._pgbouncer_client: _PgBouncerStatsClient | None = (
            _PgBouncerStatsClient(pgbouncer_dsn) if pgbouncer_dsn else None
        )
        self._queues = tuple(queues)
        self._lag_monitor = EventLoopLagMonitor(
            process_role=process_role,
            interval_seconds=lag_interval_seconds,
            registry=self.registry,
        )
        self._poll_task: asyncio.Task[None] | None = None

    def start(self) -> None:
        """Start the EventLoop lag monitor and periodic telemetry sampler."""
        self._lag_monitor.start()
        if self._poll_task is None or self._poll_task.done():
            self._poll_task = asyncio.create_task(
                self._poll_loop(),
                name=f"apf-metrics-poller-{self.process_role}",
            )

    async def stop(self) -> None:
        """Stop all background telemetry tasks cleanly."""
        await self._lag_monitor.stop()
        poll_task = self._poll_task
        self._poll_task = None
        if poll_task is not None:
            poll_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await poll_task
        if self._pgbouncer_client is not None:
            await self._pgbouncer_client.close()

    async def _poll_loop(self) -> None:
        """Periodically collect memory, ARQ queue depth, and PgBouncer metrics."""
        while True:
            await asyncio.to_thread(
                collect_memory_metrics,
                process_role=self.process_role,
                registry=self.registry,
            )
            if self._redis_client_getter is not None:
                try:
                    client = self._redis_client_getter()
                except Exception:
                    client = None
                if client is not None:
                    await collect_arq_queue_depths(
                        client,
                        queues=self._queues,
                        registry=self.registry,
                    )
            if self._pgbouncer_client is not None:
                await collect_pgbouncer_stats(
                    registry=self.registry,
                    query_fn=self._pgbouncer_client.query_pools,
                )
            await asyncio.sleep(self.poll_interval_seconds)


# ---------------------------------------------------------------------------
# Fail-closed /metrics endpoint & multiprocess exposition (Task 1.4)
# ---------------------------------------------------------------------------


def parse_allowed_cidrs(cidrs: Sequence[str] | str) -> tuple[IPNetwork, ...]:
    """Parse CIDR strings into validated IPv4/IPv6 network objects.

    Invalid CIDR entries are logged and ignored. If non-empty input yields zero
    valid networks, falls back to loopback-only networks (``127.0.0.1/32``,
    ``::1/128``) so malformed configuration never crashes startup or opens
    public access.

    Args:
        cidrs: Sequence of CIDR strings or a comma-separated string.

    Returns:
        Tuple of parsed network objects.
    """
    raw_items: Sequence[str]
    if isinstance(cidrs, str):
        raw_items = [item.strip() for item in cidrs.split(",") if item.strip()]
    else:
        raw_items = [item.strip() for item in cidrs if item.strip()]

    networks: list[IPNetwork] = []
    for item in raw_items:
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            logger.warning(
                "Ignoring invalid CIDR entry in METRICS_ALLOWED_CIDRS: %r", item
            )

    if raw_items and not networks:
        logger.warning(
            "No valid CIDRs found in METRICS_ALLOWED_CIDRS; "
            "falling back to loopback only"
        )
        return tuple(
            ipaddress.ip_network(item, strict=False) for item in LOOPBACK_METRICS_CIDRS
        )
    return tuple(networks)


def _extract_client_ip(request: Request, *, trust_proxy_headers: bool) -> str | None:
    """Resolve the client IP address from the ASGI peer address.

    Client-supplied ``X-Forwarded-For`` headers are never parsed directly here
    to prevent leftmost IP spoofing; reverse-proxy IP resolution must be
    performed by Uvicorn ``--proxy-headers`` against ``--forwarded-allow-ips``.

    Args:
        request: Incoming FastAPI request.
        trust_proxy_headers: Retained for backwards compatibility (ignored for
            manual XFF parsing).

    Returns:
        Client IP string if available, otherwise ``None``.
    """
    _ = trust_proxy_headers
    if request.client is not None and request.client.host:
        return request.client.host.strip()
    return None


def _is_ip_in_cidrs(client_ip: str | None, networks: Sequence[IPNetwork]) -> bool:
    """Check whether a client IP belongs to any allowlisted CIDR network.

    Args:
        client_ip: Candidate IP address string.
        networks: Allowlisted IPv4/IPv6 networks.

    Returns:
        True if ``client_ip`` parses cleanly and matches at least one network.
    """
    if not client_ip or not networks:
        return False
    try:
        parsed = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    return any(parsed in network for network in networks)


def _extract_bearer_token(request: Request) -> str | None:
    """Extract a Bearer token from the ``Authorization`` header if present.

    Args:
        request: Incoming FastAPI request.

    Returns:
        Token string when ``Authorization: Bearer <token>`` is present, else None.
    """
    auth_header = request.headers.get("authorization")
    if not auth_header:
        return None
    parts = auth_header.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return ""
    return parts[1].strip()


def render_prometheus_metrics(
    registry: MetricsRegistry | None = None,
    *,
    multiproc_dir: str | None = None,
) -> tuple[bytes, str]:
    """Serialize metrics to Prometheus exposition format.

    Automatically aggregates across worker processes via ``MultiProcessCollector``
    when ``multiproc_dir`` (or ``PROMETHEUS_MULTIPROC_DIR``) points to an
    existing directory.

    Args:
        registry: Optional metrics registry override.
        multiproc_dir: Optional explicit multiprocess directory override.

    Returns:
        Tuple ``(payload_bytes, content_type)``.
    """
    resolved_dir = (
        multiproc_dir
        if multiproc_dir is not None
        else os.environ.get("PROMETHEUS_MULTIPROC_DIR")
    )
    if resolved_dir and Path(resolved_dir).is_dir():
        mp_registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(mp_registry, path=resolved_dir)
        return generate_latest(mp_registry), CONTENT_TYPE_LATEST

    target = registry or default_metrics
    return generate_latest(target.collector_registry), CONTENT_TYPE_LATEST


def create_metrics_router(
    *,
    registry: MetricsRegistry | None = None,
    bearer_token: str | None = None,
    allowed_cidrs: Sequence[str] | str = DEFAULT_METRICS_ALLOWED_CIDRS,
    trust_proxy_headers: bool = False,
    multiproc_dir: str | None = None,
    path: str = "/metrics",
) -> APIRouter:
    """Build a fail-closed FastAPI router exposing ``GET /metrics``.

    Intended for direct internal Prometheus scraping at ``http://api:8000/metrics``
    (bypassing public Nginx ``location /``). Access is granted only when either
    the ``Authorization: Bearer`` token matches ``bearer_token`` via constant-time
    ``hmac.compare_digest`` OR the client IP matches ``allowed_cidrs``.

    Args:
        registry: Optional metrics registry override.
        bearer_token: Optional secret token for Bearer authentication.
        allowed_cidrs: Allowlisted internal CIDR ranges.
        trust_proxy_headers: Whether to read ``X-Forwarded-For`` for client IP.
        multiproc_dir: Optional explicit ``PROMETHEUS_MULTIPROC_DIR`` override.
        path: Route path to mount (default ``"/metrics"``).

    Returns:
        Configured FastAPI ``APIRouter`` exposing ``GET /metrics``.
    """
    target = registry or default_metrics
    parsed_networks = parse_allowed_cidrs(allowed_cidrs)
    expected_token = bearer_token.strip() if bearer_token else None

    router = APIRouter(include_in_schema=False)

    @router.get(path)
    async def metrics_endpoint(request: Request) -> Response:
        """Serve Prometheus exposition text to authorized internal scrapers.

        Args:
            request: Incoming FastAPI request.

        Returns:
            Prometheus text exposition response (200) or fail-closed 401/403.
        """
        provided_token = _extract_bearer_token(request)
        if expected_token:
            if provided_token is None:
                return JSONResponse(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    content={"detail": "Authentication required for metrics endpoint"},
                    headers={"WWW-Authenticate": "Bearer"},
                )
            if hmac.compare_digest(
                provided_token.encode("utf-8"),
                expected_token.encode("utf-8"),
            ):
                payload, content_type = await asyncio.to_thread(
                    render_prometheus_metrics,
                    target,
                    multiproc_dir=multiproc_dir,
                )
                return Response(
                    content=payload,
                    status_code=status.HTTP_200_OK,
                    media_type=content_type,
                )
            return JSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={"detail": "Invalid metrics authentication credentials"},
                headers={"WWW-Authenticate": "Bearer"},
            )

        client_ip = _extract_client_ip(request, trust_proxy_headers=trust_proxy_headers)
        if _is_ip_in_cidrs(client_ip, parsed_networks):
            payload, content_type = await asyncio.to_thread(
                render_prometheus_metrics,
                target,
                multiproc_dir=multiproc_dir,
            )
            return Response(
                content=payload,
                status_code=status.HTTP_200_OK,
                media_type=content_type,
            )

        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"detail": "Metrics access forbidden from this network"},
        )

    return router
