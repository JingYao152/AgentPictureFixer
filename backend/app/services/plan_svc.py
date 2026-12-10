"""Execution plan orchestration, readiness dispatch, and lifecycle management."""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime
import logging
from typing import TYPE_CHECKING, Any, cast
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.context_window import resolve_layer_mentions
from app.agent.graph import (
    PlanGraphState,
    PlanInstructionUnrecognizedError,
    plan_graph,
)
from app.agent.plan import (
    cancel_remaining,
    ready_steps,
    settle_status,
)
from app.agent.planner import build_canvas_context
from app.core.config import settings
from app.models.agent_message import AgentMessage
from app.models.plan import ExecutionPlan
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.schemas.layer_doc import LayerDocument
from app.schemas.plan import DAGStep
from app.services import queue_svc
from app.services.layer_guard import LOCKED_MUTATION_TOOLS, ensure_layer_unlocked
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
from app.services.revision_svc import (
    commit_revision,
    revert_to_revision,
)
from app.services.selection_svc import (
    MASK_TOOLS,
    SelectionService,
    SelectionState,
    resolve_mask_asset_id,
)
from app.services.tool_run_svc import mark_run_cancelled, publish_run_cancelled
from app.services.vision_observe_svc import observe_canvas
from app.tools.registry import tool_registry
from app.worker.worker import publish_revision_updated, publish_session_event

if TYPE_CHECKING:
    import redis.asyncio as aioredis

    from app.tools.defs import RevertRevisionParams

logger = logging.getLogger(__name__)

_TERMINAL_PLAN_STATUSES = {"completed", "failed", "cancelled"}
_NON_VERIFY_TOOLS = frozenset({"revert_revision"})


def _elapsed_ms(started_at: datetime, finished_at: datetime) -> int:
    """Return a non-negative elapsed duration in milliseconds.

    Args:
        started_at: Step start timestamp.
        finished_at: Step completion timestamp.

    Returns:
        Duration in milliseconds, clamped to zero for clock skew.
    """
    return max(0, int((finished_at - started_at).total_seconds() * 1000))


class PlanNotRetryableError(ValueError):
    """Raised when a plan has no failed step to retry."""


class PlanNotConfirmableError(ValueError):
    """计划状态不允许确认."""


def _steps_of(plan: ExecutionPlan) -> list[DAGStep]:
    """Parse persisted plan steps into typed DAGStep objects.

    Args:
        plan: Execution plan row.

    Returns:
        Parsed DAG steps in stored order.
    """
    return [DAGStep.model_validate(step) for step in plan.dag_steps or []]


def _store_steps(plan: ExecutionPlan, steps: list[DAGStep]) -> None:
    """Write typed steps back to the JSONB column.

    Args:
        plan: Execution plan row to mutate.
        steps: Steps to persist.
    """
    plan.dag_steps = [step.model_dump(mode="json") for step in steps]


async def _lock_plan(db: AsyncSession, plan_id: uuid.UUID) -> ExecutionPlan | None:
    """Lock a plan row before a lifecycle transition.

    Args:
        db: Database session.
        plan_id: Plan UUID to lock.

    Returns:
        The locked plan, or None when it no longer exists.
    """
    result = await db.execute(
        select(ExecutionPlan)
        .where(ExecutionPlan.id == plan_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def _publish_plan_updated(
    redis_client: aioredis.Redis, plan: ExecutionPlan
) -> None:
    """Broadcast the current plan and step statuses on the session channel.

    Args:
        redis_client: Active async Redis client.
        plan: Plan whose state changed.
    """
    try:
        await publish_session_event(
            redis_client,
            str(plan.session_id),
            {
                "event_type": "plan_updated",
                "session_id": str(plan.session_id),
                "plan_id": str(plan.id),
                "status": plan.status,
                "steps": plan.dag_steps,
            },
        )
    except Exception:
        logger.exception("Failed to publish update for plan %s", plan.id)


async def publish_plan_updated(
    redis_client: aioredis.Redis, plan: ExecutionPlan
) -> None:
    """Broadcast the current plan and step statuses on the session channel.

    Args:
        redis_client: Active async Redis client.
        plan: Plan whose state changed.
    """
    await _publish_plan_updated(redis_client, plan)


async def _load_canvas_context_parts(
    db: AsyncSession,
    session: EditSession | None,
    revision_id: uuid.UUID | None,
    *,
    include_selection: bool = True,
) -> tuple[str, uuid.UUID | None, Revision | None, LayerDocument | None]:
    """Load revision, selection, and recent history to build planner context.

    Args:
        db: Active database session.
        session: Owning edit session, if loaded.
        revision_id: Explicit revision UUID, or None to use session current.
        include_selection: Whether to inspect active selection state.

    Returns:
        Tuple of `(context, active_mask_id, revision, document)`.
    """
    target_revision_id = revision_id
    if target_revision_id is None and isinstance(session, EditSession):
        target_revision_id = session.current_revision_id
    if target_revision_id is None:
        return "canvas information unavailable", None, None, None

    revision = await db.get(Revision, target_revision_id)
    if not isinstance(revision, Revision):
        return "canvas information unavailable", None, None, None

    active_mask_id: uuid.UUID | None = None
    if include_selection and isinstance(session, EditSession):
        try:
            selection_redis = (
                get_redis_client()
                if get_redis_client is not queue_svc.get_redis_client
                else get_cache_redis_client()
            )
            state = await SelectionService(selection_redis).get(session.id, revision.id)
            if isinstance(state, SelectionState) and state.mask_asset_id is not None:
                active_mask_id = state.mask_asset_id
        except Exception:
            active_mask_id = None

    recent_revisions: list[Revision] = []
    if isinstance(session, EditSession):
        try:
            rev_stmt = (
                select(
                    Revision.id,
                    Revision.revision_number,
                    Revision.action_summary,
                    Revision.created_at,
                )
                .where(Revision.session_id == session.id)
                .order_by(Revision.revision_number.desc())
                .limit(5)
            )
            rev_result = await db.execute(rev_stmt)
            rows = rev_result.all()
            recent_revisions = [
                Revision(
                    id=row[0],
                    session_id=session.id,
                    revision_number=int(row[1]),
                    action_summary=str(row[2]),
                    created_at=row[3],
                )
                for row in rows
            ]
        except Exception:
            recent_revisions = []

    doc = LayerDocument.model_validate(revision.document)
    context = build_canvas_context(
        doc,
        revision.revision_number,
        active_selection=active_mask_id is not None,
        active_mask_id=active_mask_id,
        recent_revisions=recent_revisions,
    )
    return context, active_mask_id, revision, doc


async def load_canvas_observation_context(
    db: AsyncSession,
    session: EditSession | None,
    revision_id: uuid.UUID | None,
    *,
    include_selection: bool = True,
) -> tuple[str, uuid.UUID | None]:
    """Load revision, selection, and recent history to build planner context.

    Args:
        db: Active database session.
        session: Owning edit session, if loaded.
        revision_id: Explicit revision UUID, or None to use session current.
        include_selection: Whether to inspect active selection state.

    Returns:
        Tuple of formatted canvas context string and active mask UUID if any.
    """
    context, active_mask_id, _, _ = await _load_canvas_context_parts(
        db,
        session,
        revision_id,
        include_selection=include_selection,
    )
    return context, active_mask_id


async def load_planner_canvas_context(
    db: AsyncSession,
    session: EditSession | None,
    revision_id: uuid.UUID | None,
    *,
    include_selection: bool = True,
) -> tuple[str, uuid.UUID | None, dict[str, Any] | None]:
    """Load planner text context, active mask, and optional visual observation.

    Args:
        db: Active database session.
        session: Owning edit session, if loaded.
        revision_id: Explicit revision UUID, or None to use session current.
        include_selection: Whether to inspect and overlay active selection state.

    Returns:
        Tuple of `(canvas_context, active_mask_id, serialized_observation)`.
    """
    context, active_mask_id, revision, doc = await _load_canvas_context_parts(
        db,
        session,
        revision_id,
        include_selection=include_selection,
    )
    observation_payload: dict[str, Any] | None = None
    if settings.planner_vision_enabled and revision is not None and doc is not None:
        try:
            observation = await observe_canvas(
                db,
                session=session,
                revision_id=revision.id,
                document=doc,
                include_selection=include_selection,
                mask_asset_id=active_mask_id,
                redis_client=get_redis_client(),
                commit_before_render=True,
            )
            if (
                observation.thumbnail_b64 is not None
                or observation.diagnostics is not None
            ):
                observation_payload = observation.model_dump(mode="json")
        except Exception:
            logger.warning(
                "Canvas observation failed; continuing without visual context",
                exc_info=True,
            )
    return context, active_mask_id, observation_payload


async def load_canvas_context(
    db: AsyncSession,
    session: EditSession | None,
    revision_id: uuid.UUID | None,
    *,
    include_selection: bool = True,
) -> str:
    """Load revision, selection, and recent history to build planner context.

    Args:
        db: Active database session.
        session: Owning edit session, if loaded.
        revision_id: Explicit revision UUID, or None to use session current.
        include_selection: Whether to inspect active selection state.

    Returns:
        Formatted canvas context string for the planner.
    """
    context, _ = await load_canvas_observation_context(
        db,
        session,
        revision_id,
        include_selection=include_selection,
    )
    return context


async def _plan_includes_selection(db: AsyncSession, plan_id: uuid.UUID) -> bool:
    """Return False only when a linked AgentMessage explicitly disabled selection.

    Args:
        db: Active database session.
        plan_id: Execution plan UUID.

    Returns:
        True unless a linked message explicitly set `include_selection` to False.
    """
    try:
        result = await db.execute(
            select(AgentMessage.meta).where(AgentMessage.plan_id == plan_id)
        )
        metas = result.scalars().all()
        if isinstance(metas, list | tuple):
            for raw_meta in cast("list[object]", list(metas)):
                if isinstance(raw_meta, dict):
                    meta = cast("dict[str, Any]", raw_meta)
                    if meta.get("include_selection") is False:
                        return False
            return True
        raw_single: object = result.scalar_one_or_none()
        if isinstance(raw_single, dict):
            single_meta = cast("dict[str, Any]", raw_single)
            if single_meta.get("include_selection") is False:
                return False
    except Exception:
        return True
    return True


def _has_verifiable_visual_step(steps: list[DAGStep]) -> bool:
    """Return True when the plan contains at least one non-revert visual step.

    Args:
        steps: Plan DAG steps.

    Returns:
        True if any step is not in `_NON_VERIFY_TOOLS`.
    """
    return any(step.tool_name not in _NON_VERIFY_TOOLS for step in steps)


async def _is_conversational_plan(db: AsyncSession, plan_id: uuid.UUID) -> bool:
    """Return True when at least one AgentMessage references this plan.

    Args:
        db: Active database session.
        plan_id: Execution plan UUID.

    Returns:
        True if an AgentMessage row links to `plan_id`.
    """
    try:
        result = await db.execute(
            select(AgentMessage).where(AgentMessage.plan_id == plan_id).limit(1)
        )
        rows = result.scalars().all()
        if isinstance(rows, list | tuple):
            return any(
                isinstance(row, AgentMessage)
                for row in cast("list[object]", list(rows))
            )
        single: object = result.scalar_one_or_none()
        return isinstance(single, AgentMessage)
    except Exception:
        return False


async def _resolve_upstream_selection_mask(
    db: AsyncSession,
    steps: list[DAGStep],
    target_step: DAGStep,
) -> uuid.UUID | None:
    """Resolve a mask UUID produced by an upstream `select_region_by_prompt` step.

    Args:
        db: Active database session.
        steps: All steps in the execution plan.
        target_step: Downstream mask-consuming step about to be dispatched.

    Returns:
        Mask asset UUID from the nearest upstream selection step, or None.
    """
    if not target_step.depends_on:
        return None
    step_map = {step.step_id: step for step in steps}
    queue: list[str] = list(reversed(target_step.depends_on))
    visited: set[str] = set()
    while queue:
        dep_id = queue.pop(0)
        if dep_id in visited:
            continue
        visited.add(dep_id)
        dep = step_map.get(dep_id)
        if dep is None:
            continue
        if dep.tool_name == "select_region_by_prompt" and dep.run_id:
            try:
                run = await db.get(ToolRun, uuid.UUID(dep.run_id))
            except ValueError:
                run = None
            if isinstance(run, ToolRun) and isinstance(run.result_data, dict):
                raw_mask = run.result_data.get("mask_asset_id")
                if raw_mask:
                    try:
                        return uuid.UUID(str(raw_mask))
                    except ValueError:
                        pass
        for parent_id in reversed(dep.depends_on):
            if parent_id not in visited:
                queue.append(parent_id)
    return None


async def _inject_active_selection(
    redis_client: aioredis.Redis,
    session: EditSession,
    step: DAGStep,
) -> None:
    """Attach the active selection to a mask-consuming step without one.

    Args:
        redis_client: Active async Redis client.
        session: Session owning the plan.
        step: Step about to be dispatched.
    """
    if (
        step.tool_name not in MASK_TOOLS
        or step.input_params.get("mask_asset_id")
        or not session.current_revision_id
    ):
        return
    mask_id = await resolve_mask_asset_id(
        redis_client, session.id, session.current_revision_id
    )
    if mask_id:
        step.input_params = {**step.input_params, "mask_asset_id": str(mask_id)}


def apply_sync_tool_to_document(
    doc: LayerDocument,
    tool_name: str,
    params: dict[str, Any],
) -> LayerDocument:
    """Apply an in-memory synchronous tool mutation to a LayerDocument tree.

    Args:
        doc: Source LayerDocument snapshot.
        tool_name: Registered tool name (e.g. 'crop_canvas', 'adjust_color').
        params: Validated parameter dictionary.

    Returns:
        Updated LayerDocument instance.

    Raises:
        ValueError: If the tool, parameters, crop, or target layer is invalid.
    """
    from math import inf, nextafter

    spec = tool_registry.get_required(tool_name)
    if spec.execution_mode != "SYNC_DOCUMENT":
        raise ValueError(f"Tool '{tool_name}' is not a synchronous document tool")
    validated = spec.validate_params(params)
    values = validated.model_dump()
    doc_data = doc.model_dump()
    layers: list[dict[str, Any]] = doc_data["layers"]

    if tool_name == "revert_revision":
        raise ValueError("revert_revision requires session revision history")

    if tool_name == "add_text_layer":
        new_id = f"layer_{uuid.uuid4().hex[:8]}"
        max_z = max((item["z_index"] for item in layers), default=-1)
        layers.append(
            {
                "id": new_id,
                "name": values["name"] or values["text"][:40] or "Text Layer",
                "kind": "text",
                "role": "text",
                "text_content": values["text"],
                "font_family": values["font_family"],
                "font_size": values["font_size"],
                "font_color": values["font_color"],
                "z_index": max_z + 1,
                "transform": {"x": values["x"], "y": values["y"]},
            }
        )
        doc_data["active_layer_id"] = new_id
        return LayerDocument.model_validate(doc_data)

    if tool_name == "update_text_layer":
        target_id = values["layer_id"]
        text_layer = next((item for item in layers if item["id"] == target_id), None)
        if text_layer is None:
            raise ValueError(f"Layer '{target_id}' not found")
        if text_layer.get("kind") != "text":
            raise ValueError(f"Layer '{target_id}' is not a text layer")
        updates = validated.model_dump(
            exclude_unset=True, exclude_none=True, exclude={"layer_id"}
        )
        if "text" in updates:
            text_layer["text_content"] = updates.pop("text")
        text_layer.update(updates)
        return LayerDocument.model_validate(doc_data)

    if tool_name == "crop_canvas":
        x, y = values["x"], values["y"]
        width, height = values["width"], values["height"]
        if (
            x >= doc.canvas_width
            or y >= doc.canvas_height
            or x + width <= 0
            or y + height <= 0
        ):
            raise ValueError("Crop rectangle does not intersect the canvas")
        doc_data["canvas_width"] = width
        doc_data["canvas_height"] = height
        for layer in layers:
            layer["transform"]["x"] -= x
            layer["transform"]["y"] -= y
    else:
        target_id = values.get("layer_id")
        if target_id == "active_layer" or (
            tool_name in ("flip_horizontal", "flip_vertical") and target_id is None
        ):
            target_id = doc.active_layer_id
        layer = next((item for item in layers if item["id"] == target_id), None)
        if layer is None:
            raise ValueError(f"Layer '{target_id}' not found")
        if target_id is not None and tool_name in LOCKED_MUTATION_TOOLS:
            ensure_layer_unlocked(doc, target_id)
        transform = layer["transform"]

        if tool_name in ("flip_horizontal", "flip_vertical"):
            flip_key = "flip_x" if tool_name == "flip_horizontal" else "flip_y"
            transform[flip_key] = not transform[flip_key]
        elif tool_name == "rotate_layer":
            transform["rotation"] = (
                transform["rotation"] + values["angle"] + 180
            ) % 360 - 180
        elif tool_name == "scale_layer":
            for axis in ("scale_x", "scale_y"):
                transform[axis] = min(
                    20.0, max(nextafter(0.01, inf), transform[axis] * values[axis])
                )
        elif tool_name == "move_layer":
            transform["x"] += values["dx"]
            transform["y"] += values["dy"]
        elif tool_name == "adjust_color":
            adjustments = validated.model_dump(
                exclude_unset=True, exclude_none=True, exclude={"layer_id"}
            )
            layer["adjustments"].update(adjustments)
        elif tool_name == "reset_color":
            layer["adjustments"] = {}
        elif tool_name == "set_layer_opacity":
            layer["opacity"] = values["opacity"]
        elif tool_name == "set_blend_mode":
            layer["blend_mode"] = values["blend_mode"]
        elif tool_name == "apply_layer_mask":
            if values["clear"]:
                layer["mask_asset_id"] = None
                layer["mask_inverted"] = False
            else:
                layer["mask_asset_id"] = values["mask_asset_id"]
                layer["mask_inverted"] = values["inverted"]
        elif tool_name == "toggle_layer_visibility":
            visible = values["visible"]
            layer["visible"] = not layer["visible"] if visible is None else visible
        elif tool_name == "reorder_layer":
            layers.sort(key=lambda item: item["z_index"])
            index = layers.index(layer)
            layers.pop(index)
            direction = values["direction"]
            if direction == "up":
                layers.insert(min(len(layers), index + 1), layer)
            elif direction == "down":
                layers.insert(max(0, index - 1), layer)
            elif direction == "top":
                layers.append(layer)
            else:
                layers.insert(0, layer)
            for z_index, item in enumerate(layers):
                item["z_index"] = z_index
        elif tool_name == "delete_layer":
            layers.remove(layer)
            if doc_data["active_layer_id"] == target_id:
                doc_data["active_layer_id"] = (
                    max(layers, key=lambda item: item["z_index"])["id"]
                    if layers
                    else None
                )
        else:
            raise ValueError(f"Unsupported synchronous tool '{tool_name}'")

    return LayerDocument.model_validate(doc_data)


class PlanService:
    """Service handling DAG plan creation, readiness dispatch, and lifecycle."""

    @classmethod
    async def create_plan(
        cls,
        session_id: uuid.UUID,
        user_prompt: str,
        base_revision_id: uuid.UUID | None,
        db: AsyncSession,
    ) -> ExecutionPlan:
        """Create and validate a DAG execution plan from a natural language prompt.

        Args:
            session_id: Target session UUID.
            user_prompt: Natural language instructions.
            base_revision_id: Starting base revision UUID or active revision.
            db: Database session.

        Returns:
            Persisted ExecutionPlan record.

        Raises:
            PlanInstructionUnrecognizedError: When the prompt is conversational,
                out of domain, or matches no tool.
        """
        plan_id = uuid.uuid4()

        session = await db.get(EditSession, session_id)
        canvas_context, active_mask_id, observation = await load_planner_canvas_context(
            db,
            session if isinstance(session, EditSession) else None,
            base_revision_id,
            include_selection=True,
        )
        document = LayerDocument()
        revision_id = base_revision_id or (
            session.current_revision_id if isinstance(session, EditSession) else None
        )
        if revision_id is not None:
            revision = await db.get(Revision, revision_id)
            if isinstance(revision, Revision):
                document = LayerDocument.model_validate(revision.document)
        reference_layer_ids = resolve_layer_mentions(user_prompt, document)

        init_state: PlanGraphState = {
            "session_id": str(session_id),
            "user_prompt": user_prompt,
            "base_revision_id": str(base_revision_id) if base_revision_id else None,
            "plan_id": str(plan_id),
            "steps": [],
            "status": "initial",
            "error": None,
            "use_llm": True,
            "canvas_context": canvas_context,
            "active_mask_id": str(active_mask_id) if active_mask_id else None,
            "include_selection": True,
            "reference_layer_ids": reference_layer_ids,
            "layer_ids": [layer.id for layer in document.layers],
        }
        if observation is not None:
            init_state["observation"] = observation

        # Release the database connection before the planning model call.
        await db.commit()
        final_state: dict[str, Any] = await plan_graph.ainvoke(init_state)

        if final_state.get("status") in {"reply", "unsupported"} or final_state.get(
            "outcome_mode"
        ) in {"reply", "unsupported"}:
            raise PlanInstructionUnrecognizedError(user_prompt)

        plan_status = str(final_state.get("status", "pending_confirm"))
        if plan_status == "auto_execute":
            plan_status = "running"

        steps = [DAGStep.model_validate(step) for step in final_state.get("steps", [])]
        plan = ExecutionPlan(
            id=plan_id,
            session_id=session_id,
            base_revision_id=base_revision_id,
            started_revision_id=None,
            user_prompt=user_prompt,
            status=plan_status,
            verify_status="none",
            verify_round=0,
            dag_steps=[step.model_dump(mode="json") for step in steps],
            error_message=(
                str(final_state["error"]) if final_state.get("error") else None
            ),
            created_at=datetime.now(UTC),
        )
        db.add(plan)
        await db.commit()
        await db.refresh(plan)

        await _publish_plan_updated(get_redis_client(), plan)

        if plan_status == "running":
            await cls.advance_plan(plan, db)

        return plan

    @classmethod
    async def confirm_plan(cls, plan: ExecutionPlan, db: AsyncSession) -> ExecutionPlan:
        """确认等待中的计划并启动执行.

        Returns:
            更新后的计划。

        Raises:
            PlanNotConfirmableError: 计划未等待确认。
        """
        locked = await _lock_plan(db, plan.id)
        if locked is None or locked.status != "pending_confirm":
            raise PlanNotConfirmableError("Plan is not awaiting confirmation")
        locked.started_revision_id = None
        steps = _steps_of(locked)
        for step in steps:
            if step.status == "waiting":
                step.status = "pending"
        _store_steps(locked, steps)
        locked.status = "running"
        await db.commit()
        await _publish_plan_updated(get_redis_client(), locked)
        return await cls.advance_plan(locked, db)

    @classmethod
    async def _prepare_completed_verification(
        cls,
        db: AsyncSession,
        plan: ExecutionPlan,
        steps: list[DAGStep],
        session: EditSession | None,
        *,
        completed_revision_id: uuid.UUID | None = None,
    ) -> bool:
        """Record completion revision and decide whether to enqueue verification.

        Args:
            db: Active database session.
            plan: Plan that just settled to `completed`.
            steps: Finalized DAG steps of the plan.
            session: Owning EditSession if loaded.
            completed_revision_id: Explicit revision produced by the final step.

        Returns:
            True when `verify_plan_job` should be enqueued after commit and broadcast.
        """
        if completed_revision_id is not None:
            plan.completed_revision_id = completed_revision_id
        elif (
            isinstance(session, EditSession) and session.current_revision_id is not None
        ):
            plan.completed_revision_id = session.current_revision_id
        if not await _is_conversational_plan(db, plan.id):
            return False
        if (plan.verify_round or 0) >= 1 or not _has_verifiable_visual_step(steps):
            plan.verify_status = "skipped"
            return False
        plan.verify_status = "pending"
        return True

    @classmethod
    async def _enqueue_verify_safely(cls, plan: ExecutionPlan) -> None:
        """Enqueue post-completion verification without failing plan completion.

        Args:
            plan: Completed ExecutionPlan to verify.
        """
        try:
            await QueueService.enqueue_verify_job(plan.session_id, plan.id)
        except Exception:
            logger.exception("Failed to enqueue verification job for plan %s", plan.id)

    @classmethod
    async def advance_plan(
        cls,
        plan: ExecutionPlan,
        db: AsyncSession,
    ) -> ExecutionPlan:
        """Dispatch every ready step until the plan blocks or settles.

        Args:
            plan: Execution plan to advance.
            db: Database session.

        Returns:
            Updated ExecutionPlan instance.
        """
        redis_client = get_redis_client()
        locked = await _lock_plan(db, plan.id)
        if locked is None:
            return plan
        plan = locked
        if plan.status in _TERMINAL_PLAN_STATUSES or plan.status == "pending_confirm":
            await db.commit()
            return plan

        steps = _steps_of(plan)
        if any(step.status in {"queued", "running"} for step in steps):
            plan.status = "running"
            _store_steps(plan, steps)
            await db.commit()
            await _publish_plan_updated(redis_client, plan)
            return plan

        try:
            await ensure_session_execution_slot(db, plan.session_id)
        except SessionBusyError:
            plan.status = "running"
            _store_steps(plan, steps)
            await db.commit()
            await _publish_plan_updated(redis_client, plan)
            return plan

        session = await db.get(
            EditSession,
            plan.session_id,
            with_for_update=True,
            populate_existing=True,
        )
        if not isinstance(session, EditSession):
            plan.status = "failed"
            await db.commit()
            await _publish_plan_updated(redis_client, plan)
            return plan

        plan.status = "running"
        if plan.started_revision_id is None and session.current_revision_id is not None:
            plan.started_revision_id = session.current_revision_id

        doc = LayerDocument()
        if session.current_revision_id:
            current_rev = await db.get(Revision, session.current_revision_id)
            if isinstance(current_rev, Revision):
                doc = LayerDocument.model_validate(current_rev.document)

        committed_revs: list[Revision] = []

        while True:
            ready = ready_steps(steps)
            if not ready:
                break

            step = ready[0]
            spec = tool_registry.get(step.tool_name)
            if spec is None:
                step.status = "failed"
                step.error_message = f"Unknown tool: {step.tool_name}"
                plan.status = "failed"
                plan.error_message = step.error_message
                _store_steps(plan, steps)
                await db.commit()
                for rev in committed_revs:
                    await publish_revision_updated(redis_client, session.id, rev)
                await _publish_plan_updated(redis_client, plan)
                return plan

            if spec.execution_mode == "SYNC_DOCUMENT":
                step.started_at = datetime.now(UTC)
                savepoint = (
                    db.begin_nested()
                    if isinstance(db, AsyncSession)
                    else contextlib.nullcontext()
                )
                try:
                    async with savepoint:
                        if step.tool_name == "revert_revision":
                            validated = cast(
                                "RevertRevisionParams",
                                spec.validate_params(step.input_params),
                            )
                            committed_rev = await revert_to_revision(
                                db,
                                session_id=session.id,
                                target_revision_number=validated.target_revision_number,
                            )
                            doc = LayerDocument.model_validate(committed_rev.document)
                        else:
                            doc = apply_sync_tool_to_document(
                                doc, step.tool_name, step.input_params
                            )
                            committed_rev = await commit_revision(
                                db,
                                session_id=session.id,
                                base_revision_id=session.current_revision_id,
                                document=doc,
                                action_summary=step.description or step.tool_name,
                            )
                except Exception as exc:
                    logger.exception("Synchronous plan step failed: %s", step.tool_name)
                    step.finished_at = datetime.now(UTC)
                    step.duration_ms = _elapsed_ms(step.started_at, step.finished_at)
                    step.status = "failed"
                    step.error_message = str(exc) or "Step execution failed"
                    plan.status = "failed"
                    plan.error_message = f"{step.tool_name}: {step.error_message}"
                    _store_steps(plan, steps)
                    await db.commit()
                    for rev in committed_revs:
                        await publish_revision_updated(redis_client, session.id, rev)
                    await _publish_plan_updated(redis_client, plan)
                    return plan

                step.finished_at = datetime.now(UTC)
                step.duration_ms = _elapsed_ms(step.started_at, step.finished_at)
                step.status = "succeeded"
                committed_revs.append(committed_rev)
                continue

            # Encountered an ASYNC_WORKER step: flush all batched sync revisions
            # together with this single queued ToolRun, then stop advancing so at
            # most one async step is in flight for the session.
            if step.tool_name in MASK_TOOLS and not step.input_params.get(
                "mask_asset_id"
            ):
                upstream_mask_id = await _resolve_upstream_selection_mask(
                    db, steps, step
                )
                if upstream_mask_id is not None:
                    step.input_params = {
                        **step.input_params,
                        "mask_asset_id": str(upstream_mask_id),
                    }
                elif await _plan_includes_selection(db, plan.id):
                    selection_redis = (
                        get_redis_client()
                        if get_redis_client is not queue_svc.get_redis_client
                        else get_cache_redis_client()
                    )
                    await _inject_active_selection(selection_redis, session, step)

            try:
                await ensure_queue_slot(db, session.user_id)
            except QueueFullError as exc:
                step.status = "failed"
                step.error_message = str(exc)
                plan.status = "failed"
                plan.error_message = f"{step.tool_name}: {step.error_message}"
                _store_steps(plan, steps)
                await db.commit()
                for rev in committed_revs:
                    await publish_revision_updated(redis_client, session.id, rev)
                await _publish_plan_updated(redis_client, plan)
                return plan

            run_id = uuid.uuid4()
            tool_run = ToolRun(
                id=run_id,
                plan_id=plan.id,
                session_id=session.id,
                tool_name=step.tool_name,
                input_params=step.input_params,
                status="queued",
                progress=0,
            )
            db.add(tool_run)
            await db.flush()
            step.run_id = str(run_id)
            step.status = "queued"

            _store_steps(plan, steps)
            await db.commit()
            for rev in committed_revs:
                await publish_revision_updated(redis_client, session.id, rev)

            try:
                await QueueService.enqueue_tool_job(
                    session_id=session.id,
                    tool_run_id=run_id,
                    tool_name=step.tool_name,
                    input_params=step.input_params,
                )
            except Exception:
                logger.exception(
                    "Enqueue uncertain; reconciliation will retry step: %s",
                    step.tool_name,
                )

            await _publish_plan_updated(redis_client, plan)
            return plan

        plan.status = settle_status(steps)
        _store_steps(plan, steps)
        should_enqueue_verify = False
        if plan.status == "completed":
            should_enqueue_verify = await cls._prepare_completed_verification(
                db, plan, steps, session
            )
        await db.commit()
        await db.refresh(plan)
        for rev in committed_revs:
            await publish_revision_updated(redis_client, session.id, rev)
        await _publish_plan_updated(redis_client, plan)
        if should_enqueue_verify:
            await cls._enqueue_verify_safely(plan)
        return plan

    @classmethod
    async def advance_after_tool_run(
        cls,
        db: AsyncSession,
        tool_run: ToolRun,
    ) -> ExecutionPlan | None:
        """Apply a worker's terminal status to its parent plan and advance it.

        Args:
            db: Database session.
            tool_run: Finished tool run carrying an optional plan id.

        Returns:
            Updated plan, or None when the run has no parent plan.
        """
        if tool_run.plan_id is None:
            return None
        plan = await _lock_plan(db, tool_run.plan_id)
        if plan is None:
            return None
        if tool_run.status not in {"succeeded", "failed", "cancelled"}:
            await db.commit()
            return plan
        was_completed = plan.status == "completed"

        steps = _steps_of(plan)
        matched = False
        for step in steps:
            if step.run_id != str(tool_run.id):
                continue
            matched = True
            if step.status in {"queued", "running"}:
                if tool_run.status == "succeeded":
                    step.status = "succeeded"
                    step.simulated = (tool_run.result_data or {}).get(
                        "source"
                    ) == "mock"
                    step.error_message = None
                    step.error_code = None
                    step.error_params = None
                elif tool_run.status == "cancelled":
                    step.status = "cancelled"
                else:
                    step.status = "failed"
                    step.error_message = (
                        tool_run.error_message or "Task execution failed"
                    )
                    step.error_code = (
                        str(tool_run.error_code) if tool_run.error_code else None
                    )
                    step.error_params = tool_run.error_params or None
            break
        if not matched:
            await db.commit()
            return None

        _store_steps(plan, steps)
        plan.status = settle_status(steps)
        if plan.status == "failed":
            failed = next((item for item in steps if item.status == "failed"), None)
            plan.error_message = (
                f"{failed.tool_name}: {failed.error_message or 'Step failed'}"
                if failed is not None
                else "Plan execution failed"
            )
        elif plan.status in {"running", "completed"}:
            plan.error_message = None
        should_enqueue_verify = False
        if plan.status == "completed" and not was_completed:
            explicit_rev_id: uuid.UUID | None = None
            raw_rev_id = (tool_run.result_data or {}).get("new_revision_id")
            if raw_rev_id:
                try:
                    explicit_rev_id = uuid.UUID(str(raw_rev_id))
                except ValueError:
                    explicit_rev_id = None
            session = (
                None
                if explicit_rev_id is not None
                else await db.get(EditSession, plan.session_id, populate_existing=True)
            )
            should_enqueue_verify = await cls._prepare_completed_verification(
                db,
                plan,
                steps,
                session if isinstance(session, EditSession) else None,
                completed_revision_id=explicit_rev_id,
            )
        await db.commit()
        await _publish_plan_updated(get_redis_client(), plan)
        if should_enqueue_verify:
            await cls._enqueue_verify_safely(plan)
        return await cls.advance_plan(plan, db)

    @classmethod
    async def cancel_plan(
        cls,
        plan: ExecutionPlan,
        db: AsyncSession,
    ) -> ExecutionPlan:
        """Cancel undispached steps and still-queued runs, then settle.

        Args:
            plan: Plan to cancel.
            db: Database session.

        Returns:
            Updated plan.
        """
        redis_client = get_redis_client()
        locked = await _lock_plan(db, plan.id)
        if locked is None:
            return plan
        plan = locked
        if plan.status in _TERMINAL_PLAN_STATUSES:
            await db.commit()
            return plan
        steps = cancel_remaining(_steps_of(plan))
        cancelled_runs: list[ToolRun] = []
        target_steps = sorted(
            (
                (uuid.UUID(step.run_id), step)
                for step in steps
                if step.status in {"queued", "running"} and step.run_id
            ),
            key=lambda item: item[0],
        )
        for run_id, step in target_steps:
            run = await db.get(ToolRun, run_id, with_for_update=True)
            if isinstance(run, ToolRun) and mark_run_cancelled(run):
                cancelled_runs.append(run)
            step.status = "cancelled"

        _store_steps(plan, steps)
        plan.status = settle_status(steps) if steps else "cancelled"
        await db.commit()
        for run in cancelled_runs:
            await publish_run_cancelled(redis_client, run)
        await _publish_plan_updated(redis_client, plan)
        try:
            await resume_session_plans(db, plan.session_id)
        except Exception:
            logger.exception("Failed to resume plans after cancelling %s", plan.id)
        return plan

    @classmethod
    async def retry_plan(
        cls,
        plan: ExecutionPlan,
        db: AsyncSession,
    ) -> ExecutionPlan:
        """Reset the last failed step and resume readiness dispatch.

        Args:
            plan: Failed plan to retry.
            db: Database session.

        Returns:
            Updated plan.

        Raises:
            PlanNotRetryableError: If the plan has no failed step.
        """
        locked = await _lock_plan(db, plan.id)
        if locked is None or locked.status != "failed":
            raise PlanNotRetryableError("Plan is not failed")
        plan = locked
        steps = _steps_of(plan)
        failed = next(
            (step for step in reversed(steps) if step.status == "failed"), None
        )
        if failed is None:
            raise PlanNotRetryableError("Plan has no failed step to retry")

        failed.status = "pending"
        failed.run_id = None
        failed.error_message = None
        if not any(step.status == "succeeded" for step in steps):
            plan.started_revision_id = None
        plan.status = "running"
        plan.error_message = None
        _store_steps(plan, steps)
        await db.commit()
        return await cls.advance_plan(plan, db)


async def resume_session_plans(db: AsyncSession, session_id: uuid.UUID) -> None:
    """Advance running plans that were waiting on this session's execution slot.

    Called after a run reaches a terminal state. Idempotent: a plan with an
    in-flight step or a still-busy session simply waits again.

    Args:
        db: Database session.
        session_id: Session whose plans may now be runnable.
    """
    result = await db.execute(
        select(ExecutionPlan.id).where(
            ExecutionPlan.session_id == session_id,
            ExecutionPlan.status == "running",
        )
    )
    for plan_id in list(result.scalars().all()):
        plan = await _lock_plan(db, plan_id)
        if plan is not None and plan.status == "running":
            await PlanService.advance_plan(plan, db)
