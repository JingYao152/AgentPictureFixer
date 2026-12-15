"""FastAPI application initialization, middleware assembly, and route registration."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import logging
import os
from typing import TYPE_CHECKING, cast

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.routing import Route

from app.agent import llm_factory
from app.api import (
    agent_router,
    assets_router,
    auth_router,
    batch_router,
    brand_kits_router,
    events_router,
    execution_trace_router,
    export_presets_router,
    export_router,
    marketing_templates_router,
    plans_router,
    providers_router,
    segmentation_router,
    selection_router,
    sessions_router,
    style_presets_router,
    tool_runs_router,
    usage_router,
)
from app.core.config import settings
from app.core.database import engine
from app.core.errors import AppError, ErrorCode
from app.core.metrics import (
    DEFAULT_METRICS_ALLOWED_CIDRS,
    BackgroundMetricsSampler,
    MetricsMiddleware,
    create_metrics_router,
    record_db_pool_timeout,
)
from app.core.rate_limit import RateLimitMiddleware
from app.mcp.server import mcp_http_app, mcp_session_manager
from app.schemas.auth import MessageResponse
from app.services.image_svc import configure_pyvips_runtime
from app.services.queue_svc import (
    close_queue_connections,
    get_cache_redis_client,
    get_redis_client,
    get_sse_multiplexer,
)
from app.services.sam_embedding_svc import close_sam_embedding_clients
from app.services.storage_svc import storage_service

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable

logger = logging.getLogger(__name__)

HEALTH_READY_TIMEOUT_SECONDS = 2.0


class HealthLiveResponse(BaseModel):
    """Zero-I/O process liveness probe payload."""

    model_config = ConfigDict(extra="forbid")

    status: str = Field(default="ok", description="Liveness status")


class HealthReadyResponse(BaseModel):
    """Dependency readiness probe payload."""

    model_config = ConfigDict(extra="forbid")

    status: str = Field(description="Overall readiness status")
    checks: dict[str, str] = Field(
        default_factory=dict,
        description="Per-dependency probe results (ok, timeout, error, draining)",
    )


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncGenerator[None]:
    """Manage application startup hooks, SSE multiplexer, and graceful shutdown.

    Args:
        application: FastAPI application instance.

    Yields:
        Execution control while application is serving requests.
    """
    shutdown_event = asyncio.Event()
    application.state.shutdown_event = shutdown_event
    sse_multiplexer = get_sse_multiplexer()
    sse_multiplexer.bind_shutdown_event(shutdown_event)
    application.state.sse_multiplexer = sse_multiplexer
    metrics_sampler = BackgroundMetricsSampler(
        process_role="api",
        pgbouncer_dsn=os.getenv("PGBOUNCER_ADMIN_DSN"),
    )
    application.state.metrics_sampler = metrics_sampler

    try:
        configure_pyvips_runtime()
        await storage_service.startup()
        await llm_factory.startup()
        await sse_multiplexer.start()
        metrics_sampler.start()
        async with mcp_session_manager.run():
            yield
    finally:
        shutdown_event.set()
        for step_name, coro in (
            ("metrics_sampler.stop", metrics_sampler.stop()),
            ("sse_multiplexer.stop", sse_multiplexer.stop()),
            ("llm_factory.shutdown", llm_factory.shutdown()),
            ("storage_service.shutdown", storage_service.shutdown()),
            ("close_sam_embedding_clients", close_sam_embedding_clients()),
            ("close_queue_connections", close_queue_connections()),
            ("engine.dispose", engine.dispose()),
        ):
            try:
                await coro
            except Exception:
                logger.warning(
                    "Error during lifespan shutdown step %s", step_name, exc_info=True
                )


app = FastAPI(
    title=settings.project_name,
    version="0.2.0",
    description="Commercial-grade AI Photo Editing Agent Backend API",
    lifespan=lifespan,
    docs_url="/docs" if settings.debug else None,
    redoc_url="/redoc" if settings.debug else None,
    openapi_url="/openapi.json" if settings.debug else None,
)

# Multi-tier Redis Lua sliding-window rate limiter (wrapped inside Metrics and
# CORS so 429 responses are both counted in Prometheus and carry CORS headers).
app.add_middleware(RateLimitMiddleware)
app.add_middleware(MetricsMiddleware)

# Cross-Origin Resource Sharing configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.resolved_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(AppError)
def app_error_handler(_: Request, exc: AppError) -> JSONResponse:
    """Render an AppError as the shared error envelope.

    Args:
        _: Incoming request (unused).
        exc: Raised application error.

    Returns:
        JSON response carrying detail, error code, and parameters.
    """
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "detail": exc.detail,
            "error_code": str(exc.error_code),
            "params": exc.params,
        },
        headers=exc.headers,
    )


@app.exception_handler(PoolTimeoutError)
def pool_timeout_handler(request: Request, exc: PoolTimeoutError) -> JSONResponse:
    """Render a database pool acquisition timeout as a stable error.

    Args:
        request: Incoming request (unused).
        exc: SQLAlchemy pool checkout timeout.

    Returns:
        JSON 503 response carrying `service.unavailable`.
    """
    _ = request, exc
    record_db_pool_timeout(pool_name="primary")
    return JSONResponse(
        status_code=503,
        content={
            "detail": "Database connection pool is exhausted; please retry shortly",
            "error_code": str(ErrorCode.SERVICE_UNAVAILABLE),
            "params": {"timeout_seconds": settings.db_pool_timeout},
        },
    )


@app.exception_handler(RequestValidationError)
def validation_error_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
    """Render a request-validation failure with a stable error code.

    Args:
        _: Incoming request (unused).
        exc: Validation failure raised by FastAPI.

    Returns:
        JSON 422 response with the original error list under detail.
    """
    return JSONResponse(
        status_code=422,
        content={
            "detail": jsonable_encoder(exc.errors()),
            "error_code": ErrorCode.REQUEST_VALIDATION_FAILED,
            "params": {},
        },
    )


# Route registrations
app.include_router(
    create_metrics_router(
        bearer_token=os.getenv("METRICS_BEARER_TOKEN"),
        allowed_cidrs=os.getenv("METRICS_ALLOWED_CIDRS")
        or DEFAULT_METRICS_ALLOWED_CIDRS,
        trust_proxy_headers=os.getenv("METRICS_TRUST_PROXY_HEADERS", "").strip().lower()
        in {"1", "true", "yes"},
    )
)
app.include_router(auth_router, prefix="/api")
app.include_router(assets_router, prefix="/api")
app.include_router(sessions_router, prefix="/api")
app.include_router(agent_router, prefix="/api")
app.include_router(tool_runs_router, prefix="/api")
app.include_router(events_router, prefix="/api")
app.include_router(execution_trace_router, prefix="/api")
app.include_router(plans_router, prefix="/api")
app.include_router(providers_router, prefix="/api")
app.include_router(segmentation_router, prefix="/api")
app.include_router(selection_router, prefix="/api")
app.include_router(style_presets_router, prefix="/api")
app.include_router(marketing_templates_router, prefix="/api")
app.include_router(brand_kits_router, prefix="/api")
app.include_router(batch_router, prefix="/api")
app.include_router(usage_router, prefix="/api")
app.include_router(export_router, prefix="/api")
app.include_router(export_presets_router, prefix="/api")

# Streamable HTTP MCP transport; every request must present a PAT. The route
# is registered directly so clients can POST /mcp without a trailing-slash
# redirect.
app.router.routes.append(Route("/mcp", endpoint=mcp_http_app, include_in_schema=False))


@app.get(
    "/api/health",
    response_model=MessageResponse,
    summary="Service health check",
    tags=["system"],
)
async def health_check() -> MessageResponse:
    """Check API server health status.

    Returns:
        Status confirmation response.
    """
    return MessageResponse(message="AI Photo Studio API is healthy")


@app.get(
    "/api/health/live",
    response_model=HealthLiveResponse,
    summary="Zero-I/O liveness probe",
    tags=["system"],
)
async def health_live() -> HealthLiveResponse:
    """Return 200 immediately while the API event loop is responsive.

    Returns:
        Liveness confirmation payload.
    """
    return HealthLiveResponse(status="ok")


async def _probe_postgres() -> str:
    """Execute a lightweight SELECT 1 against Postgres within the readiness timeout.

    Returns:
        ``"ok"``, ``"timeout"``, or ``"error"``.
    """

    async def _run() -> None:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    try:
        await asyncio.wait_for(_run(), timeout=HEALTH_READY_TIMEOUT_SECONDS)
    except TimeoutError:
        return "timeout"
    except Exception:
        return "error"
    return "ok"


async def _probe_redis(label: str) -> str:
    """Ping either the Queue or Cache Redis pool within the readiness timeout.

    Args:
        label: Either ``"queue"`` or ``"cache"``.

    Returns:
        ``"ok"``, ``"timeout"``, or ``"error"``.
    """
    try:
        client = get_redis_client() if label == "queue" else get_cache_redis_client()
        ok = await asyncio.wait_for(
            cast("Awaitable[bool]", client.ping()),
            timeout=HEALTH_READY_TIMEOUT_SECONDS,
        )
        return "ok" if ok else "error"
    except TimeoutError:
        return "timeout"
    except Exception:
        return "error"


@app.get(
    "/api/health/ready",
    response_model=HealthReadyResponse,
    responses={503: {"model": HealthReadyResponse}},
    summary="Dependency readiness probe",
    tags=["system"],
)
async def health_ready(request: Request) -> JSONResponse:
    """Probe Postgres, Queue Redis, and Cache Redis concurrently with a 2s timeout.

    Args:
        request: Incoming FastAPI request exposing ``app.state.shutdown_event``.

    Returns:
        200 when all dependencies are healthy and the server is not shutting
        down, or 503 identifying the failing dependency.
    """
    shutdown_event = getattr(request.app.state, "shutdown_event", None)
    if isinstance(shutdown_event, asyncio.Event) and shutdown_event.is_set():
        payload = HealthReadyResponse(
            status="shutting_down",
            checks={"shutdown": "draining"},
        )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=payload.model_dump(),
        )

    pg_status, queue_status, cache_status = await asyncio.gather(
        _probe_postgres(),
        _probe_redis("queue"),
        _probe_redis("cache"),
    )
    checks = {
        "postgres": pg_status,
        "redis_queue": queue_status,
        "redis_cache": cache_status,
    }
    all_ok = all(value == "ok" for value in checks.values())
    payload = HealthReadyResponse(
        status="ready" if all_ok else "unhealthy",
        checks=checks,
    )
    return JSONResponse(
        status_code=(
            status.HTTP_200_OK if all_ok else status.HTTP_503_SERVICE_UNAVAILABLE
        ),
        content=payload.model_dump(),
    )
