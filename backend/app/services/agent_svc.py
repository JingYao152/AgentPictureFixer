"""Conversational agent thread persistence and atomic turn orchestration."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime, timedelta
import hashlib
import inspect
import json
import logging
from typing import TYPE_CHECKING, Any, cast
import uuid

from sqlalchemy import select

from app.agent.ambiguity import is_chinese_prompt
from app.agent.context_window import (
    ReferenceResolution,
    apply_reference_target,
    collect_edit_candidates,
    format_reference_context,
    reference_question,
    resolve_layer_mentions,
    resolve_reference,
)
from app.agent.graph import (
    PlanGraphState,
    PlanInstructionUnrecognizedError,
    plan_graph,
)
from app.agent.llm_factory import get_turn_timeout_seconds
from app.agent.mode_router import (
    ClarificationResult,
    RouteDecision,
    StylePresetTurn,
    build_style_preset_turn,
    clarify_instruction,
    match_style_preset,
    route_turn_mode,
    style_preset_blocked_reply,
)
from app.agent.plan import assemble_steps
from app.agent.planner import build_canvas_context
from app.agent.react import (
    CanvasSnapshot,
    SyncCommitResult,
    run_react_loop,
)
from app.agent.validator import PlanValidationError, validate_dag_plan
from app.models.agent_message import AgentMessage
from app.models.plan import ExecutionPlan
from app.models.revision import Revision
from app.models.session import EditSession
from app.schemas.agent import (
    AgentExecutionMode,
    AgentMessageResponse,
    AgentMessageRole,
    AgentStepEvent,
    AgentStopReason,
    AgentTurnResponse,
    ReactTraceEntry,
    ResolvedAgentMode,
    summarize_params,
)
from app.schemas.layer_doc import LayerDocument
from app.schemas.plan import DAGStep, PlanResponse
from app.services import queue_svc
from app.services.plan_svc import (
    PlanService,
    load_canvas_observation_context,
    load_planner_canvas_context,
    publish_plan_updated,
)
from app.services.queue_svc import get_redis_client
from app.services.revision_svc import commit_revision, revert_to_revision
from app.services.selection_svc import MASK_TOOLS
from app.worker.worker import publish_revision_updated, publish_session_event

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    import redis.asyncio as aioredis
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

_HISTORY_WINDOW_SIZE = 10
AGENT_TURN_IN_PROGRESS_ERROR_CODE = "agent.turn_in_progress"
_TURN_LOCK_TTL_SECONDS = 60
_TURN_LOCK_RENEW_INTERVAL_SECONDS = 20.0
_IDEMPOTENCY_TTL_SECONDS = 300

_LUA_RENEW_LOCK = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("EXPIRE", KEYS[1], ARGV[2])
else
    return 0
end
"""

_LUA_RELEASE_LOCK = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("DEL", KEYS[1])
else
    return 0
end
"""


class AgentTurnConflictError(RuntimeError):
    """Raised when a concurrent agent turn is already in progress for a session."""

    def __init__(self, session_id: uuid.UUID, detail: str | None = None) -> None:
        """Initialize the conflict error.

        Args:
            session_id: Session UUID experiencing turn contention.
            detail: Optional human-readable conflict explanation.
        """
        message = (
            detail or "Another agent turn is already in progress for this session."
        )
        super().__init__(message)
        self.session_id = session_id
        self.detail = message


def _get_cache_redis_client() -> aioredis.Redis:
    """Resolve the Redis client for cache/idempotency keys with Wave-2 compatibility.

    Returns:
        Async Redis client instance.
    """
    getter = getattr(queue_svc, "get_cache_redis_client", queue_svc.get_redis_client)
    return cast("aioredis.Redis", getter())


def _idempotency_redis_key(session_id: uuid.UUID, idempotency_key: str) -> str:
    """Build the session-scoped Redis key for an `Idempotency-Key` header.

    Args:
        session_id: Target session UUID.
        idempotency_key: Raw non-empty header value.

    Returns:
        Redis key of the form `idemp:agent_turn:{session_id}:{key_hash}`.
    """
    key_hash = hashlib.sha256(idempotency_key.strip().encode("utf-8")).hexdigest()[:32]
    return f"idemp:agent_turn:{session_id}:{key_hash}"


async def reserve_idempotency_key(
    session_id: uuid.UUID,
    idempotency_key: str,
) -> tuple[str | None, AgentTurnResponse | None]:
    """Reserve an `Idempotency-Key` in Redis or replay a completed response.

    Args:
        session_id: Target editing session UUID.
        idempotency_key: Raw `Idempotency-Key` header value.

    Returns:
        Tuple `(redis_key, cached_response)`:
        - `(None, cached_response)` when a completed response was replayed;
        - `(redis_key, None)` when this request acquired the `in_progress` marker;
        - `(None, None)` when Redis is unavailable (degraded pass-through).

    Raises:
        AgentTurnConflictError: When another request with the same key is still
            `in_progress`.
    """
    redis_key = _idempotency_redis_key(session_id, idempotency_key)
    marker = json.dumps({"state": "in_progress"})
    try:
        redis = _get_cache_redis_client()
        acquired = await redis.set(
            redis_key, marker, nx=True, ex=_IDEMPOTENCY_TTL_SECONDS
        )
    except Exception:
        logger.warning(
            "Redis unavailable for idempotency check; proceeding without cache",
            exc_info=True,
        )
        return None, None

    if acquired:
        return redis_key, None

    try:
        raw_existing = await redis.get(redis_key)
    except Exception:
        logger.warning(
            "Redis failed reading existing idempotency key; proceeding",
            exc_info=True,
        )
        return None, None

    if raw_existing is not None:
        raw_text = (
            raw_existing.decode("utf-8")
            if isinstance(raw_existing, bytes)
            else str(raw_existing)
        )
        try:
            record = json.loads(raw_text)
        except ValueError:
            record = {}
        if isinstance(record, dict):
            state = record.get("state")
            if state == "completed" and "payload" in record:
                return None, AgentTurnResponse.model_validate(record["payload"])
            if state == "in_progress":
                raise AgentTurnConflictError(
                    session_id,
                    "An identical idempotent agent turn is already in progress.",
                )

    raise AgentTurnConflictError(
        session_id,
        "An identical idempotent agent turn is already in progress.",
    )


async def complete_idempotency_key(
    redis_key: str | None,
    response: AgentTurnResponse,
) -> None:
    """Persist the completed `AgentTurnResponse` for an idempotency key.

    Args:
        redis_key: Reserved Redis key, or None if idempotency is inactive.
        response: Completed turn response payload.
    """
    if not redis_key:
        return
    record = json.dumps(
        {"state": "completed", "payload": response.model_dump(mode="json")}
    )
    try:
        redis = _get_cache_redis_client()
        await redis.set(redis_key, record, ex=_IDEMPOTENCY_TTL_SECONDS)
    except Exception:
        logger.warning("Failed to persist completed idempotency record", exc_info=True)


async def release_idempotency_key(redis_key: str | None) -> None:
    """Delete an `in_progress` idempotency marker after failure so retries succeed.

    Args:
        redis_key: Reserved Redis key, or None if idempotency is inactive.
    """
    if not redis_key:
        return
    try:
        redis = _get_cache_redis_client()
        await redis.delete(redis_key)
    except Exception:
        logger.warning("Failed to delete in-progress idempotency marker", exc_info=True)


@contextlib.asynccontextmanager
async def session_turn_lock(
    session_id: uuid.UUID,
    *,
    ttl_seconds: int = _TURN_LOCK_TTL_SECONDS,
    renew_interval_seconds: float = _TURN_LOCK_RENEW_INTERVAL_SECONDS,
) -> AsyncGenerator[None]:
    """Acquire a session-scoped Redis distributed lock with background renewal.

    Args:
        session_id: Target editing session UUID.
        ttl_seconds: Lock TTL in seconds (default 60s).
        renew_interval_seconds: Renewal interval in seconds (default 20s).

    Yields:
        None while the session turn lock is held.

    Raises:
        AgentTurnConflictError: When another turn already holds the lock.
    """
    lock_key = f"lock:agent_turn:{session_id}"
    owner_token = uuid.uuid4().hex
    redis: aioredis.Redis | None = None
    acquired = False
    try:
        redis = get_redis_client()
        result = await redis.set(lock_key, owner_token, nx=True, ex=ttl_seconds)
        acquired = bool(result)
    except Exception:
        logger.warning(
            "Redis unavailable for session turn lock; running degraded for session=%s",
            session_id,
            exc_info=True,
        )
        yield
        return

    if not acquired:
        raise AgentTurnConflictError(session_id)

    async def _renew_loop() -> None:
        while True:
            await asyncio.sleep(renew_interval_seconds)
            if redis is None:
                return
            try:
                renewed = await cast("Any", redis).eval(
                    _LUA_RENEW_LOCK, 1, lock_key, owner_token, str(ttl_seconds)
                )
                if renewed == 0:
                    return
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning(
                    "Failed to renew session turn lock for session=%s",
                    session_id,
                    exc_info=True,
                )

    renew_task = asyncio.create_task(_renew_loop())
    try:
        yield
    finally:
        renew_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await renew_task
        if redis is not None:
            try:
                await cast("Any", redis).eval(
                    _LUA_RELEASE_LOCK, 1, lock_key, owner_token
                )
            except Exception:
                logger.warning(
                    "Failed to release session turn lock for session=%s",
                    session_id,
                    exc_info=True,
                )


async def publish_agent_step(
    redis_client: aioredis.Redis,
    *,
    session_id: uuid.UUID,
    message_id: uuid.UUID,
    entry: ReactTraceEntry,
) -> None:
    """Broadcast one ReAct iteration step on the session SSE channel.

    Args:
        redis_client: Active async Redis client.
        session_id: Owning editing session UUID.
        message_id: Assistant message / turn UUID.
        entry: Bounded trace entry for the completed iteration.
    """
    payload = AgentStepEvent(
        session_id=session_id,
        turn_id=message_id,
        message_id=message_id,
        iteration=entry.iteration,
        tool=entry.tool,
        status=entry.status,
        revision_id=entry.revision_id,
        revision_number=entry.revision_number,
        observation=entry.observation,
    ).model_dump(mode="json")
    try:
        await publish_session_event(redis_client, str(session_id), payload)
    except Exception:
        logger.exception(
            "Failed to publish agent_step SSE event for session %s", session_id
        )


class _DbReactRuntime:
    """Database-backed ReAct runtime reusing revision commits and SSE events."""

    def __init__(
        self,
        db: AsyncSession,
        *,
        session_id: uuid.UUID,
        message_id: uuid.UUID,
        include_selection: bool,
    ) -> None:
        """Initialize the DB-backed ReAct runtime.

        Args:
            db: Active async database session.
            session_id: Target editing session UUID.
            message_id: Assistant message UUID for SSE correlation.
            include_selection: Whether active selection is included in context.
        """
        self._db = db
        self._session_id = session_id
        self._message_id = message_id
        self._include_selection = include_selection

    async def load_snapshot(self) -> CanvasSnapshot:
        """Re-read the current session revision and document from the database.

        Returns:
            Current `CanvasSnapshot`.
        """
        session = await self._db.get(
            EditSession, self._session_id, populate_existing=True
        )
        rev_id = (
            session.current_revision_id if isinstance(session, EditSession) else None
        )
        rev_num = 0
        doc = LayerDocument()
        if rev_id is not None:
            revision = await self._db.get(Revision, rev_id, populate_existing=True)
            if isinstance(revision, Revision):
                rev_num = revision.revision_number
                doc = LayerDocument.model_validate(revision.document)
        context, _ = await load_canvas_observation_context(
            self._db,
            session if isinstance(session, EditSession) else None,
            rev_id,
            include_selection=self._include_selection,
        )
        # Release the pooled connection before the next model call.
        await self._db.commit()
        return CanvasSnapshot(
            revision_id=rev_id,
            revision_number=rev_num,
            document=doc,
            canvas_context=context,
        )

    async def commit_document(
        self,
        *,
        document: LayerDocument,
        base_revision_id: uuid.UUID | None,
        action_summary: str,
    ) -> SyncCommitResult:
        """Commit a mutated document as a new revision and release the transaction.

        Args:
            document: Mutated LayerDocument snapshot.
            base_revision_id: Expected current revision UUID.
            action_summary: Human-readable edit summary.

        Returns:
            Committed `SyncCommitResult` with refreshed canvas context.
        """
        new_rev = await commit_revision(
            self._db,
            session_id=self._session_id,
            base_revision_id=base_revision_id,
            document=document,
            action_summary=action_summary,
        )
        await self._db.commit()
        await publish_revision_updated(get_redis_client(), self._session_id, new_rev)
        session = await self._db.get(
            EditSession, self._session_id, populate_existing=True
        )
        context, _ = await load_canvas_observation_context(
            self._db,
            session if isinstance(session, EditSession) else None,
            new_rev.id,
            include_selection=self._include_selection,
        )
        # Release the read transaction before the next model call.
        await self._db.commit()
        return SyncCommitResult(
            revision_id=new_rev.id,
            revision_number=new_rev.revision_number,
            document=document,
            canvas_context=context,
            summary=action_summary,
        )

    async def revert_revision(
        self,
        *,
        target_revision_number: int | None,
    ) -> SyncCommitResult:
        """Revert the session to a prior revision and commit immediately.

        Args:
            target_revision_number: Explicit revision number, or None for previous.

        Returns:
            Committed `SyncCommitResult` with restored document and context.
        """
        new_rev = await revert_to_revision(
            self._db,
            session_id=self._session_id,
            target_revision_number=target_revision_number,
        )
        await self._db.commit()
        await publish_revision_updated(get_redis_client(), self._session_id, new_rev)
        doc = LayerDocument.model_validate(new_rev.document)
        session = await self._db.get(
            EditSession, self._session_id, populate_existing=True
        )
        context, _ = await load_canvas_observation_context(
            self._db,
            session if isinstance(session, EditSession) else None,
            new_rev.id,
            include_selection=self._include_selection,
        )
        # Release the read transaction before the next model call.
        await self._db.commit()
        return SyncCommitResult(
            revision_id=new_rev.id,
            revision_number=new_rev.revision_number,
            document=doc,
            canvas_context=context,
            summary=new_rev.action_summary or "Reverted revision",
        )

    async def emit_step(self, entry: ReactTraceEntry) -> None:
        """Publish an `agent_step` SSE event for the completed iteration.

        Args:
            entry: Bounded trace entry for the iteration.
        """
        await publish_agent_step(
            get_redis_client(),
            session_id=self._session_id,
            message_id=self._message_id,
            entry=entry,
        )


async def _load_plans_by_id(
    db: AsyncSession, messages: list[AgentMessage]
) -> dict[uuid.UUID, ExecutionPlan]:
    """Load execution plans referenced by a list of messages.

    Args:
        db: Active database session.
        messages: Messages whose `plan_id` references should be resolved.

    Returns:
        Mapping from plan UUID to ExecutionPlan row.
    """
    plan_ids = {msg.plan_id for msg in messages if msg.plan_id is not None}
    if not plan_ids:
        return {}
    result = await db.execute(
        select(ExecutionPlan).where(ExecutionPlan.id.in_(plan_ids))
    )
    return {
        plan.id: plan
        for plan in result.scalars().all()
        if isinstance(plan, ExecutionPlan)
    }


def _to_message_response(
    message: AgentMessage,
    plan: ExecutionPlan | None = None,
) -> AgentMessageResponse:
    """Serialize an AgentMessage without triggering lazy relationship loads.

    Args:
        message: Persisted AgentMessage row.
        plan: Optional preloaded ExecutionPlan linked to the message.

    Returns:
        Serialized AgentMessageResponse schema.
    """
    return AgentMessageResponse(
        id=message.id,
        session_id=message.session_id,
        role=cast("AgentMessageRole", message.role),
        content=message.content,
        plan_id=message.plan_id,
        revision_id=message.revision_id,
        meta=dict(message.meta or {}),
        created_at=message.created_at,
        plan=PlanResponse.model_validate(plan) if plan is not None else None,
    )


def _summarize_plan_for_history(plan: ExecutionPlan) -> str:
    """Format a compact plan execution summary for the LLM history window.

    Args:
        plan: Linked ExecutionPlan row.

    Returns:
        Compact status and step summary string.
    """
    steps = [DAGStep.model_validate(step) for step in plan.dag_steps or []]
    step_parts = [f"{step.tool_name}({step.status})" for step in steps]
    summary = f"status={plan.status}; steps=[{', '.join(step_parts)}]"
    if plan.error_message:
        summary += f"; error={plan.error_message}"
    return summary


def _summarize_react_for_history(meta: dict[str, Any]) -> str | None:
    """Format a compact ReAct trace summary without documents or assets.

    Args:
        meta: Persisted assistant message metadata dictionary.

    Returns:
        Compact summary string, or None when no trace entries exist.
    """
    raw_trace = meta.get("react_trace")
    if not isinstance(raw_trace, list) or not raw_trace:
        return None
    step_parts: list[str] = []
    for raw_item in cast("list[object]", raw_trace)[:6]:
        if not isinstance(raw_item, dict):
            continue
        item = cast("dict[str, Any]", raw_item)
        tool = str(item.get("tool") or "")
        if not tool:
            continue
        status = str(item.get("status") or "")
        params = summarize_params(item.get("params_summary"))
        param_str = ", ".join(f"{k}={v}" for k, v in list(params.items())[:4])
        rev_num = item.get("revision_number")
        rev_part = f"rev=#{rev_num}" if rev_num is not None else ""
        details = [part for part in (param_str, status, rev_part) if part]
        step_parts.append(f"{tool}({'; '.join(details)})")
    if not step_parts:
        return None
    stop_reason = str(meta.get("stop_reason") or "completed")
    return f"stop={stop_reason}; steps=[{', '.join(step_parts)}]"


def _summarize_plan_for_user(
    steps: list[DAGStep],
    plan_status: str,
) -> str:
    """Build a concise user-facing summary without step counts or tool names.

    Args:
        steps: Validated DAG steps in the plan.
        plan_status: Current plan status.

    Returns:
        Human-readable assistant message text.
    """
    descriptions = [
        step.description.strip()
        for step in steps
        if step.description and step.description.strip()
    ]
    preview = "; ".join(descriptions[:3])

    if plan_status == "failed":
        if preview:
            return f"Edit failed: {preview}."
        return "Edit failed."

    if plan_status == "completed":
        if preview:
            return f"Applied edit: {preview}."
        return "Applied edit."

    if plan_status == "pending_confirm":
        if preview:
            return f"Prepared edit plan for confirmation: {preview}."
        return "Prepared edit plan awaiting your confirmation."

    if preview:
        return f"Applying edit: {preview}."
    return "Applying edit."


async def _next_turn_timestamps(
    db: AsyncSession, session_id: uuid.UUID
) -> tuple[datetime, datetime]:
    """Compute strictly monotonic UTC timestamps for a user/assistant turn pair.

    Args:
        db: Active database session.
        session_id: Target editing session UUID.

    Returns:
        Tuple of `(user_created_at, assistant_created_at)`.
    """
    now = datetime.now(UTC)
    latest: datetime | None = None
    try:
        result = await db.execute(
            select(AgentMessage.created_at)
            .where(AgentMessage.session_id == session_id)
            .order_by(AgentMessage.created_at.desc())
            .limit(1)
        )
        candidate = result.scalar_one_or_none()
        if isinstance(candidate, datetime):
            latest = candidate if candidate.tzinfo else candidate.replace(tzinfo=UTC)
    except Exception:
        latest = None

    user_created_at = (
        max(now, latest + timedelta(milliseconds=1)) if latest is not None else now
    )
    assistant_created_at = user_created_at + timedelta(milliseconds=1)
    return user_created_at, assistant_created_at


async def _load_recent_messages(
    db: AsyncSession, session_id: uuid.UUID
) -> tuple[list[AgentMessage], dict[uuid.UUID, ExecutionPlan]]:
    """Load the conversation window with plans referenced by its messages.

    Args:
        db: Active database session.
        session_id: Target editing session UUID.

    Returns:
        Chronological messages and a mapping from plan UUID to ExecutionPlan.
    """
    result = await db.execute(
        select(AgentMessage)
        .where(AgentMessage.session_id == session_id)
        .order_by(AgentMessage.created_at.desc(), AgentMessage.id.desc())
        .limit(_HISTORY_WINDOW_SIZE)
    )
    recent = [msg for msg in result.scalars().all() if isinstance(msg, AgentMessage)]
    chronological = list(reversed(recent))
    plans_by_id = await _load_plans_by_id(db, chronological)
    return chronological, plans_by_id


def _history_entries(
    messages: list[AgentMessage],
    plans_by_id: dict[uuid.UUID, ExecutionPlan],
) -> list[dict[str, Any]]:
    """Build compact planner history entries from a message window.

    Args:
        messages: Chronological messages in the conversation window.
        plans_by_id: Execution plans referenced by those messages.

    Returns:
        Chronological history entries with optional plan or ReAct summaries.
    """
    history: list[dict[str, Any]] = []
    for msg in messages:
        entry: dict[str, Any] = {"role": msg.role, "content": msg.content}
        if msg.plan_id is not None and msg.plan_id in plans_by_id:
            entry["plan_summary"] = _summarize_plan_for_history(
                plans_by_id[msg.plan_id]
            )
        if isinstance(msg.meta, dict):
            react_summary = _summarize_react_for_history(msg.meta)
            if react_summary:
                entry["react_summary"] = react_summary
        history.append(entry)
    return history


async def _load_session_document(
    db: AsyncSession, revision_id: uuid.UUID | None
) -> LayerDocument | None:
    """Load the current layer document for reference resolution.

    Args:
        db: Active database session.
        revision_id: Current session revision UUID, if any.

    Returns:
        Current LayerDocument, or None when the revision is unavailable.
    """
    if revision_id is None:
        return None
    revision = await db.get(Revision, revision_id)
    if not isinstance(revision, Revision):
        return None
    return LayerDocument.model_validate(revision.document)


async def _load_lightweight_canvas_context(
    db: AsyncSession, revision_id: uuid.UUID | None
) -> str:
    """Build a text-only layer summary for clarify turns without observing pixels.

    Args:
        db: Active database session.
        revision_id: Current session revision UUID, if any.

    Returns:
        Compact text canvas context string.
    """
    if revision_id is None:
        return ""
    revision = await db.get(Revision, revision_id)
    if not isinstance(revision, Revision):
        return ""
    doc = LayerDocument.model_validate(revision.document)
    return build_canvas_context(
        doc,
        revision.revision_number,
        active_selection=False,
        active_mask_id=None,
    )


def _apply_plan_reference(steps: list[DAGStep], target_layer_id: str) -> DAGStep | None:
    """Bind plan steps to a resolved reference target.

    Args:
        steps: Validated plan steps, mutated when a default target is filled.
        target_layer_id: Layer id resolved from the follow-up reference.

    Returns:
        The first step that explicitly targets another layer, or None.
    """
    for step in steps:
        params = dict(step.input_params)
        action = apply_reference_target(step.tool_name, params, target_layer_id)
        if action == "filled":
            step.input_params = params
        elif action == "conflict":
            return step
    return None


def _target_conflict_reply(prompt: str, resolution: ReferenceResolution) -> str:
    """Build a localized reply for a plan that contradicts the resolved target.

    Args:
        prompt: Original user prompt.
        resolution: Resolved reference target.

    Returns:
        Human-readable refusal text.
    """
    target = resolution.target_name or resolution.target_layer_id or "the layer"
    if is_chinese_prompt(prompt):
        return (
            f"模型计划改动的图层不是「它」指向的图层「{target}」, "
            "因此没有应用任何修改。请明确要调整的图层。"
        )
    return (
        f"The planned edit targeted a different layer than '{target}'. "
        "Nothing was applied; please name the layer to edit."
    )


async def _load_current_document(
    db: AsyncSession, revision_id: uuid.UUID | None
) -> LayerDocument:
    """Load the current revision document for deterministic preset targeting.

    Args:
        db: Active database session.
        revision_id: Current session revision UUID, if any.

    Returns:
        Current `LayerDocument`, or an empty document when no revision exists.
    """
    if revision_id is None:
        return LayerDocument()
    revision = await db.get(Revision, revision_id)
    if not isinstance(revision, Revision):
        return LayerDocument()
    return LayerDocument.model_validate(revision.document)


async def list_messages(
    db: AsyncSession, session_id: uuid.UUID
) -> list[AgentMessageResponse]:
    """List all persisted messages for a session in ascending creation order.

    Args:
        db: Active database session.
        session_id: Target editing session UUID.

    Returns:
        Ordered list of serialized messages with embedded plan summaries.
    """
    result = await db.execute(
        select(AgentMessage)
        .where(AgentMessage.session_id == session_id)
        .order_by(AgentMessage.created_at.asc(), AgentMessage.id.asc())
    )
    messages = [msg for msg in result.scalars().all() if isinstance(msg, AgentMessage)]
    plans_by_id = await _load_plans_by_id(db, messages)
    return [
        _to_message_response(
            msg, plans_by_id.get(msg.plan_id) if msg.plan_id is not None else None
        )
        for msg in messages
    ]


async def _run_clarify_turn(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    base_revision_id: uuid.UUID | None,
    prompt: str,
    include_selection: bool,
    requested_mode: AgentExecutionMode,
    canvas_context: str,
    history: list[dict[str, Any]],
    clarification: ClarificationResult | None = None,
) -> AgentTurnResponse:
    """Execute the tool-free clarification branch and persist messages atomically.

    Args:
        db: Active database session.
        session_id: Target editing session UUID.
        base_revision_id: Current session revision UUID.
        prompt: User prompt text.
        include_selection: Selection inclusion flag.
        requested_mode: Requested execution mode (`auto`).
        canvas_context: Current canvas summary string.
        history: Recent conversation history entries.
        clarification: Prebuilt deterministic reply that skips the model call.

    Returns:
        Persisted clarification turn response with `plan=None`.
    """
    await db.commit()
    if clarification is not None:
        result = clarification
    else:
        raw_clarify: object = clarify_instruction(
            prompt, canvas_context, history=history
        )
        result = (
            await raw_clarify
            if inspect.isawaitable(raw_clarify)
            else cast("ClarificationResult", raw_clarify)
        )
    user_created_at, assistant_created_at = await _next_turn_timestamps(db, session_id)

    user_msg = AgentMessage(
        id=uuid.uuid4(),
        session_id=session_id,
        role="user",
        content=prompt,
        meta={
            "include_selection": include_selection,
            "agent_mode_requested": requested_mode,
        },
        created_at=user_created_at,
    )
    assistant_meta: dict[str, Any] = {
        "mode": "reply",
        "clarification": True,
        "agent_mode": requested_mode,
        "resolved_mode": "clarify",
        "iterations": 0,
        "stop_reason": "clarification",
    }
    if result.suggestions:
        assistant_meta["suggestions"] = result.suggestions
        assistant_meta["options"] = result.suggestions

    assistant_msg = AgentMessage(
        id=uuid.uuid4(),
        session_id=session_id,
        role="assistant",
        content=result.reply_text,
        plan_id=None,
        revision_id=base_revision_id,
        meta=assistant_meta,
        created_at=assistant_created_at,
    )
    db.add(user_msg)
    db.add(assistant_msg)
    await db.commit()
    await db.refresh(user_msg)
    await db.refresh(assistant_msg)
    return AgentTurnResponse(
        user_message=_to_message_response(user_msg),
        assistant_message=_to_message_response(assistant_msg),
        plan=None,
        resolved_mode="clarify",
        iterations=0,
        stop_reason="clarification",
    )


async def _run_reference_reply_turn(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    base_revision_id: uuid.UUID | None,
    prompt: str,
    include_selection: bool,
    requested_mode: AgentExecutionMode,
    reply_text: str,
    options: list[str],
    resolved_mode: ResolvedAgentMode,
    stop_reason: AgentStopReason,
    blocked_reason: str,
) -> AgentTurnResponse:
    """Persist a tool-free reply for an unusable or rejected follow-up reference.

    Args:
        db: Active database session.
        session_id: Target editing session UUID.
        base_revision_id: Current session revision UUID.
        prompt: User prompt text.
        include_selection: Selection inclusion flag.
        requested_mode: Requested execution mode.
        reply_text: Targeted question or refusal text.
        options: Up to three selectable layer or action options.
        resolved_mode: Reported resolution mode for the turn.
        stop_reason: Terminal stop reason for the turn.
        blocked_reason: Stable machine-readable reason for the block.

    Returns:
        Persisted turn response with `plan=None`.
    """
    await db.commit()
    user_created_at, assistant_created_at = await _next_turn_timestamps(db, session_id)

    user_msg = AgentMessage(
        id=uuid.uuid4(),
        session_id=session_id,
        role="user",
        content=prompt,
        meta={
            "include_selection": include_selection,
            "agent_mode_requested": requested_mode,
        },
        created_at=user_created_at,
    )
    assistant_meta: dict[str, Any] = {
        "mode": "reply",
        "agent_mode": requested_mode,
        "resolved_mode": resolved_mode,
        "iterations": 0,
        "stop_reason": stop_reason,
        "reference_blocked": blocked_reason,
    }
    if stop_reason == "clarification":
        assistant_meta["clarification"] = True
    if options:
        assistant_meta["options"] = options
        assistant_meta["suggestions"] = options

    assistant_msg = AgentMessage(
        id=uuid.uuid4(),
        session_id=session_id,
        role="assistant",
        content=reply_text,
        plan_id=None,
        revision_id=base_revision_id,
        meta=assistant_meta,
        created_at=assistant_created_at,
    )
    db.add(user_msg)
    db.add(assistant_msg)
    await db.commit()
    await db.refresh(user_msg)
    await db.refresh(assistant_msg)
    return AgentTurnResponse(
        user_message=_to_message_response(user_msg),
        assistant_message=_to_message_response(assistant_msg),
        plan=None,
        resolved_mode=resolved_mode,
        iterations=0,
        stop_reason=stop_reason,
    )


async def _run_react_turn(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    base_revision_id: uuid.UUID | None,
    prompt: str,
    include_selection: bool,
    requested_mode: AgentExecutionMode,
    history: list[dict[str, Any]],
    active_mask_id: uuid.UUID | None,
    observation: dict[str, Any] | None,
    resolved_target_layer_id: str | None = None,
    reference_context: str | None = None,
    reference_layer_ids: list[str] | None = None,
) -> AgentTurnResponse:
    """Execute the ReAct branch, persist trace, and handle async handoff.

    Args:
        db: Active database session.
        session_id: Target editing session UUID.
        base_revision_id: Starting session revision UUID.
        prompt: User editing instruction.
        include_selection: Selection inclusion flag.
        requested_mode: Requested execution mode.
        history: Recent conversation history entries.
        active_mask_id: Active selection mask UUID, if any.
        observation: Optional initial visual observation payload.
        resolved_target_layer_id: Layer id resolved from a follow-up reference.
        reference_context: Model-facing description of the resolved target.
        reference_layer_ids: Layer ids resolved from `@` mentions.

    Returns:
        Persisted ReAct turn response with bounded trace and optional handoff plan.
    """
    await db.commit()
    assistant_msg_id = uuid.uuid4()
    runtime = _DbReactRuntime(
        db,
        session_id=session_id,
        message_id=assistant_msg_id,
        include_selection=include_selection,
    )
    react_result = await run_react_loop(
        session_id=session_id,
        message_id=assistant_msg_id,
        prompt=prompt,
        runtime=runtime,
        history=history,
        active_mask_id=active_mask_id,
        include_selection=include_selection,
        observation=observation,
        resolved_target_layer_id=resolved_target_layer_id,
        reference_context=reference_context,
        reference_layer_ids=reference_layer_ids,
    )

    trace_payload = [entry.model_dump(mode="json") for entry in react_result.trace]
    user_created_at, assistant_created_at = await _next_turn_timestamps(db, session_id)
    user_msg = AgentMessage(
        id=uuid.uuid4(),
        session_id=session_id,
        role="user",
        content=prompt,
        meta={
            "include_selection": include_selection,
            "agent_mode_requested": requested_mode,
        },
        created_at=user_created_at,
    )

    handoff_plan_obj: ExecutionPlan | None = None
    stop_reason: AgentStopReason = react_result.stop_reason
    error_text = react_result.error
    reply_text = react_result.reply_text

    if stop_reason == "async_handoff" and react_result.handoff_plan is not None:
        raw_step = dict(react_result.handoff_plan)
        raw_params = dict(cast("dict[str, Any]", raw_step.get("params") or {}))
        tool_name = str(raw_step.get("tool") or "")
        if (
            tool_name in MASK_TOOLS
            and not raw_params.get("mask_asset_id")
            and include_selection
            and active_mask_id is not None
        ):
            raw_params["mask_asset_id"] = str(active_mask_id)
        steps = assemble_steps([{"tool": tool_name, "params": raw_params}])
        try:
            validated_steps = validate_dag_plan(
                steps,
                has_active_selection=bool(include_selection and active_mask_id),
            )
        except PlanValidationError as exc:
            stop_reason = "validation_failed"
            error_text = str(exc)
            reply_text = f"Could not hand off async step: {exc}"
        else:
            plan_id = uuid.uuid4()
            handoff_plan_obj = ExecutionPlan(
                id=plan_id,
                session_id=session_id,
                base_revision_id=react_result.latest_revision_id or base_revision_id,
                started_revision_id=None,
                user_prompt=prompt,
                status="running",
                verify_status="none",
                verify_round=0,
                dag_steps=[step.model_dump(mode="json") for step in validated_steps],
                error_message=None,
                created_at=user_created_at,
            )

    assistant_meta: dict[str, Any] = {
        "mode": "react",
        "agent_mode": requested_mode,
        "resolved_mode": "react",
        "iterations": react_result.iterations,
        "stop_reason": stop_reason,
        "react_trace": trace_payload,
        "include_selection": include_selection,
    }
    if error_text:
        assistant_meta["error"] = error_text

    assistant_msg = AgentMessage(
        id=assistant_msg_id,
        session_id=session_id,
        role="assistant",
        content=reply_text,
        plan_id=handoff_plan_obj.id if handoff_plan_obj is not None else None,
        revision_id=react_result.latest_revision_id or base_revision_id,
        meta=assistant_meta,
        created_at=assistant_created_at,
    )

    db.add(user_msg)
    if handoff_plan_obj is not None:
        db.add(handoff_plan_obj)
        await db.flush()
    db.add(assistant_msg)
    await db.commit()
    await db.refresh(user_msg)
    if handoff_plan_obj is not None:
        await db.refresh(handoff_plan_obj)
    await db.refresh(assistant_msg)

    if handoff_plan_obj is not None:
        await publish_plan_updated(get_redis_client(), handoff_plan_obj)
        handoff_plan_obj = await PlanService.advance_plan(handoff_plan_obj, db)
        assistant_msg.meta = {
            **(assistant_msg.meta or {}),
            "plan_status": handoff_plan_obj.status,
        }
        if handoff_plan_obj.status == "completed":
            updated_session = await db.get(
                EditSession, session_id, populate_existing=True
            )
            if (
                isinstance(updated_session, EditSession)
                and updated_session.current_revision_id is not None
            ):
                assistant_msg.revision_id = updated_session.current_revision_id
        await db.commit()
        await db.refresh(assistant_msg)

    return AgentTurnResponse(
        user_message=_to_message_response(user_msg),
        assistant_message=_to_message_response(assistant_msg, handoff_plan_obj),
        plan=(
            PlanResponse.model_validate(handoff_plan_obj)
            if handoff_plan_obj is not None
            else None
        ),
        resolved_mode="react",
        iterations=react_result.iterations,
        stop_reason=stop_reason,
    )


async def _persist_timeout_fallback_turn(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    base_revision_id: uuid.UUID | None,
    prompt: str,
    include_selection: bool,
    requested_mode: AgentExecutionMode,
    resolved_mode: ResolvedAgentMode,
    timeout_seconds: float,
) -> AgentTurnResponse:
    """Persist a structured fallback turn when the outer turn budget expires.

    Args:
        db: Active database session.
        session_id: Target editing session UUID.
        base_revision_id: Initial session revision UUID before the turn started.
        prompt: User prompt text.
        include_selection: Selection inclusion flag.
        requested_mode: Requested execution mode.
        resolved_mode: Resolved execution mode.
        timeout_seconds: Elapsed outer timeout budget in seconds.

    Returns:
        Persisted fallback `AgentTurnResponse` with `stop_reason="model_unavailable"`.
    """
    await db.rollback()
    latest_session = await db.get(EditSession, session_id, populate_existing=True)
    latest_revision_id = (
        latest_session.current_revision_id
        if isinstance(latest_session, EditSession)
        and latest_session.current_revision_id is not None
        else base_revision_id
    )
    user_created_at, assistant_created_at = await _next_turn_timestamps(db, session_id)
    user_msg = AgentMessage(
        id=uuid.uuid4(),
        session_id=session_id,
        role="user",
        content=prompt,
        meta={
            "include_selection": include_selection,
            "agent_mode_requested": requested_mode,
        },
        created_at=user_created_at,
    )
    fallback_text = (
        "处理超时, 请稍后重试; 已完成的修改已保留。"
        if is_chinese_prompt(prompt)
        else (
            "This request timed out before completion. "
            "Any earlier edits were preserved; please try again."
        )
    )
    assistant_msg = AgentMessage(
        id=uuid.uuid4(),
        session_id=session_id,
        role="assistant",
        content=fallback_text,
        plan_id=None,
        revision_id=latest_revision_id,
        meta={
            "mode": "reply",
            "agent_mode": requested_mode,
            "resolved_mode": resolved_mode,
            "iterations": 0,
            "stop_reason": "model_unavailable",
            "error": f"Agent turn timed out after {timeout_seconds:.0f}s budget",
        },
        created_at=assistant_created_at,
    )
    db.add(user_msg)
    db.add(assistant_msg)
    await db.commit()
    await db.refresh(user_msg)
    await db.refresh(assistant_msg)
    return AgentTurnResponse(
        user_message=_to_message_response(user_msg),
        assistant_message=_to_message_response(assistant_msg),
        plan=None,
        resolved_mode=resolved_mode,
        iterations=0,
        stop_reason="model_unavailable",
    )


async def create_turn(
    db: AsyncSession,
    *,
    session: EditSession,
    prompt: str,
    include_selection: bool = True,
    mode: AgentExecutionMode = "auto",
) -> AgentTurnResponse:
    """Process one conversational turn and persist messages atomically.

    Routes the turn to `clarify`, `react`, or `plan` based on `mode` and
    deterministic routing rules, releasing the database transaction before
    invoking any external model, and enforces the 45-second outer turn budget.

    Args:
        db: Active database session.
        session: Owned editing session.
        prompt: User message or editing instruction.
        include_selection: Whether to include active selection state in context.
        mode: Requested execution mode (`auto`, `react`, or `plan`).

    Returns:
        Persisted user message, assistant message, optional plan, and mode info.
    """
    session_id = session.id
    base_revision_id = session.current_revision_id
    decision = route_turn_mode(prompt, requested_mode=mode)
    timeout_seconds = get_turn_timeout_seconds()
    async with session_turn_lock(session_id):
        try:
            return await asyncio.wait_for(
                _execute_create_turn(
                    db,
                    session=session,
                    prompt=prompt,
                    include_selection=include_selection,
                    mode=mode,
                    decision=decision,
                ),
                timeout=timeout_seconds,
            )
        except TimeoutError:
            logger.warning(
                "Agent turn timed out after %.1fs budget for session=%s",
                timeout_seconds,
                session_id,
            )
            return await _persist_timeout_fallback_turn(
                db,
                session_id=session_id,
                base_revision_id=base_revision_id,
                prompt=prompt,
                include_selection=include_selection,
                requested_mode=mode,
                resolved_mode=decision.resolved_mode,
                timeout_seconds=timeout_seconds,
            )


async def _execute_create_turn(
    db: AsyncSession,
    *,
    session: EditSession,
    prompt: str,
    include_selection: bool,
    mode: AgentExecutionMode,
    decision: RouteDecision,
) -> AgentTurnResponse:
    """Execute one routed agent turn within the outer timeout guard.

    Args:
        db: Active database session.
        session: Owned editing session.
        prompt: User prompt text.
        include_selection: Whether to include active selection state.
        mode: Requested execution mode.
        decision: Resolved mode-routing decision.

    Returns:
        Persisted `AgentTurnResponse`.

    Raises:
        PlanInstructionUnrecognizedError: When planning fails validation or
            matches no editing tool.
    """
    session_id = session.id
    base_revision_id = session.current_revision_id
    messages, plans_by_id = await _load_recent_messages(db, session_id)
    history = _history_entries(messages, plans_by_id)

    preset_turn: StylePresetTurn | None = None
    preset = (
        match_style_preset(prompt)
        if mode == "auto" and decision.resolved_mode == "plan"
        else None
    )
    if preset is not None:
        document = await _load_current_document(db, base_revision_id)
        preset_turn = build_style_preset_turn(preset, document)
        if preset_turn.step is None and preset_turn.blocked_reason is not None:
            return await _run_clarify_turn(
                db,
                session_id=session_id,
                base_revision_id=base_revision_id,
                prompt=prompt,
                include_selection=include_selection,
                requested_mode=mode,
                canvas_context="",
                history=history,
                clarification=style_preset_blocked_reply(
                    preset, preset_turn.blocked_reason, prompt
                ),
            )

    if decision.resolved_mode == "clarify":
        clarify_context = await _load_lightweight_canvas_context(db, base_revision_id)
        return await _run_clarify_turn(
            db,
            session_id=session_id,
            base_revision_id=base_revision_id,
            prompt=prompt,
            include_selection=include_selection,
            requested_mode=mode,
            canvas_context=clarify_context,
            history=history,
        )

    if preset_turn is not None:
        canvas_context, active_mask_id, observation = "", None, None
    else:
        canvas_context, active_mask_id, observation = await load_planner_canvas_context(
            db,
            session,
            base_revision_id,
            include_selection=include_selection,
        )

    document = await _load_session_document(db, base_revision_id)
    reference_layer_ids = (
        resolve_layer_mentions(prompt, document) if document is not None else []
    )
    reference = resolve_reference(
        prompt,
        document,
        collect_edit_candidates(messages, plans_by_id),
        include_selection=include_selection,
        active_mask_id=active_mask_id,
    )
    if reference is not None and reference.blocked is not None:
        reply_text, options = reference_question(prompt, reference, document)
        return await _run_reference_reply_turn(
            db,
            session_id=session_id,
            base_revision_id=base_revision_id,
            prompt=prompt,
            include_selection=include_selection,
            requested_mode=mode,
            reply_text=reply_text,
            options=options,
            resolved_mode="clarify",
            stop_reason="clarification",
            blocked_reason=reference.blocked,
        )

    resolved_target_layer_id = (
        reference.target_layer_id if reference is not None else None
    )
    reference_context = (
        format_reference_context(document, reference) if document is not None else None
    )

    if decision.resolved_mode == "react":
        return await _run_react_turn(
            db,
            session_id=session_id,
            base_revision_id=base_revision_id,
            prompt=prompt,
            include_selection=include_selection,
            requested_mode=mode,
            history=history,
            active_mask_id=active_mask_id,
            observation=observation,
            resolved_target_layer_id=resolved_target_layer_id,
            reference_context=reference_context,
            reference_layer_ids=reference_layer_ids,
        )

    plan_id = uuid.uuid4()
    plan_canvas_context = (
        f"{canvas_context}; {reference_context}"
        if reference_context
        else canvas_context
    )
    init_state: PlanGraphState = {
        "session_id": str(session_id),
        "user_prompt": prompt,
        "base_revision_id": str(base_revision_id) if base_revision_id else None,
        "plan_id": str(plan_id),
        "steps": [],
        "status": "initial",
        "error": None,
        "use_llm": True,
        "canvas_context": plan_canvas_context,
        "history": history,
        "active_mask_id": str(active_mask_id) if active_mask_id else None,
        "include_selection": include_selection,
        "resolved_target_layer_id": resolved_target_layer_id,
        "reference_layer_ids": reference_layer_ids,
        "layer_ids": (
            [layer.id for layer in document.layers] if document is not None else []
        ),
    }
    if observation is not None:
        init_state["observation"] = observation
    if preset_turn is not None and preset_turn.step is not None:
        init_state["steps"] = [preset_turn.step.model_dump(mode="json")]
        init_state["use_llm"] = False

    # Release the database connection before invoking the planning model.
    await db.commit()
    final_state: dict[str, Any] = await plan_graph.ainvoke(init_state)

    status_val = str(final_state.get("status") or "")
    outcome_mode = str(final_state.get("outcome_mode") or "")
    if not outcome_mode:
        outcome_mode = status_val if status_val in {"reply", "unsupported"} else "plan"
    raw_steps = final_state.get("steps") or []
    reply_text = final_state.get("reply_text")

    if outcome_mode not in {"reply", "unsupported"} and status_val == "failed":
        raise PlanInstructionUnrecognizedError(prompt)

    user_created_at, assistant_created_at = await _next_turn_timestamps(db, session_id)

    user_msg = AgentMessage(
        id=uuid.uuid4(),
        session_id=session_id,
        role="user",
        content=prompt,
        meta={
            "include_selection": include_selection,
            "agent_mode_requested": mode,
        },
        created_at=user_created_at,
    )

    if outcome_mode in {"reply", "unsupported"}:
        is_unsupported = outcome_mode == "unsupported"
        default_text = (
            "I can only help with photo and image editing tasks."
            if is_unsupported
            else "How would you like to edit this image?"
        )
        content = (
            str(reply_text).strip()
            if isinstance(reply_text, str) and reply_text.strip()
            else default_text
        )
        stop_reason: AgentStopReason = "unsupported" if is_unsupported else "completed"
        meta: dict[str, Any] = {
            "mode": outcome_mode,
            "agent_mode": mode,
            "resolved_mode": "plan",
            "iterations": 0,
            "stop_reason": stop_reason,
        }
        if is_unsupported:
            meta["unsupported"] = True
        assistant_msg = AgentMessage(
            id=uuid.uuid4(),
            session_id=session_id,
            role="assistant",
            content=content,
            plan_id=None,
            revision_id=base_revision_id,
            meta=meta,
            created_at=assistant_created_at,
        )
        db.add(user_msg)
        db.add(assistant_msg)
        await db.commit()
        await db.refresh(user_msg)
        await db.refresh(assistant_msg)
        return AgentTurnResponse(
            user_message=_to_message_response(user_msg),
            assistant_message=_to_message_response(assistant_msg),
            plan=None,
            resolved_mode="plan",
            iterations=0,
            stop_reason=stop_reason,
        )

    plan_status = (
        "running" if status_val == "auto_execute" else (status_val or "pending_confirm")
    )
    steps = [DAGStep.model_validate(step) for step in raw_steps]
    if resolved_target_layer_id is not None and reference is not None:
        conflict_step = _apply_plan_reference(steps, resolved_target_layer_id)
        if conflict_step is not None:
            return await _run_reference_reply_turn(
                db,
                session_id=session_id,
                base_revision_id=base_revision_id,
                prompt=prompt,
                include_selection=include_selection,
                requested_mode=mode,
                reply_text=_target_conflict_reply(prompt, reference),
                options=[],
                resolved_mode="plan",
                stop_reason="validation_failed",
                blocked_reason="target_conflict",
            )
    error_message = str(final_state["error"]) if final_state.get("error") else None
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        base_revision_id=base_revision_id,
        started_revision_id=None,
        user_prompt=prompt,
        status=plan_status,
        verify_status="none",
        verify_round=0,
        dag_steps=[step.model_dump(mode="json") for step in steps],
        error_message=error_message,
        created_at=user_created_at,
    )
    assistant_msg = AgentMessage(
        id=uuid.uuid4(),
        session_id=session_id,
        role="assistant",
        content=_summarize_plan_for_user(steps, plan_status),
        plan_id=plan.id,
        revision_id=base_revision_id,
        meta={
            "mode": "plan",
            "agent_mode": mode,
            "resolved_mode": "plan",
            "iterations": 0,
            "include_selection": include_selection,
        },
        created_at=assistant_created_at,
    )
    db.add(user_msg)
    db.add(plan)
    await db.flush()
    db.add(assistant_msg)
    await db.commit()
    await db.refresh(user_msg)
    await db.refresh(plan)
    await db.refresh(assistant_msg)

    await publish_plan_updated(get_redis_client(), plan)

    if plan_status == "running":
        plan = await PlanService.advance_plan(plan, db)
        if plan.status in {"completed", "failed"}:
            updated_steps = [
                DAGStep.model_validate(step) for step in plan.dag_steps or []
            ]
            assistant_msg.meta = {
                **(assistant_msg.meta or {}),
                "plan_status": plan.status,
                "stop_reason": plan.status,
            }
            assistant_msg.content = _summarize_plan_for_user(updated_steps, plan.status)
            if plan.status == "completed":
                updated_session = await db.get(
                    EditSession, session_id, populate_existing=True
                )
                if (
                    isinstance(updated_session, EditSession)
                    and updated_session.current_revision_id is not None
                ):
                    assistant_msg.revision_id = updated_session.current_revision_id
            await db.commit()
            await db.refresh(assistant_msg)

    final_stop_reason = cast(
        "AgentStopReason",
        plan.status
        if plan.status in {"pending_confirm", "running", "completed", "failed"}
        else "running",
    )
    if assistant_msg.meta.get("stop_reason") != final_stop_reason:
        assistant_msg.meta = {
            **(assistant_msg.meta or {}),
            "stop_reason": final_stop_reason,
        }
        await db.commit()
        await db.refresh(assistant_msg)

    return AgentTurnResponse(
        user_message=_to_message_response(user_msg),
        assistant_message=_to_message_response(assistant_msg, plan),
        plan=PlanResponse.model_validate(plan),
        resolved_mode="plan",
        iterations=0,
        stop_reason=final_stop_reason,
    )
