"""Model Context Protocol server exposing studio tools and session inspection.

The server maps every registered ``ToolSpec`` to an MCP tool, executes
``SYNC_DOCUMENT`` tools in-process, and enqueues ``ASYNC_WORKER`` tools through
the existing job queue. It reuses the same ownership checks and
``base_revision_id`` optimistic concurrency as the HTTP API.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
from collections import OrderedDict
import contextlib
from contextvars import ContextVar
from datetime import UTC, datetime
import json
import logging
import os
import time
from typing import TYPE_CHECKING, Any, cast
import uuid

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
import mcp.types as types
from pydantic import ValidationError
from sqlalchemy import select, update
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from app.api.deps import require_owned_session
from app.api.export import (
    _finalize_raster_export,
    _output_extension,
    _resolve_export_provider,
)
from app.core.config import settings
from app.core.database import async_session_factory
from app.core.errors import AppError, ErrorCode
from app.models.api_token import ApiToken
from app.models.asset import Asset
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.models.user import User
from app.providers.tasks import VisionTask
from app.schemas.export import (
    EXPORT_PRESET_MAP,
    ExportFitMode,
    ExportFormat,
    SingleExportRequest,
)
from app.schemas.layer_doc import LayerDocument
from app.services import queue_svc
from app.services.plan_svc import apply_sync_tool_to_document
from app.services.psd_svc import export_psd
from app.services.queue_svc import (
    QueueService,
    get_cache_redis_client,
    get_redis_client,
)
from app.services.quota_svc import (
    QueueFullError,
    SessionBusyError,
    ensure_queue_slot,
    ensure_session_execution_slot,
)
from app.services.render_svc import render_document
from app.services.revision_svc import (
    RevisionConflictError,
    RevisionMissingError,
    commit_revision,
    revert_to_revision,
)
from app.services.selection_svc import SelectionService, resolve_mask_asset_id
from app.services.storage_svc import StorageService
from app.services.token_svc import authenticate_token, hash_token
from app.services.tool_run_svc import TERMINAL_RUN_STATUSES
from app.tools.registry import ToolSpec, tool_registry
from app.worker.worker import publish_revision_updated

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Sequence

    from mcp.server.context import ServerRequestContext
    import redis.asyncio as aioredis
    from sqlalchemy.ext.asyncio import AsyncSession
    from starlette.requests import Request
    from starlette.types import ASGIApp, Receive, Scope, Send

    from app.tools.defs import RevertRevisionParams

logger = logging.getLogger(__name__)

MCP_SERVER_NAME = "ai-photo-studio"
MCP_SERVER_VERSION = "0.2.0"
MAX_THUMBNAIL_EDGE = 512
MAX_EXPORT_SCALE = 4.0
MAX_RUN_WAIT_SECONDS = 300.0
RUN_POLL_INTERVAL_SECONDS = 2.0
_STORAGE_READ_CONCURRENCY = 8
_PAT_CACHE_TTL_SECONDS = 60
_PAT_TOUCH_TTL_SECONDS = 300
_PAT_LOCAL_CACHE_MAX_SIZE = 1024
_DEFAULT_ALLOWED_HOSTS: tuple[str, ...] = (
    "127.0.0.1:*",
    "localhost:*",
    "[::1]:*",
)
_PUBSUB_WAKE_EVENTS = frozenset(
    {
        "step_completed",
        "error",
        "cancelled",
        "tool_run_completed",
        "tool_run_failed",
        "revision_updated",
    }
)

_PAT_LOCAL_CACHE: OrderedDict[str, tuple[uuid.UUID, float]] = OrderedDict()


def _get_cache_redis_client() -> aioredis.Redis:
    """Resolve the Redis client for PAT cache keys with Wave-2 compatibility.

    Returns:
        Async Redis client instance.
    """
    getter = getattr(queue_svc, "get_cache_redis_client", get_redis_client)
    return cast("aioredis.Redis", getter())


def _parse_allowed_hosts(allowed_hosts: Sequence[str] | None = None) -> list[str]:
    """Resolve DNS-rebinding allowed Host header patterns for Streamable HTTP.

    Args:
        allowed_hosts: Optional explicit list of allowed host patterns.

    Returns:
        Non-empty list of allowed host patterns (defaults to loopback hosts).
    """
    if allowed_hosts is not None:
        cleaned = [item.strip() for item in allowed_hosts if item and item.strip()]
        if cleaned:
            return cleaned

    raw_setting = getattr(settings, "mcp_allowed_hosts", None)
    if isinstance(raw_setting, str) and raw_setting.strip():
        parsed = [part.strip() for part in raw_setting.split(",") if part.strip()]
        if parsed:
            return parsed
    elif isinstance(raw_setting, list | tuple):
        parsed = [str(part).strip() for part in raw_setting if str(part).strip()]
        if parsed:
            return parsed

    env_val = os.getenv("MCP_ALLOWED_HOSTS", "").strip()
    if env_val:
        parsed = [part.strip() for part in env_val.split(",") if part.strip()]
        if parsed:
            return parsed

    return list(_DEFAULT_ALLOWED_HOSTS)


async def invalidate_pat_cache(token_hash: str) -> None:
    """Evict a revoked or updated PAT from both local and Redis caches.

    Args:
        token_hash: Lowercase SHA-256 hex digest of the personal access token.
    """
    _PAT_LOCAL_CACHE.pop(token_hash, None)
    try:
        redis = _get_cache_redis_client()
        await cast("Awaitable[object]", redis.delete(f"auth:pat:{token_hash}"))
    except Exception:
        logger.debug("Failed to evict PAT cache key from Redis", exc_info=True)


def clear_pat_cache() -> None:
    """Clear the in-process PAT lookup cache (primarily for unit tests)."""
    _PAT_LOCAL_CACHE.clear()


_current_user_id: ContextVar[uuid.UUID | None] = ContextVar(
    "mcp_current_user_id", default=None
)

_HELPER_TOOLS: tuple[types.Tool, ...] = (
    types.Tool(
        name="list_sessions",
        description="List the authenticated user's editing sessions.",
        input_schema={
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                    "default": 20,
                }
            },
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="get_session_canvas",
        description=(
            "Return the active LayerDocument summary for a session, with an "
            "optional bounded PNG thumbnail."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "format": "uuid"},
                "include_thumbnail": {"type": "boolean", "default": False},
            },
            "required": ["session_id"],
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="get_selection",
        description="Read the active selection mask and history for a session.",
        input_schema={
            "type": "object",
            "properties": {"session_id": {"type": "string", "format": "uuid"}},
            "required": ["session_id"],
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="wait_for_run",
        description=(
            "Wait for an asynchronous ToolRun to reach a terminal status or "
            "until the timeout expires."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "run_id": {"type": "string", "format": "uuid"},
                "timeout_seconds": {
                    "type": "number",
                    "minimum": 1,
                    "maximum": MAX_RUN_WAIT_SECONDS,
                    "default": 60,
                },
            },
            "required": ["run_id"],
            "additionalProperties": False,
        },
    ),
    types.Tool(
        name="export_session",
        description=(
            "Render the active revision (supporting PNG, JPEG, WebP, PSD, "
            "commercial presets, custom dimensions, and AI upscale) and store "
            "it as a downloadable asset."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "format": "uuid"},
                "format": {
                    "type": "string",
                    "enum": ["png", "jpeg", "webp", "psd"],
                },
                "scale": {
                    "type": "number",
                    "minimum": 0.5,
                    "maximum": MAX_EXPORT_SCALE,
                    "default": 1.0,
                },
                "quality": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                },
                "preset_id": {"type": "string"},
                "target_width": {
                    "type": "integer",
                    "minimum": 16,
                    "maximum": 8192,
                },
                "target_height": {
                    "type": "integer",
                    "minimum": 16,
                    "maximum": 8192,
                },
                "fit_mode": {
                    "type": "string",
                    "enum": ["contain", "cover", "stretch"],
                },
                "background_color": {
                    "type": "string",
                    "pattern": "^#[0-9A-Fa-f]{6}$",
                },
                "ai_upscale": {
                    "type": "string",
                    "enum": ["none", "2x", "4x"],
                    "default": "none",
                },
            },
            "required": ["session_id"],
            "additionalProperties": False,
        },
    ),
)

_HELPER_NAMES = frozenset(tool.name for tool in _HELPER_TOOLS)


def _tool_schema(spec: ToolSpec) -> dict[str, Any]:
    """Build the MCP input schema for one registered editing tool.

    Args:
        spec: Registered tool specification.

    Returns:
        JSON Schema including the shared session targeting fields.
    """
    schema = cast("dict[str, Any]", spec.params_schema.model_json_schema())
    properties = dict(schema.get("properties", {}))
    properties["session_id"] = {
        "type": "string",
        "format": "uuid",
        "description": "Target editing session UUID",
    }
    properties["base_revision_id"] = {
        "type": ["string", "null"],
        "format": "uuid",
        "description": (
            "Revision the edit is based on; stale values are rejected instead "
            "of overwriting concurrent edits"
        ),
    }
    required = [*schema.get("required", []), "session_id"]
    return {**schema, "properties": properties, "required": required}


def _all_tools() -> list[types.Tool]:
    """Return helper tools followed by every registered editing tool.

    Returns:
        MCP tool definitions.
    """
    editing = [
        types.Tool(
            name=spec.name,
            description=spec.description,
            input_schema=_tool_schema(spec),
        )
        for spec in tool_registry.list_all()
    ]
    return [*_HELPER_TOOLS, *editing]


def _error_result(
    code: str,
    detail: str,
    **params: Any,  # ruff: ignore[any-type] - JSON-serializable values
) -> types.CallToolResult:
    """Build a structured MCP tool error.

    Args:
        code: Stable application error code.
        detail: Human-readable explanation.
        **params: Additional structured values for the client.

    Returns:
        MCP tool result flagged as an error.
    """
    payload = {"error_code": code, "detail": detail, **params}
    return types.CallToolResult(
        content=[types.TextContent(text=json.dumps(payload))],
        structured_content=payload,
        is_error=True,
    )


def _ok_result(payload: dict[str, Any]) -> types.CallToolResult:
    """Build a successful structured MCP tool result.

    Args:
        payload: JSON-serializable result.

    Returns:
        MCP tool result carrying text and structured content.
    """
    return types.CallToolResult(
        content=[types.TextContent(text=json.dumps(payload))],
        structured_content=payload,
    )


async def _active_document(
    db: AsyncSession,
    session: EditSession,
) -> tuple[Revision, LayerDocument]:
    """Load the session's active revision and validated document.

    Args:
        db: Active database session.
        session: Owned session.

    Returns:
        Active revision and parsed document.

    Raises:
        AppError: The session has no active revision or the revision is missing.
    """
    if session.current_revision_id is None:
        raise AppError(
            status_code=400,
            error_code=ErrorCode.SESSION_NO_ACTIVE_REVISION,
            detail="Session has no active revision document",
        )
    revision = await db.get(Revision, session.current_revision_id)
    if not isinstance(revision, Revision):
        raise AppError(
            status_code=404,
            error_code=ErrorCode.SESSION_REVISION_MISSING,
            detail="Active revision document not found",
        )
    return revision, LayerDocument.model_validate(revision.document)


async def _load_asset_bytes(
    db: AsyncSession,
    storage: StorageService,
    document: LayerDocument,
    user_id: uuid.UUID,
) -> dict[uuid.UUID, bytes]:
    """Batch-load asset keys, commit DB before I/O, and read storage concurrently.

    Args:
        db: Active database session.
        storage: Object storage service.
        document: Document whose layer assets should be loaded.
        user_id: Expected owner of every referenced asset.

    Returns:
        Raw asset bytes keyed by asset UUID.
    """
    unique_ids: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    for layer in document.layers:
        for asset_id in (layer.asset_id, layer.mask_asset_id):
            if asset_id is not None and asset_id not in seen:
                seen.add(asset_id)
                unique_ids.append(asset_id)

    if not unique_ids:
        return {}

    storage_keys: dict[uuid.UUID, str] = {}
    batch_rows: list[Any] | None = None
    try:
        result = await db.execute(
            select(Asset.id, Asset.storage_key, Asset.user_id).where(
                Asset.id.in_(unique_ids)
            )
        )
        rows = result.all()
        if isinstance(rows, list | tuple):
            batch_rows = list(rows)
    except Exception:
        batch_rows = None

    if batch_rows is not None:
        for row in batch_rows:
            if isinstance(row, Asset):
                if row.user_id == user_id:
                    storage_keys[row.id] = row.storage_key
            elif len(row) >= 3:
                row_id, row_key, row_user_id = row[0], row[1], row[2]
                if row_user_id == user_id and isinstance(row_key, str):
                    storage_keys[row_id] = row_key
    else:
        for asset_id in unique_ids:
            asset = await db.get(Asset, asset_id)
            if asset is None or asset.user_id != user_id:
                continue
            storage_keys[asset_id] = asset.storage_key

    # Release the database connection before concurrent storage I/O.
    await db.commit()

    if not storage_keys:
        return {}

    semaphore = asyncio.Semaphore(_STORAGE_READ_CONCURRENCY)

    async def _read_one(
        asset_id: uuid.UUID, storage_key: str
    ) -> tuple[uuid.UUID, bytes | None]:
        async with semaphore:
            try:
                return asset_id, await storage.read_file_bytes(storage_key)
            except (FileNotFoundError, OSError):
                logger.warning("Missing asset file %s (%s)", asset_id, storage_key)
                return asset_id, None

    pairs = await asyncio.gather(
        *(_read_one(asset_id, key) for asset_id, key in storage_keys.items())
    )
    return {asset_id: data for asset_id, data in pairs if data is not None}


def _document_summary(
    session: EditSession,
    revision: Revision,
    document: LayerDocument,
) -> dict[str, Any]:
    """Build a compact, credential-free document summary.

    Args:
        session: Owned session.
        revision: Active revision.
        document: Parsed document.

    Returns:
        JSON-serializable canvas summary.
    """
    return {
        "session_id": str(session.id),
        "title": session.title,
        "current_revision_id": str(revision.id),
        "revision_number": revision.revision_number,
        "branch_name": revision.branch_name or "main",
        "canvas": {
            "width": document.canvas_width,
            "height": document.canvas_height,
            "active_layer_id": document.active_layer_id,
        },
        "layers": [
            {
                "id": layer.id,
                "name": layer.name,
                "kind": layer.kind,
                "role": layer.role,
                "visible": layer.visible,
                "locked": layer.locked,
                "opacity": layer.opacity,
                "blend_mode": layer.blend_mode,
                "z_index": layer.z_index,
                "has_asset": layer.asset_id is not None,
                "has_mask": layer.mask_asset_id is not None,
                "text": layer.text_content,
            }
            for layer in sorted(document.layers, key=lambda item: item.z_index)
        ],
    }


async def _list_sessions(
    db: AsyncSession,
    user_id: uuid.UUID,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """List sessions owned by the caller.

    Args:
        db: Active database session.
        user_id: Authenticated user UUID.
        arguments: Tool arguments.

    Returns:
        Session summaries.
    """
    limit = min(100, max(1, int(arguments.get("limit", 20))))
    result = await db.execute(
        select(EditSession)
        .where(EditSession.user_id == user_id)
        .order_by(EditSession.updated_at.desc())
        .limit(limit)
    )
    return {
        "sessions": [
            {
                "id": str(session.id),
                "title": session.title,
                "current_revision_id": (
                    str(session.current_revision_id)
                    if session.current_revision_id
                    else None
                ),
                "created_at": session.created_at.isoformat(),
                "updated_at": session.updated_at.isoformat(),
            }
            for session in result.scalars().all()
        ]
    }


async def _get_session_canvas(
    db: AsyncSession,
    user_id: uuid.UUID,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Return the active document summary and optional thumbnail.

    Args:
        db: Active database session.
        user_id: Authenticated user UUID.
        arguments: Tool arguments.

    Returns:
        Document summary and optional base64 thumbnail.
    """
    session = await require_owned_session(
        db, uuid.UUID(str(arguments["session_id"])), user_id
    )
    revision, document = await _active_document(db, session)
    summary = _document_summary(session, revision, document)
    if bool(arguments.get("include_thumbnail")):
        storage = StorageService()
        asset_bytes = await _load_asset_bytes(db, storage, document, user_id)
        await db.commit()
        scale = min(
            1.0,
            MAX_THUMBNAIL_EDGE / max(1, document.canvas_width, document.canvas_height),
        )
        image_bytes = await asyncio.to_thread(
            render_document, document, asset_bytes, scale=scale, format="png"
        )
        summary["thumbnail"] = {
            "mime_type": "image/png",
            "data_base64": base64.b64encode(image_bytes).decode("ascii"),
        }
    return summary


async def _get_selection(
    db: AsyncSession,
    user_id: uuid.UUID,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Read the active selection state for a session.

    Args:
        db: Active database session.
        user_id: Authenticated user UUID.
        arguments: Tool arguments.

    Returns:
        Selection mask and history.
    """
    session = await require_owned_session(
        db, uuid.UUID(str(arguments["session_id"])), user_id
    )
    revision, _ = await _active_document(db, session)
    await db.commit()
    selection_redis = (
        get_redis_client()
        if get_redis_client is not queue_svc.get_redis_client
        else get_cache_redis_client()
    )
    state = await SelectionService(selection_redis).get(session.id, revision.id)
    return {
        "session_id": str(session.id),
        "revision_id": str(revision.id),
        "mask_asset_id": str(state.mask_asset_id) if state.mask_asset_id else None,
        "history": [str(mask_id) for mask_id in state.history],
        "index": state.index,
        "can_undo": state.can_undo,
        "can_redo": state.can_redo,
        "simulated": state.simulated,
    }


def _format_terminal_run_payload(run: ToolRun) -> dict[str, Any]:
    """Serialize a settled ToolRun into the MCP `wait_for_run` response payload.

    Args:
        run: Terminal ToolRun ORM entity.

    Returns:
        Structured MCP response dictionary.
    """
    new_revision_id: str | None = (
        str(run.output_revision_id) if run.output_revision_id else None
    )
    if new_revision_id is None and isinstance(run.result_data, dict):
        raw_rev = run.result_data.get("new_revision_id")
        if isinstance(raw_rev, str) and raw_rev.strip():
            new_revision_id = raw_rev.strip()
    return {
        "tool_run_id": str(run.id),
        "status": run.status,
        "progress": run.progress,
        "new_revision_id": new_revision_id,
        "result": run.result_data,
        "error_code": run.error_code,
        "error_message": run.error_message,
        "timed_out": False,
    }


async def _fetch_owned_run(
    db: AsyncSession,
    run_id: uuid.UUID,
    user_id: uuid.UUID,
) -> ToolRun:
    """Query one owned ToolRun and release the read transaction immediately.

    Args:
        db: Active database session.
        run_id: ToolRun UUID.
        user_id: Expected owner UUID.

    Returns:
        Matching ToolRun ORM instance.

    Raises:
        AppError: The run is missing or owned by another user.
    """
    result = await db.execute(
        select(ToolRun)
        .join(EditSession, ToolRun.session_id == EditSession.id)
        .where(ToolRun.id == run_id, EditSession.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    run = result.scalar_one_or_none()
    if run is None:
        raise AppError(
            status_code=404,
            error_code=ErrorCode.JOB_NOT_FOUND,
            detail="Tool run not found",
        )
    return run


def _should_recheck_run_from_event(raw_data: object, run_id: uuid.UUID) -> bool:
    """Return True when a Pub/Sub session event may reflect ToolRun settlement.

    Args:
        raw_data: Raw Pub/Sub message `data` field.
        run_id: Target ToolRun UUID.

    Returns:
        True when the caller should re-query the ToolRun row from Postgres.
    """
    if isinstance(raw_data, bytes):
        text = raw_data.decode("utf-8", errors="ignore")
    elif isinstance(raw_data, str):
        text = raw_data
    else:
        return True
    try:
        payload = json.loads(text)
    except ValueError:
        return True
    if not isinstance(payload, dict):
        return True
    payload_dict = cast("dict[str, Any]", payload)
    event_type = str(payload_dict.get("event_type") or "")
    status_val = str(payload_dict.get("status") or "")
    event_run_id = str(payload_dict.get("tool_run_id") or "")
    return (
        event_type in _PUBSUB_WAKE_EVENTS
        or status_val in TERMINAL_RUN_STATUSES
        or event_run_id == str(run_id)
    )


async def _wait_for_run(
    db: AsyncSession,
    user_id: uuid.UUID,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Wait for one owned ToolRun via Redis Pub/Sub with coarse DB fallback.

    Args:
        db: Active database session.
        user_id: Authenticated user UUID.
        arguments: Tool arguments.

    Returns:
        Terminal run state, or the last observed state when timed out.
    """
    run_id = uuid.UUID(str(arguments["run_id"]))
    timeout_seconds = min(
        MAX_RUN_WAIT_SECONDS,
        max(0.05, float(arguments.get("timeout_seconds", 60))),
    )
    deadline = time.monotonic() + timeout_seconds

    run = await _fetch_owned_run(db, run_id, user_id)
    if run.status in TERMINAL_RUN_STATUSES:
        return _format_terminal_run_payload(run)
    session_id = run.session_id
    await db.commit()

    channel = f"session:{session_id}:events"
    pubsub: Any = None
    try:
        redis = get_redis_client()
        pubsub = redis.pubsub()
        await pubsub.subscribe(channel)
    except Exception:
        logger.warning(
            "Redis Pub/Sub unavailable for wait_for_run(%s); using coarse poll",
            run_id,
            exc_info=True,
        )
        pubsub = None

    if pubsub is not None:
        try:
            # Post-subscribe DB race check in case the worker settled before subscribe.
            run = await _fetch_owned_run(db, run_id, user_id)
            if run.status in TERMINAL_RUN_STATUSES:
                return _format_terminal_run_payload(run)
            await db.commit()

            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {
                        "tool_run_id": str(run.id),
                        "status": run.status,
                        "progress": run.progress,
                        "timed_out": True,
                    }
                wait_slice = min(remaining, max(RUN_POLL_INTERVAL_SECONDS, 2.0))
                try:
                    message = await pubsub.get_message(
                        ignore_subscribe_messages=True,
                        timeout=wait_slice,
                    )
                except Exception:
                    logger.warning(
                        "Redis Pub/Sub disconnected mid-wait for wait_for_run(%s); "
                        "falling back to coarse poll",
                        run_id,
                        exc_info=True,
                    )
                    break
                if message is None or _should_recheck_run_from_event(
                    message.get("data"), run_id
                ):
                    run = await _fetch_owned_run(db, run_id, user_id)
                    if run.status in TERMINAL_RUN_STATUSES:
                        return _format_terminal_run_payload(run)
                    await db.commit()
        finally:
            with contextlib.suppress(Exception):
                await pubsub.unsubscribe(channel)
            close_fn = getattr(pubsub, "aclose", None) or getattr(pubsub, "close", None)
            if callable(close_fn):
                with contextlib.suppress(Exception):
                    maybe_coro = close_fn()
                    if asyncio.iscoroutine(maybe_coro):
                        await maybe_coro

    # Fallback coarse polling (>=2.0s) when Redis Pub/Sub is unavailable.
    fallback_interval = max(RUN_POLL_INTERVAL_SECONDS, 2.0)
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {
                "tool_run_id": str(run.id),
                "status": run.status,
                "progress": run.progress,
                "timed_out": True,
            }
        await asyncio.sleep(min(remaining, fallback_interval))
        run = await _fetch_owned_run(db, run_id, user_id)
        if run.status in TERMINAL_RUN_STATUSES:
            return _format_terminal_run_payload(run)
        await db.commit()


async def _export_session(
    db: AsyncSession,
    user_id: uuid.UUID,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Render the active revision and persist it as an asset.

    Reuses the shared `SingleExportRequest` contract including commercial
    presets (`preset_id`), PSD export, custom target dimensions, `fit_mode`,
    background flattening, pixel guards, and guarded AI upscaling.

    Args:
        db: Active database session.
        user_id: Authenticated user UUID.
        arguments: Tool arguments.

    Returns:
        Stored asset metadata and download URL.

    Raises:
        AppError: If preset is missing, pixel limits are exceeded, or AI
            upscale times out.
    """
    session = await require_owned_session(
        db, uuid.UUID(str(arguments["session_id"])), user_id
    )
    export_args = {
        key: value for key, value in arguments.items() if key != "session_id"
    }
    payload = SingleExportRequest.model_validate(export_args)

    preset = None
    if payload.preset_id is not None:
        preset = EXPORT_PRESET_MAP.get(payload.preset_id)
        if preset is None:
            raise AppError(
                status_code=404,
                error_code=ErrorCode.EXPORT_PRESET_NOT_FOUND,
                detail=f"Export preset '{payload.preset_id}' not found",
                params={"preset_id": payload.preset_id},
            )

    _, document = await _active_document(db, session)

    effective_format: ExportFormat = payload.format or (
        preset.format if preset is not None else "png"
    )
    effective_quality: int = (
        payload.quality
        if payload.quality is not None
        else (preset.quality if preset is not None else 90)
    )
    target_w = payload.target_width or (preset.width if preset is not None else None)
    target_h = payload.target_height or (preset.height if preset is not None else None)
    effective_fit: ExportFitMode = payload.fit_mode or (
        preset.fit_mode if preset is not None else "contain"
    )
    effective_bg = (
        payload.background_color
        if payload.background_color is not None
        else (preset.background_color if preset is not None else None)
    )
    upscale_factor = (
        2 if payload.ai_upscale == "2x" else (4 if payload.ai_upscale == "4x" else 1)
    )

    render_w = max(1, round(document.canvas_width * payload.scale))
    render_h = max(1, round(document.canvas_height * payload.scale))
    input_pixels = render_w * render_h
    if upscale_factor > 1 and effective_format != "psd":
        if input_pixels > settings.export_max_upscale_input_pixels:
            raise AppError(
                status_code=422,
                error_code=ErrorCode.EXPORT_PIXEL_LIMIT_EXCEEDED,
                detail="Input image exceeds maximum pixel limit for AI upscale",
                params={
                    "input_pixels": input_pixels,
                    "max_input_pixels": settings.export_max_upscale_input_pixels,
                },
            )
        upscaled_pixels = (render_w * upscale_factor) * (render_h * upscale_factor)
        if upscaled_pixels > settings.export_max_output_pixels:
            raise AppError(
                status_code=422,
                error_code=ErrorCode.EXPORT_PIXEL_LIMIT_EXCEEDED,
                detail="Upscaled output exceeds maximum pixel limit",
                params={
                    "output_pixels": upscaled_pixels,
                    "max_output_pixels": settings.export_max_output_pixels,
                },
            )

    final_w = (
        render_w
        if effective_format == "psd"
        else (target_w if target_w is not None else render_w * upscale_factor)
    )
    final_h = (
        render_h
        if effective_format == "psd"
        else (target_h if target_h is not None else render_h * upscale_factor)
    )
    if final_w * final_h > settings.export_max_output_pixels:
        raise AppError(
            status_code=422,
            error_code=ErrorCode.EXPORT_PIXEL_LIMIT_EXCEEDED,
            detail="Requested export dimensions exceed maximum output pixel limit",
            params={
                "output_pixels": final_w * final_h,
                "max_output_pixels": settings.export_max_output_pixels,
            },
        )

    storage = StorageService()
    asset_bytes = await _load_asset_bytes(db, storage, document, user_id)
    export_provider = (
        await _resolve_export_provider(db, user_id)
        if upscale_factor > 1 and effective_format != "psd"
        else None
    )
    await db.commit()

    if effective_format == "psd":
        output_bytes = await asyncio.to_thread(
            export_psd, document, asset_bytes, scale=payload.scale
        )
    else:
        needs_postprocess = (
            upscale_factor > 1
            or (target_w is not None and target_h is not None)
            or effective_bg is not None
        )
        if not needs_postprocess:
            output_bytes = await asyncio.to_thread(
                render_document,
                document,
                asset_bytes,
                scale=payload.scale,
                format=effective_format,
                quality=effective_quality,
            )
        else:
            base_png = await asyncio.to_thread(
                render_document,
                document,
                asset_bytes,
                scale=payload.scale,
                format="png",
                quality=100,
            )
            if upscale_factor > 1 and export_provider is not None:
                try:
                    upscale_res = await asyncio.wait_for(
                        export_provider.run_task(
                            VisionTask.UPSCALE,
                            user_id=user_id,
                            image_data=base_png,
                            scale=float(upscale_factor),
                        ),
                        timeout=settings.export_ai_upscale_timeout_seconds,
                    )
                except TimeoutError as exc:
                    raise AppError(
                        status_code=504,
                        error_code=ErrorCode.EXPORT_UPSCALE_TIMEOUT,
                        detail="AI upscale timed out during export",
                        params={
                            "timeout_seconds": (
                                settings.export_ai_upscale_timeout_seconds
                            )
                        },
                    ) from exc
                base_png = cast("bytes", upscale_res.output)

            output_bytes = await asyncio.to_thread(
                _finalize_raster_export,
                base_png,
                fmt=effective_format,
                quality=effective_quality,
                target_width=target_w,
                target_height=target_h,
                fit_mode=effective_fit,
                background_color=effective_bg,
            )

    asset_id = uuid.uuid4()
    extension = _output_extension(effective_format)
    if effective_format == "psd":
        mime_type = "image/vnd.adobe.photoshop"
    else:
        mime_type = (
            "image/jpeg" if effective_format == "jpeg" else f"image/{effective_format}"
        )
    storage_key = f"exports/{user_id}/{asset_id}.{extension}"
    await storage.save_file_bytes(storage_key, output_bytes, mime_type)
    asset = Asset(
        id=asset_id,
        user_id=user_id,
        storage_key=storage_key,
        mime_type=mime_type,
        width=final_w,
        height=final_h,
        file_size=len(output_bytes),
        has_alpha=effective_format in {"png", "psd"} and effective_bg is None,
    )
    db.add(asset)
    await db.commit()
    download_url = await storage.generate_presigned_download_url(storage_key)
    return {
        "asset_id": str(asset_id),
        "format": effective_format,
        "width": final_w,
        "height": final_h,
        "mime_type": mime_type,
        "file_size": len(output_bytes),
        "storage_key": storage_key,
        "download_url": download_url,
    }


async def _publish_run_queued(
    session_id: uuid.UUID, run_id: uuid.UUID, tool_name: str
) -> None:
    """Announce an admitted MCP-submitted run before the worker claims it.

    Args:
        session_id: Session that owns the run.
        run_id: Newly committed run UUID.
        tool_name: Tool the run will execute.
    """
    from app.worker.worker import publish_session_event

    try:
        await publish_session_event(
            get_redis_client(),
            str(session_id),
            {
                "event_type": "run_queued",
                "session_id": str(session_id),
                "tool_run_id": str(run_id),
                "tool_name": tool_name,
                "progress": 0,
                "status": "queued",
            },
        )
    except Exception:
        logger.exception("Failed to publish queued announcement for run %s", run_id)


async def _dispatch_edit_tool(
    db: AsyncSession,
    user_id: uuid.UUID,
    spec: ToolSpec,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Execute or enqueue one registered editing tool.

    Args:
        db: Active database session.
        user_id: Authenticated user UUID.
        spec: Registered tool to execute.
        arguments: Tool arguments including session targeting fields.

    Returns:
        Revision metadata for sync tools or job metadata for async tools.

    Tool parameter validation, revision conflicts, and queue limits propagate
    to the MCP handler, which renders them as structured tool errors.

    Raises:
        ValueError: A required selection mask is missing or unsupported input
            was supplied.
        RevisionConflictError: The supplied base revision is stale.
    """
    params = dict(arguments)
    session_id = uuid.UUID(str(params.pop("session_id")))
    raw_base = params.pop("base_revision_id", None)
    session = await require_owned_session(db, session_id, user_id)

    base_revision_id = (
        uuid.UUID(str(raw_base)) if raw_base else session.current_revision_id
    )
    if base_revision_id != session.current_revision_id:
        raise RevisionConflictError(base_revision_id, session.current_revision_id)

    if spec.execution_mode == "ASYNC_WORKER":
        spec.validate_params(params)
        effective = dict(params)
        if spec.name in {"erase_selection", "replace_selection"} and not (
            effective.get("mask_asset_id")
        ):
            selection_redis = (
                get_redis_client()
                if get_redis_client is not queue_svc.get_redis_client
                else get_cache_redis_client()
            )
            mask_id = await resolve_mask_asset_id(
                selection_redis, session.id, session.current_revision_id
            )
            if mask_id is None:
                raise ValueError(
                    "An active selection or mask_asset_id is required for this tool"
                )
            effective["mask_asset_id"] = str(mask_id)
        await ensure_session_execution_slot(db, session.id)
        await ensure_queue_slot(db, user_id)
        run_id = uuid.uuid4()
        run = ToolRun(
            id=run_id,
            session_id=session.id,
            tool_name=spec.name,
            input_params=effective,
            result_data=(
                {"base_revision_id": str(base_revision_id)}
                if base_revision_id is not None
                else None
            ),
            status="queued",
            progress=0,
        )
        db.add(run)
        await db.commit()
        await _publish_run_queued(session.id, run_id, spec.name)
        job_id = await QueueService.enqueue_tool_job(
            session_id=session.id,
            tool_run_id=run_id,
            tool_name=spec.name,
            input_params=effective,
        )
        return {
            "tool_run_id": str(run_id),
            "job_id": job_id,
            "status": "queued",
            "base_revision_id": (
                str(base_revision_id) if base_revision_id is not None else None
            ),
        }

    _, document = await _active_document(db, session)
    if spec.name == "revert_revision":
        validated = cast("RevertRevisionParams", spec.validate_params(params))
        new_revision = await revert_to_revision(
            db,
            session_id=session.id,
            target_revision_number=validated.target_revision_number,
        )
    else:
        document = apply_sync_tool_to_document(document, spec.name, params)
        new_revision = await commit_revision(
            db,
            session_id=session.id,
            base_revision_id=base_revision_id,
            document=document,
            action_summary=spec.description,
        )
    await db.commit()
    await publish_revision_updated(get_redis_client(), session.id, new_revision)
    return {
        "revision_id": str(new_revision.id),
        "revision_number": new_revision.revision_number,
        "action_summary": new_revision.action_summary,
        "canvas": _document_summary(session, new_revision, document),
    }


async def dispatch_tool(
    name: str,
    arguments: dict[str, Any],
    user_id: uuid.UUID,
    db: AsyncSession,
) -> dict[str, Any]:
    """Route one MCP tool call to its helper or editing implementation.

    Args:
        name: MCP tool name.
        arguments: Raw tool arguments.
        user_id: Authenticated caller UUID.
        db: Active database session.

    Returns:
        Structured result payload.

    The registered editing tools propagate validation and dispatch errors to
    the caller.

    Raises:
        KeyError: The tool name is unknown.
    """
    if name == "list_sessions":
        return await _list_sessions(db, user_id, arguments)
    if name == "get_session_canvas":
        return await _get_session_canvas(db, user_id, arguments)
    if name == "get_selection":
        return await _get_selection(db, user_id, arguments)
    if name == "wait_for_run":
        return await _wait_for_run(db, user_id, arguments)
    if name == "export_session":
        return await _export_session(db, user_id, arguments)
    spec = tool_registry.get(name)
    if spec is None:
        raise KeyError(f"Tool '{name}' is not registered")
    return await _dispatch_edit_tool(db, user_id, spec, arguments)


async def _handle_list_tools(  # ruff: ignore[unused-async] - MCP callbacks must be async
    _context: ServerRequestContext[Any],
    _params: types.PaginatedRequestParams | None,
) -> types.ListToolsResult:
    """Return helper and editing tools to an MCP client.

    Returns:
        MCP tool listing.
    """
    return types.ListToolsResult(tools=_all_tools())


async def _handle_call_tool(
    _context: ServerRequestContext[Any],
    params: types.CallToolRequestParams,
) -> types.CallToolResult:
    """Execute one MCP tool call within the authenticated user's scope.

    Args:
        _context: MCP server request context.
        params: Tool name and arguments.

    Returns:
        Structured MCP tool result.
    """
    user_id = _current_user_id.get()
    if user_id is None:
        return _error_result("auth.required", "Authentication required")
    arguments = dict(params.arguments or {})
    try:
        async with async_session_factory() as db:
            payload = await dispatch_tool(params.name, arguments, user_id, db)
    except RevisionConflictError as exc:
        return _error_result(
            "session.revision_conflict",
            "The session changed since the supplied base revision",
            base_revision_id=str(exc.expected_revision_id)
            if exc.expected_revision_id
            else None,
            current_revision_id=str(exc.current_revision_id)
            if exc.current_revision_id
            else None,
        )
    except SessionBusyError as exc:
        return _error_result(
            str(ErrorCode.SESSION_EXECUTION_IN_PROGRESS),
            str(exc),
            active_run_id=str(exc.active_run_id),
            tool_name=exc.tool_name,
        )
    except QueueFullError as exc:
        return _error_result("job.queue_full", str(exc), limit=exc.limit)
    except AppError as exc:
        return _error_result(str(exc.error_code), exc.detail, **exc.params)
    except ValidationError as exc:
        return _error_result("request.validation_failed", str(exc))
    except RevisionMissingError as exc:
        return _error_result("session.revision_missing", str(exc))
    except KeyError as exc:
        return _error_result("tool.not_found", str(exc))
    except ValueError as exc:
        return _error_result("request.validation_failed", str(exc))
    return _ok_result(payload)


def build_server() -> Server[Any]:
    """Create the MCP server with its tool handlers.

    Returns:
        Configured MCP server.
    """
    return Server(
        MCP_SERVER_NAME,
        version=MCP_SERVER_VERSION,
        title="AI Photo Studio",
        instructions=(
            "Edit a multi-layer canvas through typed tools. Every mutating tool "
            "requires session_id; pass base_revision_id to detect concurrent "
            "edits. Asynchronous tools return a tool_run_id to pass to "
            "wait_for_run."
        ),
        on_list_tools=_handle_list_tools,
        on_call_tool=_handle_call_tool,
    )


def create_mcp_session_manager(
    allowed_hosts: Sequence[str] | None = None,
) -> StreamableHTTPSessionManager:
    """Create a StreamableHTTPSessionManager with DNS rebinding protection.

    Args:
        allowed_hosts: Optional explicit allowed Host header patterns.

    Returns:
        Configured StreamableHTTPSessionManager instance.
    """
    return StreamableHTTPSessionManager(
        app=mcp_server,
        stateless=True,
        security_settings=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=_parse_allowed_hosts(allowed_hosts),
        ),
    )


mcp_server: Server[Any] = build_server()
mcp_session_manager = create_mcp_session_manager()


def _local_pat_get(token_hash: str) -> uuid.UUID | None:
    """Read a non-expired user UUID from the bounded in-process PAT cache.

    Args:
        token_hash: Lowercase SHA-256 hex digest of the PAT.

    Returns:
        Cached user UUID, or None on miss/expiration.
    """
    entry = _PAT_LOCAL_CACHE.get(token_hash)
    if entry is None:
        return None
    user_id, expires_at = entry
    if time.monotonic() >= expires_at:
        _PAT_LOCAL_CACHE.pop(token_hash, None)
        return None
    _PAT_LOCAL_CACHE.move_to_end(token_hash)
    return user_id


def _local_pat_set(token_hash: str, user_id: uuid.UUID) -> None:
    """Insert a verified PAT mapping into the bounded in-process cache.

    Args:
        token_hash: Lowercase SHA-256 hex digest of the PAT.
        user_id: Authenticated user UUID.
    """
    _PAT_LOCAL_CACHE[token_hash] = (
        user_id,
        time.monotonic() + _PAT_CACHE_TTL_SECONDS,
    )
    _PAT_LOCAL_CACHE.move_to_end(token_hash)
    while len(_PAT_LOCAL_CACHE) > _PAT_LOCAL_CACHE_MAX_SIZE:
        _PAT_LOCAL_CACHE.popitem(last=False)


async def _maybe_touch_pat_last_used(token_hash: str) -> None:
    """Throttle `ApiToken.last_used_at` updates to at most once per 300s.

    Args:
        token_hash: Lowercase SHA-256 hex digest of the PAT.
    """
    touch_key = f"auth:pat_touch:{token_hash}"
    try:
        redis = _get_cache_redis_client()
        should_touch = await cast(
            "Awaitable[object]",
            redis.set(touch_key, "1", nx=True, ex=_PAT_TOUCH_TTL_SECONDS),
        )
    except Exception:
        return
    if not should_touch:
        return
    try:
        async with async_session_factory() as db:
            await db.execute(
                update(ApiToken)
                .where(
                    ApiToken.token_hash == token_hash,
                    ApiToken.revoked_at.is_(None),
                )
                .values(last_used_at=datetime.now(UTC))
            )
            await db.commit()
    except Exception:
        logger.debug("Throttled PAT last_used_at update failed", exc_info=True)


def _parse_cached_pat_user_id(raw_cached: str | bytes) -> uuid.UUID | None:
    """Parse a cached user UUID from raw UUID text or `token_svc` JSON.

    Args:
        raw_cached: Raw string or bytes stored under `auth:pat:{token_hash}`.

    Returns:
        Parsed user UUID, or None when the cached value is malformed.
    """
    raw_text = (
        raw_cached.decode("utf-8", errors="ignore")
        if isinstance(raw_cached, bytes)
        else str(raw_cached)
    ).strip()
    if not raw_text:
        return None
    if raw_text.startswith("{"):
        try:
            payload = json.loads(raw_text)
        except ValueError:
            return None
        if isinstance(payload, dict):
            user_val = payload.get("user_id")
            if isinstance(user_val, str) and user_val.strip():
                try:
                    return uuid.UUID(user_val.strip())
                except ValueError:
                    return None
        return None
    try:
        return uuid.UUID(raw_text)
    except ValueError:
        return None


async def _authenticate_pat_cached(raw_token: str) -> uuid.UUID | None:
    """Resolve a PAT to its owning user UUID with 60s Redis + fallback local caching.

    Cache Redis (`auth:pat:{token_hash}`) is checked before `_PAT_LOCAL_CACHE`
    so revocations performed via `DELETE /api/auth/tokens/{token_id}` take
    effect immediately across workers without waiting for the local TTL. The
    bounded in-process cache is consulted only when Cache Redis is unreachable.

    Args:
        raw_token: Plaintext bearer token presented by the MCP client.

    Returns:
        Authenticated user UUID, or None when invalid/revoked.
    """
    token_hash = hash_token(raw_token)
    redis_key = f"auth:pat:{token_hash}"
    redis_available = False
    try:
        redis = _get_cache_redis_client()
        raw_cached = await cast("Awaitable[str | bytes | None]", redis.get(redis_key))
        redis_available = True
        if raw_cached is not None:
            parsed_id = _parse_cached_pat_user_id(raw_cached)
            if parsed_id is not None:
                _local_pat_set(token_hash, parsed_id)
                await _maybe_touch_pat_last_used(token_hash)
                return parsed_id
        _PAT_LOCAL_CACHE.pop(token_hash, None)
    except Exception:
        logger.debug(
            "Redis PAT cache lookup failed; checking local fallback", exc_info=True
        )

    if not redis_available:
        cached_user_id = _local_pat_get(token_hash)
        if cached_user_id is not None:
            return cached_user_id

    async with async_session_factory() as db:
        user = await authenticate_token(db, raw_token)
        if user is None:
            return None
        user_id = user.id
        await db.commit()

    _local_pat_set(token_hash, user_id)
    try:
        redis = _get_cache_redis_client()
        await cast(
            "Awaitable[object]",
            redis.set(redis_key, str(user_id), ex=_PAT_CACHE_TTL_SECONDS),
        )
        await cast(
            "Awaitable[object]",
            redis.set(
                f"auth:pat_touch:{token_hash}",
                "1",
                nx=True,
                ex=_PAT_TOUCH_TTL_SECONDS,
            ),
        )
    except Exception:
        logger.debug("Redis PAT cache write failed", exc_info=True)
    return user_id


async def _send_unauthorized(
    send: Send,
    code: str,
    detail: str,
) -> None:
    """Send a JSON 401 response from raw ASGI.

    Args:
        send: ASGI send callable.
        code: Stable error code.
        detail: Human-readable explanation.
    """
    body = json.dumps({"detail": detail, "error_code": code}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class PatAuthASGI:
    """Require a Personal Access Token on every Streamable HTTP request."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap one ASGI application.

        Args:
            app: Streamable HTTP handler.
        """
        self.app = app

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        """Authenticate the request before delegating to the MCP handler.

        Args:
            scope: ASGI scope.
            receive: ASGI receive callable.
            send: ASGI send callable.
        """
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        authorization = Headers(scope=scope).get("authorization", "")
        scheme, _, raw_token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not raw_token.strip():
            await _send_unauthorized(
                send, "auth.required", "A personal access token is required"
            )
            return
        user_id = await _authenticate_pat_cached(raw_token.strip())
        if user_id is None:
            await _send_unauthorized(
                send, "auth.invalid_token", "Invalid or revoked personal access token"
            )
            return
        token_handle = _current_user_id.set(user_id)
        try:
            await self.app(scope, receive, send)
        finally:
            _current_user_id.reset(token_handle)


mcp_http_app = PatAuthASGI(mcp_session_manager.asgi_app)


def create_mcp_asgi_app(
    allowed_hosts: Sequence[str] | None = None,
) -> Starlette:
    """Build a standalone ASGI application for isolated MCP deployment.

    Args:
        allowed_hosts: Optional explicit allowed Host header patterns.

    Returns:
        Starlette ASGI application serving `/mcp` (PAT-authenticated) and `/health`.
    """
    manager = create_mcp_session_manager(allowed_hosts=allowed_hosts)
    authed_mcp = PatAuthASGI(manager.asgi_app)

    @contextlib.asynccontextmanager
    async def _lifespan(_app: Starlette) -> AsyncGenerator[None]:
        async with manager.run():
            yield

    async def _health(_request: Request) -> JSONResponse:
        await asyncio.sleep(0)
        return JSONResponse({"status": "ok", "service": MCP_SERVER_NAME})

    app = Starlette(
        routes=[
            Route("/health", _health, methods=["GET"]),
            Mount("/mcp", app=authed_mcp),
        ],
        lifespan=_lifespan,
    )
    app.state.mcp_session_manager = manager
    return app


mcp_standalone_app = create_mcp_asgi_app()


async def resolve_stdio_user(identifier: str | None) -> User:
    """Resolve the local user identity for a stdio MCP session.

    Args:
        identifier: User email, UUID, or None to use the sole development user.

    Returns:
        Active user owning the local MCP session.

    Raises:
        RuntimeError: The identifier is missing, ambiguous, or unresolved.
    """
    async with async_session_factory() as db:
        if identifier:
            try:
                user_id = uuid.UUID(identifier)
            except ValueError:
                result = await db.execute(
                    select(User).where(User.email == identifier.strip().lower())
                )
                user = result.scalar_one_or_none()
            else:
                user = await db.get(User, user_id)
            if user is None or user.is_active is False:
                raise RuntimeError(f"MCP user '{identifier}' was not found")
            return user
        result = await db.execute(
            select(User)
            .where(User.is_active.is_(True))
            .order_by(User.created_at)
            .limit(2)
        )
        users = list(result.scalars().all())
        if len(users) != 1:
            raise RuntimeError(
                "Set STUDIO_MCP_USER to a user email or UUID; "
                f"{len(users)} local users are available"
            )
        return users[0]


async def _run_stdio(identifier: str | None) -> None:
    """Serve MCP over standard input/output.

    Args:
        identifier: Local user email or UUID.
    """
    user = await resolve_stdio_user(identifier)
    _current_user_id.set(user.id)
    initialization = mcp_server.create_initialization_options()
    async with stdio_server() as (read_stream, write_stream):
        await mcp_server.run(read_stream, write_stream, initialization)


def main(argv: list[str] | None = None) -> None:
    """Run the MCP stdio CLI.

    Args:
        argv: Optional argument list for tests.
    """
    parser = argparse.ArgumentParser(
        prog="studio-mcp",
        description="Expose AI Photo Studio editing tools over MCP stdio.",
    )
    parser.add_argument(
        "--user",
        default=os.getenv("STUDIO_MCP_USER"),
        help="Local user email or UUID (defaults to STUDIO_MCP_USER)",
    )
    args = parser.parse_args(argv)
    asyncio.run(_run_stdio(cast("str | None", args.user)))


if __name__ == "__main__":
    main()


__all__ = [
    "PatAuthASGI",
    "build_server",
    "clear_pat_cache",
    "create_mcp_asgi_app",
    "create_mcp_session_manager",
    "dispatch_tool",
    "invalidate_pat_cache",
    "main",
    "mcp_http_app",
    "mcp_server",
    "mcp_session_manager",
    "mcp_standalone_app",
    "resolve_stdio_user",
]
