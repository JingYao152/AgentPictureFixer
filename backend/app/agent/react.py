"""LangGraph ReAct (Reason -> Act -> Observe) state machine for iterative editing."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import inspect
import json
import logging
from typing import TYPE_CHECKING, Any, NotRequired, Protocol, TypedDict, cast
import uuid

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, StateGraph

from app.agent.context_window import apply_reference_layers, apply_reference_target
from app.agent.llm_factory import (
    LLMCircuitOpenError,
    get_circuit_breaker,
    get_turn_timeout_seconds,
)
from app.agent.planner import (
    _extract_text_content,
    _format_observation_prompt,
    build_canvas_context,
    build_history_messages,
    describe_canvas_with_vlm,
    get_planner,
)
from app.core.config import settings
from app.schemas.agent import (
    MAX_REACT_ITERATIONS,
    AgentStopReason,
    ReactTraceEntry,
    bound_observation,
    summarize_params,
)
from app.schemas.layer_doc import LayerDocument
from app.schemas.vision_observe import CanvasObservation
from app.services.layer_guard import LayerLockedError, ensure_layer_unlocked
from app.services.plan_svc import apply_sync_tool_to_document
from app.services.revision_svc import RevisionConflictError
from app.services.selection_svc import MASK_TOOLS
from app.tools.registry import tool_registry

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from langchain_core.language_models import LanguageModelInput
    from langchain_core.runnables import Runnable

logger = logging.getLogger(__name__)

REACT_SYSTEM_PROMPT = """You are an iterative AI photo editing agent in ReAct mode.
Work one step at a time using Reason -> Act -> Observe:
- Call AT MOST ONE tool per turn.
- After each synchronous tool executes, you will receive an observation with the
  updated canvas summary, current revision number, and tool result.
- For incremental edits (e.g. brighter, warmer, scale), read the current values
  from the latest observation or `Current canvas` and compute the next value
  within valid bounds.
- When the user's goal is satisfied, or if no edit is needed, reply directly in
  the user's language without calling any tools to summarize what was done.
- If an asynchronous tool (such as remove_background, decompose_layers,
  generate_image, replace_background, relight, upscale, erase_selection,
  replace_selection, select_region_by_prompt, extract_object_to_layer, or
  outpaint_and_upscale) is required, call that single tool once; the system will
  hand it off to an execution plan.

Current canvas: {canvas_context}"""

_SELECTION_REQUIRED_TOOLS = frozenset({"erase_selection", "replace_selection"})
_NON_LAYER_TARGET_TOOLS = frozenset(
    {"crop_canvas", "add_text_layer", "revert_revision"}
)


@dataclass(frozen=True)
class CanvasSnapshot:
    """Current revision and document snapshot loaded before an Act step."""

    revision_id: uuid.UUID | None
    revision_number: int
    document: LayerDocument
    canvas_context: str


@dataclass(frozen=True)
class SyncCommitResult:
    """Result returned after applying and committing a synchronous edit."""

    revision_id: uuid.UUID
    revision_number: int
    document: LayerDocument
    canvas_context: str
    summary: str


class ReactRuntime(Protocol):
    """Dependency-injected runtime hooks for ReAct execution and testing."""

    async def load_snapshot(self) -> CanvasSnapshot:
        """Load the latest session revision and document snapshot."""
        ...

    async def commit_document(
        self,
        *,
        document: LayerDocument,
        base_revision_id: uuid.UUID | None,
        action_summary: str,
    ) -> SyncCommitResult:
        """Persist a mutated document as a new revision."""
        ...

    async def revert_revision(
        self,
        *,
        target_revision_number: int | None,
    ) -> SyncCommitResult:
        """Revert the session to a prior revision."""
        ...

    async def emit_step(self, entry: ReactTraceEntry) -> None:
        """Publish a live `agent_step` event for one completed iteration."""
        ...


class InMemoryReactRuntime:
    """In-memory runtime used by unit tests and offline evaluation."""

    def __init__(
        self,
        document: LayerDocument | None = None,
        *,
        revision_id: uuid.UUID | None = None,
        revision_number: int = 0,
        active_selection: bool = False,
        active_mask_id: uuid.UUID | None = None,
        on_step: Callable[[ReactTraceEntry], Awaitable[None] | None] | None = None,
    ) -> None:
        """Initialize an in-memory canvas revision store.

        Args:
            document: Initial LayerDocument snapshot.
            revision_id: Initial revision UUID.
            revision_number: Initial revision number.
            active_selection: Whether an active selection exists.
            active_mask_id: Active selection mask UUID, if any.
            on_step: Optional callback invoked for each trace entry.
        """
        self.document = document or LayerDocument()
        self.revision_id = revision_id or uuid.uuid4()
        self.revision_number = revision_number
        self.active_selection = active_selection
        self.active_mask_id = active_mask_id
        self.on_step = on_step
        self.revisions: list[tuple[uuid.UUID, int, LayerDocument, str]] = [
            (self.revision_id, self.revision_number, self.document, "Initial")
        ]

    async def load_snapshot(self) -> CanvasSnapshot:
        """Return the current in-memory snapshot.

        Returns:
            Current `CanvasSnapshot`.
        """
        context = build_canvas_context(
            self.document,
            self.revision_number,
            active_selection=self.active_selection,
            active_mask_id=self.active_mask_id,
        )
        return CanvasSnapshot(
            revision_id=self.revision_id,
            revision_number=self.revision_number,
            document=self.document,
            canvas_context=context,
        )

    async def commit_document(
        self,
        *,
        document: LayerDocument,
        base_revision_id: uuid.UUID | None,
        action_summary: str,
    ) -> SyncCommitResult:
        """Commit a new in-memory revision with optimistic concurrency check.

        Args:
            document: Mutated LayerDocument.
            base_revision_id: Expected current revision UUID.
            action_summary: Human-readable edit summary.

        Returns:
            Committed `SyncCommitResult`.

        Raises:
            RevisionConflictError: If `base_revision_id` does not match current.
        """
        if base_revision_id != self.revision_id:
            raise RevisionConflictError(base_revision_id, self.revision_id)
        self.revision_number += 1
        self.revision_id = uuid.uuid4()
        self.document = document
        self.revisions.append(
            (self.revision_id, self.revision_number, document, action_summary)
        )
        context = build_canvas_context(
            document,
            self.revision_number,
            active_selection=self.active_selection,
            active_mask_id=self.active_mask_id,
        )
        return SyncCommitResult(
            revision_id=self.revision_id,
            revision_number=self.revision_number,
            document=document,
            canvas_context=context,
            summary=action_summary,
        )

    async def revert_revision(
        self,
        *,
        target_revision_number: int | None,
    ) -> SyncCommitResult:
        """Revert to an earlier in-memory revision.

        Args:
            target_revision_number: Explicit revision number, or None for previous.

        Returns:
            Committed `SyncCommitResult`.

        Raises:
            ValueError: If no prior or matching revision exists.
        """
        if len(self.revisions) <= 1 and target_revision_number is None:
            raise ValueError("Already at initial revision; nothing to revert")
        if target_revision_number is None:
            target = self.revisions[-2]
        else:
            target_match = next(
                (rev for rev in self.revisions if rev[1] == target_revision_number),
                None,
            )
            if target_match is None:
                raise ValueError(f"Revision #{target_revision_number} not found")
            target = target_match
        return await self.commit_document(
            document=target[2],
            base_revision_id=self.revision_id,
            action_summary=f"Reverted to revision #{target[1]}",
        )

    async def emit_step(self, entry: ReactTraceEntry) -> None:
        """Invoke the optional step callback.

        Args:
            entry: Trace entry for the completed iteration.
        """
        if self.on_step is None:
            return
        maybe_coro = self.on_step(entry)
        if maybe_coro is not None:
            await maybe_coro


class ReactGraphState(TypedDict):
    """State tracked across the ReAct LangGraph workflow."""

    session_id: str
    message_id: str
    user_prompt: str
    canvas_context: str
    history: list[dict[str, Any]]
    active_mask_id: str | None
    include_selection: bool
    observation: NotRequired[dict[str, Any] | None]
    vlm_description: NotRequired[str | None]
    vlm_description_resolved: NotRequired[bool]
    resolved_target_layer_id: NotRequired[str | None]
    reference_context: NotRequired[str | None]
    reference_layer_ids: NotRequired[list[str]]
    current_revision_id: str | None
    current_revision_number: int
    iteration: int
    max_iterations: int
    trace: list[dict[str, Any]]
    scratchpad: list[dict[str, Any]]
    pending_tool: dict[str, Any] | None
    last_tool_signature: str | None
    consecutive_repeat_count: int
    last_observation: str
    stop_reason: AgentStopReason | None
    reply_text: str | None
    error: str | None
    handoff_plan: dict[str, Any] | None


@dataclass(frozen=True)
class ReactLoopResult:
    """Final outcome returned by `run_react_loop`."""

    reply_text: str
    iterations: int
    stop_reason: AgentStopReason
    trace: list[ReactTraceEntry]
    latest_revision_id: uuid.UUID | None
    latest_revision_number: int
    handoff_plan: dict[str, Any] | None = None
    error: str | None = None


def _is_chinese(text: str) -> bool:
    """Return True when text contains CJK characters.

    Args:
        text: Input string.

    Returns:
        True if Chinese characters are present.
    """
    return any("一" <= ch <= "鿿" for ch in text)


def _build_summary_reply(
    prompt: str,
    trace: list[dict[str, Any]],
    stop_reason: AgentStopReason,
    error: str | None = None,
) -> str:
    """Build a concise user-facing summary when ReAct stops without model text.

    Args:
        prompt: Original user prompt.
        trace: Recorded trace entry dictionaries.
        stop_reason: Terminal stop reason.
        error: Optional error detail.

    Returns:
        Human-readable summary string matching the prompt language.
    """
    zh = _is_chinese(prompt)
    succeeded = [entry for entry in trace if entry.get("status") == "succeeded"]
    rev_nums = [
        f"#{entry['revision_number']}"
        for entry in succeeded
        if entry.get("revision_number") is not None
    ]
    latest_rev = rev_nums[-1] if rev_nums else None

    if stop_reason == "async_handoff":
        if zh:
            prefix = (
                f"已完成 {len(succeeded)} 步同步调整 (最新修订 {latest_rev}), "
                if succeeded and latest_rev
                else ""
            )
            return f"{prefix}已将异步操作转为计划执行。"
        prefix = (
            f"Applied {len(succeeded)} synchronous edit(s) (latest {latest_rev}); "
            if succeeded and latest_rev
            else ""
        )
        return f"{prefix}Handed off the asynchronous step to an execution plan."

    if stop_reason == "max_iterations":
        if zh:
            return (
                f"已达到单轮最多 {MAX_REACT_ITERATIONS} 次迭代上限, "
                f"共完成 {len(succeeded)} 步调整"
                + (f" (最新修订 {latest_rev})。" if latest_rev else "。")
            )
        return (
            f"Reached the {MAX_REACT_ITERATIONS}-iteration limit after "
            f"{len(succeeded)} completed edit(s)"
            + (f" (latest revision {latest_rev})." if latest_rev else ".")
        )

    if stop_reason == "repeated_action":
        if zh:
            return "检测到连续重复调用相同工具与参数, 已停止继续执行" + (
                f" (保留至修订 {latest_rev})。" if latest_rev else "。"
            )
        return "Stopped after detecting repeated identical tool calls" + (
            f" (preserved through revision {latest_rev})." if latest_rev else "."
        )

    detail = error or stop_reason
    if zh:
        if succeeded and latest_rev:
            return (
                f"已完成 {len(succeeded)} 步调整 (保留至修订 {latest_rev}), "
                f"后续步骤未执行: {detail}"
            )
        return f"未能完成编辑: {detail}"
    if succeeded and latest_rev:
        return (
            f"Completed {len(succeeded)} edit(s) (preserved through revision "
            f"{latest_rev}), then stopped: {detail}"
        )
    return f"Could not complete the edit: {detail}"


async def _build_initial_user_message(
    prompt: str,
    raw_observation: object,
    *,
    include_image: bool = True,
    cached_vlm_desc: str | None = None,
    vlm_desc_resolved: bool = False,
) -> tuple[HumanMessage, str, bool, str | None, bool]:
    """Build the initial HumanMessage with optional visual observation.

    Args:
        prompt: Raw user prompt.
        raw_observation: Optional serialized `CanvasObservation`.
        include_image: Whether to attach the base64 thumbnail payload (True on
            iteration 0 only so later iterations do not re-upload base64).
        cached_vlm_desc: Cached VLM description computed on iteration 0.
        vlm_desc_resolved: Whether `cached_vlm_desc` has already been computed.

    Returns:
        Tuple of `(message, text_fallback, multimodal_active, vlm_desc,
        vlm_desc_resolved)`.
    """
    text_prompt = prompt
    if not settings.planner_vision_enabled or raw_observation is None:
        return (
            HumanMessage(content=prompt),
            text_prompt,
            False,
            cached_vlm_desc,
            vlm_desc_resolved,
        )

    obs: CanvasObservation | None = None
    if isinstance(raw_observation, CanvasObservation):
        obs = raw_observation
    elif isinstance(raw_observation, dict):
        try:
            obs = CanvasObservation.model_validate(raw_observation)
        except Exception:
            obs = None

    if obs is None:
        return (
            HumanMessage(content=prompt),
            text_prompt,
            False,
            cached_vlm_desc,
            vlm_desc_resolved,
        )

    diagnostics_text = obs.diagnostics.to_summary() if obs.diagnostics else ""
    if obs.thumbnail_b64:
        vlm_model = (settings.vlm_model or "").strip()
        if vlm_model and vlm_model != settings.planner_model:
            if vlm_desc_resolved:
                vlm_desc = cached_vlm_desc
            else:
                raw_vlm_desc: object = describe_canvas_with_vlm(
                    obs.thumbnail_b64,
                    diagnostics_text,
                    prompt,
                    mime_type=obs.mime_type,
                )
                vlm_desc = (
                    await raw_vlm_desc
                    if inspect.isawaitable(raw_vlm_desc)
                    else cast("str | None", raw_vlm_desc)
                )
            text_prompt = _format_observation_prompt(prompt, diagnostics_text, vlm_desc)
            return HumanMessage(content=text_prompt), text_prompt, False, vlm_desc, True

        text_prompt = _format_observation_prompt(prompt, diagnostics_text)
        if not include_image:
            return (
                HumanMessage(content=text_prompt),
                text_prompt,
                False,
                cached_vlm_desc,
                vlm_desc_resolved,
            )
        return (
            HumanMessage(
                content=[
                    {"type": "text", "text": text_prompt},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{obs.mime_type};base64,{obs.thumbnail_b64}"
                        },
                    },
                ]
            ),
            text_prompt,
            True,
            cached_vlm_desc,
            vlm_desc_resolved,
        )

    if diagnostics_text:
        text_prompt = _format_observation_prompt(prompt, diagnostics_text)
    return (
        HumanMessage(content=text_prompt),
        text_prompt,
        False,
        cached_vlm_desc,
        vlm_desc_resolved,
    )


async def _build_reason_messages(
    state: ReactGraphState,
) -> tuple[list[Any], str, bool, str | None, bool]:
    """Assemble system, history, user, and scratchpad messages for Reason.

    Args:
        state: Current ReAct graph state.

    Returns:
        Tuple of `(messages, text_fallback_prompt, multimodal_active, vlm_desc,
        vlm_desc_resolved)`.
    """
    (
        initial_msg,
        text_prompt,
        multimodal_active,
        vlm_desc,
        vlm_desc_resolved,
    ) = await _build_initial_user_message(
        state["user_prompt"],
        state.get("observation"),
        include_image=state["iteration"] == 0,
        cached_vlm_desc=state.get("vlm_description"),
        vlm_desc_resolved=bool(state.get("vlm_description_resolved", False)),
    )
    system_content = REACT_SYSTEM_PROMPT.format(canvas_context=state["canvas_context"])
    reference_text = state.get("reference_context")
    if isinstance(reference_text, str) and reference_text:
        system_content += (
            f"\n\nFollow-up reference: {reference_text}"
            "\nApply this turn's edit only to this layer."
        )
    messages: list[Any] = [
        SystemMessage(content=system_content),
        *build_history_messages(state.get("history")),
        initial_msg,
    ]
    for step in state.get("scratchpad", []):
        call_id = str(step["call_id"])
        messages.append(
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": call_id,
                        "name": str(step["tool"]),
                        "args": dict(cast("dict[str, Any]", step.get("params") or {})),
                    }
                ],
            )
        )
        messages.append(
            ToolMessage(
                content=str(step["model_observation"]),
                tool_call_id=call_id,
            )
        )
    return messages, text_prompt, multimodal_active, vlm_desc, vlm_desc_resolved


def _resolve_target_layer_id(
    doc: LayerDocument,
    tool_name: str,
    params: dict[str, Any],
) -> str | None:
    """Resolve the target layer identifier for locked-layer checks.

    Args:
        doc: Current LayerDocument snapshot.
        tool_name: Registered tool name.
        params: Validated tool parameters.

    Returns:
        Target layer ID string, or None when the tool does not target a layer.
    """
    if tool_name in _NON_LAYER_TARGET_TOOLS:
        return None
    raw_target = params.get("layer_id")
    if raw_target == "active_layer" or (
        raw_target is None and tool_name in {"flip_horizontal", "flip_vertical"}
    ):
        return doc.active_layer_id
    if isinstance(raw_target, str) and raw_target:
        return raw_target
    return None


def _format_compact_step_observation(
    tool_name: str,
    params: dict[str, Any],
    result: SyncCommitResult,
) -> str:
    """Format a bounded <=300 char observation summary for trace and SSE.

    Args:
        tool_name: Executed tool name.
        params: Validated tool parameters.
        result: Committed revision result.

    Returns:
        Bounded observation summary string.
    """
    layer = next(
        (
            item
            for item in result.document.layers
            if item.id == _resolve_target_layer_id(result.document, tool_name, params)
        ),
        None,
    )
    details: list[str] = [f"rev #{result.revision_number}"]
    if tool_name == "adjust_color" and layer is not None:
        adj_parts = [
            f"{k}={v:+.2f}"
            for k, v in layer.adjustments.model_dump().items()
            if isinstance(v, int | float) and abs(v) > 1e-6
        ]
        if adj_parts:
            details.append(", ".join(adj_parts[:4]))
    elif tool_name == "scale_layer" and layer is not None:
        details.append(
            f"scale=({layer.transform.scale_x:.2f},{layer.transform.scale_y:.2f})"
        )
    elif tool_name == "rotate_layer" and layer is not None:
        details.append(f"rot={layer.transform.rotation:.1f}")
    elif tool_name == "move_layer" and layer is not None:
        details.append(f"pos=({layer.transform.x:.0f},{layer.transform.y:.0f})")
    elif tool_name == "crop_canvas":
        details.append(
            f"canvas={result.document.canvas_width}x{result.document.canvas_height}"
        )
    elif result.summary:
        details.append(result.summary)
    return bound_observation(f"{tool_name}: {'; '.join(details)}")


def build_react_graph(
    runtime: ReactRuntime,
    *,
    model: Runnable[LanguageModelInput, AIMessage] | None = None,
) -> Runnable[ReactGraphState, dict[str, Any]]:
    """Compile the LangGraph `Reason -> Act -> Observe -> End` state machine.

    Args:
        runtime: Runtime hooks for loading snapshots, committing revisions, and
            emitting `agent_step` events.
        model: Optional injected chat model runnable for testing.

    Returns:
        Compiled LangGraph runnable.
    """

    async def reason_node(state: ReactGraphState) -> dict[str, Any]:
        active_model = model if model is not None else get_planner()
        if active_model is None:
            stop_reason: AgentStopReason = "model_unavailable"
            error = "Planning model is unavailable"
            return {
                "pending_tool": None,
                "stop_reason": stop_reason,
                "error": error,
                "reply_text": _build_summary_reply(
                    state["user_prompt"], state["trace"], stop_reason, error
                ),
            }

        (
            messages,
            text_prompt,
            multimodal_active,
            vlm_desc,
            vlm_desc_resolved,
        ) = await _build_reason_messages(state)
        breaker = get_circuit_breaker(
            settings.planner_model or "planner", settings.openai_base_url
        )
        try:
            breaker.before_call()
            response = await active_model.ainvoke(messages)
            breaker.record_success()
        except asyncio.CancelledError:
            breaker.release_probe()
            raise
        except LLMCircuitOpenError as exc:
            logger.warning("ReAct circuit breaker open; stopping loop cleanly")
            stop_reason = "model_unavailable"
            error = str(exc) or "Planning model circuit breaker is open"
            return {
                "pending_tool": None,
                "stop_reason": stop_reason,
                "error": error,
                "reply_text": _build_summary_reply(
                    state["user_prompt"], state["trace"], stop_reason, error
                ),
            }
        except Exception as exc:
            breaker.record_failure(exc)
            if multimodal_active and state["iteration"] == 0:
                logger.warning(
                    "Multimodal ReAct call failed; retrying text-only",
                    exc_info=True,
                )
                fallback_messages = [
                    messages[0],
                    *messages[1:-1],
                    HumanMessage(content=text_prompt),
                ]
                try:
                    breaker.before_call()
                    response = await active_model.ainvoke(fallback_messages)
                    breaker.record_success()
                except asyncio.CancelledError:
                    breaker.release_probe()
                    raise
                except Exception as retry_exc:
                    breaker.record_failure(retry_exc)
                    stop_reason = "model_unavailable"
                    error = str(retry_exc) or "Planning model call failed"
                    return {
                        "pending_tool": None,
                        "stop_reason": stop_reason,
                        "error": error,
                        "reply_text": _build_summary_reply(
                            state["user_prompt"], state["trace"], stop_reason, error
                        ),
                    }
            else:
                stop_reason = "model_unavailable"
                error = str(exc) or "Planning model call failed"
                return {
                    "pending_tool": None,
                    "stop_reason": stop_reason,
                    "error": error,
                    "reply_text": _build_summary_reply(
                        state["user_prompt"], state["trace"], stop_reason, error
                    ),
                }

        raw_calls = getattr(response, "tool_calls", None)
        if isinstance(raw_calls, list) and len(raw_calls) > 0:
            first_call = cast("object", raw_calls[0])
            if not isinstance(first_call, dict):
                stop_reason = "invalid_model_output"
                error = "Model returned a malformed tool call"
                return {
                    "pending_tool": None,
                    "stop_reason": stop_reason,
                    "error": error,
                    "reply_text": _build_summary_reply(
                        state["user_prompt"], state["trace"], stop_reason, error
                    ),
                }
            call_dict = cast("dict[str, Any]", first_call)
            tool_name = call_dict.get("name")
            raw_args = call_dict.get("args", {})
            if (
                not isinstance(tool_name, str)
                or not tool_name.strip()
                or not isinstance(raw_args, dict)
            ):
                stop_reason = "invalid_model_output"
                error = "Model returned an invalid tool call payload"
                return {
                    "pending_tool": None,
                    "stop_reason": stop_reason,
                    "error": error,
                    "reply_text": _build_summary_reply(
                        state["user_prompt"], state["trace"], stop_reason, error
                    ),
                }

            args = dict(cast("dict[str, Any]", raw_args))
            if state["iteration"] >= state["max_iterations"]:
                stop_reason = "max_iterations"
                return {
                    "pending_tool": None,
                    "stop_reason": stop_reason,
                    "error": None,
                    "reply_text": _build_summary_reply(
                        state["user_prompt"], state["trace"], stop_reason
                    ),
                }

            signature = json.dumps(
                {"tool": tool_name, "params": args},
                sort_keys=True,
                ensure_ascii=False,
            )
            if (
                signature == state.get("last_tool_signature")
                and state.get("consecutive_repeat_count", 0) >= 2
            ):
                stop_reason = "repeated_action"
                return {
                    "pending_tool": None,
                    "stop_reason": stop_reason,
                    "error": None,
                    "reply_text": _build_summary_reply(
                        state["user_prompt"], state["trace"], stop_reason
                    ),
                }

            repeat_count = (
                state.get("consecutive_repeat_count", 0) + 1
                if signature == state.get("last_tool_signature")
                else 1
            )
            call_id = str(call_dict.get("id") or f"call_{state['iteration'] + 1}")
            return {
                "pending_tool": {
                    "name": tool_name,
                    "args": args,
                    "call_id": call_id,
                },
                "vlm_description": vlm_desc,
                "vlm_description_resolved": vlm_desc_resolved,
                "last_tool_signature": signature,
                "consecutive_repeat_count": repeat_count,
                "stop_reason": None,
                "error": None,
            }

        text = _extract_text_content(getattr(response, "content", None))
        if not text:
            stop_reason = "invalid_model_output"
            error = "Model returned an empty response"
            return {
                "pending_tool": None,
                "stop_reason": stop_reason,
                "error": error,
                "reply_text": _build_summary_reply(
                    state["user_prompt"], state["trace"], stop_reason, error
                ),
            }

        return {
            "pending_tool": None,
            "stop_reason": "completed",
            "error": None,
            "reply_text": text,
        }

    async def act_node(state: ReactGraphState) -> dict[str, Any]:
        pending = state.get("pending_tool")
        if not pending:
            return {"stop_reason": state.get("stop_reason") or "completed"}

        tool_name = str(pending["name"])
        raw_args = dict(cast("dict[str, Any]", pending.get("args") or {}))
        call_id = str(pending.get("call_id") or f"call_{state['iteration'] + 1}")
        next_iteration = state["iteration"] + 1
        trace = list(state["trace"])

        async def _record_and_stop(
            *,
            status: str,
            stop_reason: AgentStopReason,
            observation_text: str,
            error_text: str | None = None,
            revision_id: uuid.UUID | None = None,
            revision_number: int | None = None,
            handoff_plan: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            entry = ReactTraceEntry(
                iteration=next_iteration,
                tool=tool_name[:64] or "unknown",
                params_summary=summarize_params(raw_args),
                status=cast("Any", status),
                revision_id=revision_id,
                revision_number=revision_number,
                observation=observation_text,
            )
            await runtime.emit_step(entry)
            trace.append(entry.model_dump(mode="json"))
            return {
                "iteration": next_iteration,
                "trace": trace,
                "pending_tool": None,
                "last_observation": entry.observation,
                "stop_reason": stop_reason,
                "error": error_text,
                "handoff_plan": handoff_plan,
                "reply_text": _build_summary_reply(
                    state["user_prompt"], trace, stop_reason, error_text
                ),
            }

        spec = tool_registry.get(tool_name)
        if spec is None:
            err = f"Unknown tool '{tool_name}'"
            return await _record_and_stop(
                status="blocked",
                stop_reason="validation_failed",
                observation_text=err,
                error_text=err,
            )

        if (
            tool_name in MASK_TOOLS
            and not raw_args.get("mask_asset_id")
            and state.get("include_selection", True)
            and state.get("active_mask_id")
        ):
            raw_args["mask_asset_id"] = state["active_mask_id"]

        resolved_target = state.get("resolved_target_layer_id")
        if isinstance(resolved_target, str) and resolved_target:
            target_action = apply_reference_target(tool_name, raw_args, resolved_target)
            if target_action == "conflict":
                err = (
                    f"Resolved reference targets layer '{resolved_target}', but the "
                    f"proposed edit targets '{raw_args.get('layer_id')}'"
                )
                return await _record_and_stop(
                    status="blocked",
                    stop_reason="validation_failed",
                    observation_text=err,
                    error_text=err,
                )

        raw_reference_layers = state.get("reference_layer_ids")
        if isinstance(raw_reference_layers, list):
            apply_reference_layers(
                tool_name,
                raw_args,
                [str(item) for item in raw_reference_layers],
            )

        try:
            validated = spec.validate_params(raw_args)
        except Exception as exc:
            err = f"Parameter validation failed for '{tool_name}': {exc}"
            return await _record_and_stop(
                status="blocked",
                stop_reason="validation_failed",
                observation_text=err,
                error_text=err,
            )

        validated_params = validated.model_dump(exclude_unset=True)
        has_active_selection = bool(
            state.get("include_selection", True) and state.get("active_mask_id")
        )
        if (
            tool_name in _SELECTION_REQUIRED_TOOLS
            and not validated_params.get("mask_asset_id")
            and not has_active_selection
        ):
            err = f"Tool '{tool_name}' requires an active selection or mask_asset_id"
            return await _record_and_stop(
                status="blocked",
                stop_reason="validation_failed",
                observation_text=err,
                error_text=err,
            )

        if spec.execution_mode == "ASYNC_WORKER":
            handoff_params = validated.model_dump(mode="json", exclude_unset=True)
            if (
                tool_name in MASK_TOOLS
                and "mask_asset_id" in raw_args
                and "mask_asset_id" not in handoff_params
            ):
                handoff_params["mask_asset_id"] = raw_args["mask_asset_id"]
            return await _record_and_stop(
                status="handoff",
                stop_reason="async_handoff",
                observation_text=f"Handed off {tool_name} to execution plan",
                handoff_plan={"tool": tool_name, "params": handoff_params},
            )

        expected_rev_str = state.get("current_revision_id")
        expected_rev_id = uuid.UUID(expected_rev_str) if expected_rev_str else None

        snapshot = await runtime.load_snapshot()
        if snapshot.revision_id != expected_rev_id:
            err = "Session revision changed before the write was applied"
            return await _record_and_stop(
                status="blocked",
                stop_reason="revision_conflict",
                observation_text=f"Revision conflict: {err}",
                error_text=err,
            )

        if (
            isinstance(resolved_target, str)
            and resolved_target
            and not any(
                layer.id == resolved_target for layer in snapshot.document.layers
            )
        ):
            err = f"Referenced layer '{resolved_target}' no longer exists"
            return await _record_and_stop(
                status="blocked",
                stop_reason="validation_failed",
                observation_text=err,
                error_text=err,
            )

        target_layer_id = _resolve_target_layer_id(
            snapshot.document, tool_name, validated_params
        )
        if target_layer_id is not None:
            try:
                ensure_layer_unlocked(snapshot.document, target_layer_id)
            except LayerLockedError as exc:
                err = str(exc)
                return await _record_and_stop(
                    status="blocked",
                    stop_reason="locked_layer",
                    observation_text=f"Locked-layer guard: {err}",
                    error_text=err,
                )
            if validated_params.get("layer_id") in {None, "active_layer"}:
                validated_params["layer_id"] = target_layer_id

        try:
            if tool_name == "revert_revision":
                raw_target_num = validated_params.get("target_revision_number")
                target_num = (
                    int(raw_target_num) if isinstance(raw_target_num, int) else None
                )
                commit_result = await runtime.revert_revision(
                    target_revision_number=target_num
                )
            else:
                mutated_doc = apply_sync_tool_to_document(
                    snapshot.document, tool_name, validated_params
                )
                commit_result = await runtime.commit_document(
                    document=mutated_doc,
                    base_revision_id=expected_rev_id,
                    action_summary=spec.description or tool_name,
                )
        except RevisionConflictError as exc:
            err = str(exc)
            return await _record_and_stop(
                status="blocked",
                stop_reason="revision_conflict",
                observation_text=f"Revision conflict: {err}",
                error_text=err,
            )
        except Exception as exc:
            err = str(exc) or f"Tool '{tool_name}' failed"
            return await _record_and_stop(
                status="failed",
                stop_reason="tool_failed",
                observation_text=f"Tool failed: {err}",
                error_text=err,
            )

        compact_obs = _format_compact_step_observation(
            tool_name, validated_params, commit_result
        )
        entry = ReactTraceEntry(
            iteration=next_iteration,
            tool=tool_name,
            params_summary=summarize_params(validated_params),
            status="succeeded",
            revision_id=commit_result.revision_id,
            revision_number=commit_result.revision_number,
            observation=compact_obs,
        )
        await runtime.emit_step(entry)
        trace.append(entry.model_dump(mode="json"))

        scratchpad = list(state.get("scratchpad", []))
        scratchpad.append(
            {
                "call_id": call_id,
                "tool": tool_name,
                "params": validated_params,
                "revision_id": str(commit_result.revision_id),
                "revision_number": commit_result.revision_number,
                "compact_observation": compact_obs,
                "canvas_context": commit_result.canvas_context,
                "model_observation": (
                    f"Tool {tool_name} succeeded "
                    f"(revision_id={commit_result.revision_id}, "
                    f"revision=#{commit_result.revision_number}). "
                    f"Result: {compact_obs}. "
                    f"Updated canvas: {commit_result.canvas_context}"
                ),
            }
        )

        return {
            "iteration": next_iteration,
            "trace": trace,
            "scratchpad": scratchpad,
            "pending_tool": None,
            "current_revision_id": str(commit_result.revision_id),
            "current_revision_number": commit_result.revision_number,
            "canvas_context": commit_result.canvas_context,
            "last_observation": compact_obs,
            "stop_reason": None,
            "error": None,
        }

    def observe_node(state: ReactGraphState) -> dict[str, Any]:
        _ = state
        return {}

    def route_after_reason(state: ReactGraphState) -> str:
        if state.get("pending_tool") is not None and state.get("stop_reason") is None:
            return "act"
        return END

    def route_after_act(state: ReactGraphState) -> str:
        if state.get("stop_reason") is not None:
            return END
        return "observe"

    workflow = StateGraph(ReactGraphState)
    workflow.add_node("reason", reason_node)
    workflow.add_node("act", act_node)
    workflow.add_node("observe", observe_node)

    workflow.set_entry_point("reason")
    workflow.add_conditional_edges(
        "reason",
        route_after_reason,
        {"act": "act", END: END},
    )
    workflow.add_conditional_edges(
        "act",
        route_after_act,
        {"observe": "observe", END: END},
    )
    workflow.add_edge("observe", "reason")
    return workflow.compile()


async def run_react_loop(
    *,
    session_id: uuid.UUID,
    message_id: uuid.UUID,
    prompt: str,
    runtime: ReactRuntime,
    history: list[dict[str, Any]] | None = None,
    active_mask_id: uuid.UUID | None = None,
    include_selection: bool = True,
    observation: dict[str, Any] | None = None,
    model: Runnable[LanguageModelInput, AIMessage] | None = None,
    max_iterations: int = MAX_REACT_ITERATIONS,
    resolved_target_layer_id: str | None = None,
    reference_context: str | None = None,
    reference_layer_ids: list[str] | None = None,
) -> ReactLoopResult:
    """Execute the ReAct loop and return a typed summary with bounded trace.

    Args:
        session_id: Owning editing session UUID.
        message_id: Assistant message UUID used to correlate `agent_step` events.
        prompt: User editing instruction.
        runtime: Runtime hooks for snapshot loading, commits, and SSE emission.
        history: Optional chronological conversation history entries.
        active_mask_id: Active selection mask UUID, if any.
        include_selection: Whether active selection is attached to this turn.
        observation: Optional initial visual observation payload.
        model: Optional injected chat model runnable for testing.
        max_iterations: Maximum tool iterations allowed (default 6).
        resolved_target_layer_id: Layer id resolved from a follow-up reference.
        reference_context: Model-facing description of the resolved target.
        reference_layer_ids: Layer ids resolved from `@` mentions.

    Returns:
        `ReactLoopResult` containing reply text, trace, stop reason, and revision.
    """
    snapshot = await runtime.load_snapshot()
    init_state: ReactGraphState = {
        "session_id": str(session_id),
        "message_id": str(message_id),
        "user_prompt": prompt,
        "canvas_context": snapshot.canvas_context,
        "history": list(history or []),
        "active_mask_id": str(active_mask_id) if active_mask_id else None,
        "include_selection": include_selection,
        "observation": observation,
        "vlm_description": None,
        "vlm_description_resolved": False,
        "resolved_target_layer_id": resolved_target_layer_id,
        "reference_context": reference_context,
        "reference_layer_ids": list(reference_layer_ids or []),
        "current_revision_id": (
            str(snapshot.revision_id) if snapshot.revision_id else None
        ),
        "current_revision_number": snapshot.revision_number,
        "iteration": 0,
        "max_iterations": max_iterations,
        "trace": [],
        "scratchpad": [],
        "pending_tool": None,
        "last_tool_signature": None,
        "consecutive_repeat_count": 0,
        "last_observation": "",
        "stop_reason": None,
        "reply_text": None,
        "error": None,
        "handoff_plan": None,
    }

    emitted_trace: list[ReactTraceEntry] = []

    class _TrackingRuntime:
        async def load_snapshot(self) -> CanvasSnapshot:
            return await runtime.load_snapshot()

        async def commit_document(
            self,
            *,
            document: LayerDocument,
            base_revision_id: uuid.UUID | None,
            action_summary: str,
        ) -> SyncCommitResult:
            return await runtime.commit_document(
                document=document,
                base_revision_id=base_revision_id,
                action_summary=action_summary,
            )

        async def revert_revision(
            self,
            *,
            target_revision_number: int | None,
        ) -> SyncCommitResult:
            return await runtime.revert_revision(
                target_revision_number=target_revision_number,
            )

        async def emit_step(self, entry: ReactTraceEntry) -> None:
            emitted_trace.append(entry)
            await runtime.emit_step(entry)

    graph = build_react_graph(_TrackingRuntime(), model=model)
    timeout_seconds = get_turn_timeout_seconds()
    try:
        final_state = cast(
            "dict[str, Any]",
            await asyncio.wait_for(
                graph.ainvoke(
                    init_state,
                    config={"recursion_limit": max(25, max_iterations * 4 + 5)},
                ),
                timeout=timeout_seconds,
            ),
        )
    except TimeoutError:
        logger.warning(
            "ReAct loop exceeded %.1fs outer budget; returning partial progress",
            timeout_seconds,
        )
        latest_snapshot = await runtime.load_snapshot()
        raw_partial_trace = [item.model_dump(mode="json") for item in emitted_trace]
        timeout_error = f"ReAct loop timed out after {timeout_seconds:.0f}s budget"
        return ReactLoopResult(
            reply_text=_build_summary_reply(
                prompt, raw_partial_trace, "model_unavailable", timeout_error
            ),
            iterations=len(emitted_trace),
            stop_reason="model_unavailable",
            trace=emitted_trace,
            latest_revision_id=latest_snapshot.revision_id,
            latest_revision_number=latest_snapshot.revision_number,
            handoff_plan=None,
            error=timeout_error,
        )

    raw_trace = cast("list[dict[str, Any]]", final_state.get("trace") or [])
    trace_entries = [ReactTraceEntry.model_validate(item) for item in raw_trace]
    stop_reason = cast("AgentStopReason", final_state.get("stop_reason") or "completed")
    raw_rev_id = final_state.get("current_revision_id")
    latest_rev_id = uuid.UUID(str(raw_rev_id)) if raw_rev_id else None
    latest_rev_num = int(final_state.get("current_revision_number") or 0)
    error = str(final_state["error"]) if final_state.get("error") is not None else None
    reply_text = str(
        final_state.get("reply_text")
        or _build_summary_reply(prompt, raw_trace, stop_reason, error)
    )
    handoff_plan = cast("dict[str, Any] | None", final_state.get("handoff_plan"))

    return ReactLoopResult(
        reply_text=reply_text,
        iterations=int(final_state.get("iteration") or 0),
        stop_reason=stop_reason,
        trace=trace_entries,
        latest_revision_id=latest_rev_id,
        latest_revision_number=latest_rev_num,
        handoff_plan=handoff_plan,
        error=error,
    )
