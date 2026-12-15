"""LLM planner bound to every registered ToolSpec signature."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import TYPE_CHECKING, Any, Literal, cast

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_function
from pydantic import BaseModel, ConfigDict, Field

from app.agent.llm_factory import (
    LLMCircuitOpenError,
    LLMClientFactory,
    factory_cached,
    get_circuit_breaker,
)
from app.core.config import settings
from app.services import queue_svc
from app.tools import tool_registry

if TYPE_CHECKING:
    from collections.abc import Awaitable, Sequence
    import uuid

    from langchain_core.language_models import LanguageModelInput
    from langchain_core.runnables import Runnable
    from langchain_openai import ChatOpenAI
    import redis.asyncio as aioredis

    from app.models.revision import Revision
    from app.schemas.layer_doc import LayerDocument
    from app.schemas.vision_observe import CanvasObservation
    from app.tools import ToolSpec

logger = logging.getLogger(__name__)
_VLM_DESC_CACHE_TTL_SECONDS = 600


def _get_cache_redis_client() -> aioredis.Redis:
    """Resolve the Redis client for VLM description caching.

    Returns:
        Async Redis client instance.
    """
    getter = getattr(queue_svc, "get_cache_redis_client", queue_svc.get_redis_client)
    return cast("aioredis.Redis", getter())


PLANNER_SYSTEM_PROMPT = """You are an AI photo editing assistant and planner.
Decide how to handle the user's message based on the current canvas and history.
When a canvas thumbnail and image diagnostics are attached, use them to locate
objects spatially (active selection is highlighted in semi-transparent magenta
with a white outline when present) and ground color, exposure, and text edits
in the observed image:

1. Photo-editing actions (crop, transform, color grading, layers, text,
   segmentation, inpainting, generation, relighting, upscaling, or undo/revert):
   - Emit tool calls only (at most 8 steps). Do not split work that one tool
     can complete.
   - A later step depends on the previous step by default; independent steps
     may omit dependencies.
   - Fill missing parameters from the canvas summary and common sense.
   - When the goal names a layer, use a layer id or name from the canvas
     summary; otherwise the active layer applies.
   - When a multi-step request splits or creates layers before editing the
     resulting subject or new layer, emit all requested steps in order in the
     same plan and pass `layer_id="active_layer"` on the follow-up step(s).
   - Never pass a layer id into an asset UUID parameter (`source_asset_id`,
     `mask_asset_id`); omit optional `*_asset_id` fields unless an explicit
     UUID appears in `Current canvas`.
   - For undo, rollback, or revision-revert requests, always call
     `revert_revision` instead of manually reversing prior edits (omit
     `target_revision_number` to undo the last edit, or pass the requested
     revision number).
   - When the goal names the object to remove, set `erase_selection.prompt` to
     that description (include where it is and what it looks like). Always fill
     `replace_selection.prompt` with the requested replacement content.
   - For incremental color edits (e.g. "warmer", "brighter", "more contrast"),
     always call `adjust_color` with the new cumulative value = the layer's
     current non-zero adjustment value in `Current canvas` + requested delta,
     clamped to [-1.0, 1.0].

2. Photo-editing questions, diagnosis, advice, or clarification (e.g. asking
   what adjustments would improve the photo, asking about layer state, or when
   an instruction has no measurable target and admits multiple plausible edits):
   - Reply directly in natural language matching the user's language, without
     calling any tools.
   - Hard rule: if the user gives a vague aesthetic goal with no measurable
     target (brightness, contrast, color/temperature, crop/composition,
     size/resolution, layer/background, text/font, rotation/flip, or selection),
     do NOT invent multi-parameter edits; ask ONE clarifying question or offer
     up to 3 concrete options instead.
   - Examples that MUST clarify with no tools: "帮我把它弄得好看一点",
     "make it look better", "polish this photo".
   - Examples that DO name a measurable target and SHOULD emit tools:
     "调亮一点", "把标题字号改大一点", "帮我优化一下背景, 换成海边".

3. Out-of-domain requests unrelated to image or photo editing (e.g. writing a
   poem, writing a resume, coding, general trivia):
   - Do not call any tools. Start your reply with `[UNSUPPORTED]` followed by a
     brief, polite refusal in the user's language.

Current canvas: {canvas_context}"""

_MAX_PLAN_STEPS = 8
_MAX_HISTORY_MESSAGES = 10
_MAX_VLM_DESCRIPTION_CHARS = 120
_TEXT_CONTEXT_CHARS = 120
_UNSUPPORTED_PREFIX = "[UNSUPPORTED]"
_DEFAULT_UNSUPPORTED_REPLY = "This request is outside photo editing capabilities."
_FOLLOW_UP = (
    "Continue: emit tool calls only for operations that are not planned yet. "
    "If every requested operation is already planned, call no tools."
)

PlannerMode = Literal["plan", "reply", "unsupported", "unavailable"]


class PlannerOutcome(BaseModel):
    """Structured outcome returned by the LLM planner."""

    model_config = ConfigDict(extra="forbid")

    mode: PlannerMode = Field(description="Planner routing outcome")
    steps: list[dict[str, Any]] = Field(
        default_factory=list, description="Planned tool call steps when mode is plan"
    )
    reply_text: str | None = Field(
        default=None,
        description="Natural language reply when mode is reply or unsupported",
    )


def _fmt_coord(value: float) -> str:
    """Format a coordinate or dimension compactly without trailing .0.

    Args:
        value: Numeric coordinate or dimension.

    Returns:
        Compact string representation.
    """
    return str(int(value)) if value.is_integer() else f"{value:.1f}"


def _extract_text_content(content: object) -> str:
    """Extract plain text from a LangChain message content payload.

    Strips any multimodal image blocks (`image_url`, `image`, `input_image`).

    Args:
        content: Raw message content string, block dict, or list of blocks.

    Returns:
        Trimmed text content, or empty string when absent.
    """
    if isinstance(content, str):
        return content.strip()
    blocks: list[object]
    if isinstance(content, list):
        blocks = cast("list[object]", content)
    elif isinstance(content, dict):
        blocks = [content]
    else:
        return ""

    parts: list[str] = []
    for block in blocks:
        if isinstance(block, str):
            stripped = block.strip()
            if stripped:
                parts.append(stripped)
        elif isinstance(block, dict):
            block_dict = cast("dict[str, Any]", block)
            if block_dict.get("type") in {"image_url", "image", "input_image"}:
                continue
            text = block_dict.get("text")
            if isinstance(text, str) and text.strip():
                parts.append(text.strip())
    return "\n".join(parts).strip()


def build_history_messages(
    history: Sequence[dict[str, Any]] | None,
) -> list[HumanMessage | AIMessage]:
    """Convert up to the last 10 conversation entries into text-only messages.

    Strips any image attachments or multimodal blocks so historical turns
    always carry plain `str` content.

    Args:
        history: Chronological conversation entries with `role`, `content`, and
            optional `plan_summary` or `plan` metadata.

    Returns:
        Ordered LangChain HumanMessage and AIMessage instances with `str` content.
    """
    if not history:
        return []

    messages: list[HumanMessage | AIMessage] = []
    for entry in list(history)[-_MAX_HISTORY_MESSAGES:]:
        role = str(entry.get("role") or "")
        content = _extract_text_content(entry.get("content"))
        plan_summary = entry.get("plan_summary")
        if not isinstance(plan_summary, str) or not plan_summary.strip():
            raw_plan = entry.get("plan")
            if isinstance(raw_plan, dict):
                plan_obj = cast("dict[str, Any]", raw_plan)
                plan_status = str(plan_obj.get("status") or "unknown")
                raw_steps = plan_obj.get("dag_steps")
                if isinstance(raw_steps, list):
                    step_parts: list[str] = []
                    for raw_step in cast("list[Any]", raw_steps):
                        if isinstance(raw_step, dict):
                            step_dict = cast("dict[str, Any]", raw_step)
                            tool_name = step_dict.get("tool_name")
                            if tool_name:
                                step_parts.append(
                                    f"{tool_name}({step_dict.get('status', '')})"
                                )
                    plan_summary = (
                        f"status={plan_status}; steps=[{', '.join(step_parts)}]"
                    )
                else:
                    plan_summary = f"status={plan_status}"
        if isinstance(plan_summary, str) and plan_summary.strip():
            summary_line = f"[Plan execution: {plan_summary.strip()}]"
            text = f"{content}\n{summary_line}" if content else summary_line
        else:
            text = content
        react_summary = entry.get("react_summary")
        if isinstance(react_summary, str) and react_summary.strip():
            react_line = f"[ReAct execution: {react_summary.strip()}]"
            text = f"{text}\n{react_line}" if text else react_line
        if not text:
            continue
        if role == "user":
            messages.append(HumanMessage(content=text))
        else:
            messages.append(AIMessage(content=text))
    return messages


def build_tool_schema(spec: ToolSpec) -> dict[str, Any]:
    """Convert one ToolSpec into an OpenAI function-calling schema.

    Args:
        spec: Registered tool specification.

    Returns:
        OpenAI tool schema with the registry name and description.
    """
    function = convert_to_openai_function(spec.params_schema)
    function["name"] = spec.name
    function["description"] = spec.description
    return {"type": "function", "function": function}


def build_tool_schemas() -> list[dict[str, Any]]:
    """Convert every registered tool into an OpenAI function-calling schema.

    Returns:
        Tool schemas in registry insertion order.
    """
    return [build_tool_schema(spec) for spec in tool_registry.list_all()]


def build_canvas_context(
    document: LayerDocument,
    revision_number: int = 0,
    *,
    active_selection: bool = False,
    active_mask_id: uuid.UUID | None = None,
    recent_revisions: Sequence[Revision] | None = None,
) -> str:
    """Summarize the canvas for the planning model.

    Args:
        document: Active layer document snapshot.
        revision_number: Current revision number.
        active_selection: Whether an active selection mask exists on the revision.
        active_mask_id: Active selection mask asset UUID, if available.
        recent_revisions: Recent revisions ordered newest first (up to 5 used).

    Returns:
        Compact, deterministic canvas description.
    """
    names: list[str] = []
    for layer in document.layers:
        flags = ""
        if not layer.visible:
            flags += " (hidden)"
        if layer.locked:
            flags += " (locked)"

        details: list[str] = []
        transform = layer.transform
        details.append(f"pos=({_fmt_coord(transform.x)},{_fmt_coord(transform.y)})")
        if abs(transform.scale_x - 1.0) > 1e-6 or abs(transform.scale_y - 1.0) > 1e-6:
            details.append(f"scale=({transform.scale_x:.2f},{transform.scale_y:.2f})")
        if abs(transform.rotation) > 1e-6:
            details.append(f"rot={transform.rotation:.1f}")
        if transform.flip_x:
            details.append("flip_x")
        if transform.flip_y:
            details.append("flip_y")
        if transform.crop is not None:
            crop = transform.crop
            details.append(
                f"crop=({_fmt_coord(crop.x)},{_fmt_coord(crop.y)},"
                f"{_fmt_coord(crop.width)},{_fmt_coord(crop.height)})"
            )
        if layer.opacity < 1.0 - 1e-6:
            details.append(f"opacity={layer.opacity:.2f}")

        adj_items = [
            f"{key}:{val:+.2f}"
            for key, val in layer.adjustments.model_dump().items()
            if isinstance(val, int | float) and abs(val) > 1e-6
        ]
        if adj_items:
            details.append(f"adj={{{', '.join(adj_items)}}}")

        if layer.kind == "text":
            snippet = (layer.text_content or "")[:_TEXT_CONTEXT_CHARS]
            if snippet:
                details.append(f'text="{snippet}"')
            details.append(
                f'font="{layer.font_family}" size={layer.font_size} '
                f"color={layer.font_color}"
            )

        detail_str = f" {' '.join(details)}" if details else ""
        names.append(f"{layer.id}={layer.name}({layer.role}){flags}{detail_str}")

    layers = ", ".join(names) if names else "none"
    active_layer = document.active_layer_id or "none"
    if active_mask_id is not None:
        selection_status = f"active (mask_asset_id={active_mask_id})"
    elif active_selection:
        selection_status = "active"
    else:
        selection_status = "none"
    parts = [
        f"canvas {document.canvas_width}x{document.canvas_height}",
        f"{len(document.layers)} layers bottom-to-top ({layers})",
        f"active layer {active_layer}",
        f"selection={selection_status}",
        f"revision {revision_number}",
    ]
    if recent_revisions:
        rev_summaries = [
            f"#{rev.revision_number}: {(rev.action_summary or 'edit')[:80]}"
            for rev in list(recent_revisions)[:5]
        ]
        parts.append(f"recent revisions: {', '.join(rev_summaries)}")
    return "; ".join(parts)


@factory_cached
def get_planner() -> Runnable[LanguageModelInput, AIMessage] | None:
    """Build the cached planning model bound to all tool schemas.

    Returns:
        Bound chat model, or None when planning is disabled or misconfigured.
    """
    if not settings.planner_enabled or not settings.planner_model:
        return None
    try:
        return LLMClientFactory.get_bound_chat_model(
            model_name=settings.planner_model,
            tools=build_tool_schemas(),
            base_url=settings.openai_base_url,
            api_key=settings.openai_api_key or "local",
            temperature=0.0,
        )
    except Exception:
        logger.warning("Planning model could not be constructed", exc_info=True)
        return None


@factory_cached
def get_vlm_model() -> ChatOpenAI | None:
    """Build the cached vision-language model for two-stage canvas summaries.

    Returns:
        ChatOpenAI instance, or None when `vlm_model` is unset or invalid.
    """
    model_name = (settings.vlm_model or "").strip()
    if not model_name:
        return None
    try:
        return LLMClientFactory.get_chat_model(
            model_name=model_name,
            base_url=settings.openai_base_url,
            api_key=settings.openai_api_key or "local",
            temperature=0.0,
        )
    except Exception:
        logger.warning("VLM model could not be constructed", exc_info=True)
        return None


async def describe_canvas_with_vlm(
    thumbnail_b64: str,
    diagnostics_summary: str,
    goal: str,
    *,
    mime_type: str = "image/jpeg",
    mask_asset_id: str | None = None,
) -> str | None:
    """Summarize a canvas thumbnail into <=120 characters using `vlm_model`.

    Caches objective, prompt-independent visual summaries in Redis for 600s.

    Args:
        thumbnail_b64: Base64-encoded canvas thumbnail image.
        diagnostics_summary: Deterministic image diagnostics summary text.
        goal: Current user editing goal or question (not included in cache key).
        mime_type: MIME type of the encoded thumbnail.
        mask_asset_id: Optional selection mask identifier for cache scoping.

    Returns:
        Concise visual description bounded to 120 characters, or None on error.

    Raises:
        asyncio.CancelledError: If the awaited VLM call is cancelled.
    """
    _ = goal
    if not thumbnail_b64:
        return None
    vlm = get_vlm_model()
    if vlm is None:
        return None

    vlm_name = (settings.vlm_model or "").strip() or "vlm"
    thumb_hash = hashlib.sha256(thumbnail_b64.encode("utf-8")).hexdigest()[:24]
    model_hash = hashlib.sha256(
        f"{vlm_name}|{(settings.openai_base_url or '').strip()}".encode()
    ).hexdigest()[:12]
    mask_key = mask_asset_id or "none"
    cache_key = f"obs:vlm_desc:{thumb_hash}:{mask_key}:{model_hash}"

    try:
        redis = _get_cache_redis_client()
        raw_cached = await cast("Awaitable[str | bytes | None]", redis.get(cache_key))
        if isinstance(raw_cached, bytes):
            cached_text = raw_cached.decode("utf-8").strip()
            if cached_text:
                return cached_text[:_MAX_VLM_DESCRIPTION_CHARS].rstrip()
        elif isinstance(raw_cached, str) and raw_cached.strip():
            return raw_cached.strip()[:_MAX_VLM_DESCRIPTION_CHARS].rstrip()
    except Exception:
        logger.debug("VLM description cache read failed", exc_info=True)

    prompt_parts = [
        "Describe this canvas image objectively in <=120 characters: main subject, "
        "lighting/color issues, text layout, and any magenta-highlighted "
        "selection with white outline.",
    ]
    if diagnostics_summary.strip():
        prompt_parts.append(diagnostics_summary.strip())

    message = HumanMessage(
        content=[
            {"type": "text", "text": "\n".join(prompt_parts)},
            {
                "type": "image_url",
                "image_url": {"url": f"data:{mime_type};base64,{thumbnail_b64}"},
            },
        ]
    )
    breaker = get_circuit_breaker(vlm_name, settings.openai_base_url)
    try:
        breaker.before_call()
        response = await vlm.ainvoke([message])
        breaker.record_success()
    except asyncio.CancelledError:
        breaker.release_probe()
        raise
    except LLMCircuitOpenError:
        logger.warning("VLM circuit breaker open; skipping canvas description")
        return None
    except Exception as exc:
        breaker.record_failure(exc)
        logger.warning("VLM canvas description failed", exc_info=True)
        return None

    text = " ".join(_extract_text_content(getattr(response, "content", None)).split())
    if not text:
        return None
    if len(text) > _MAX_VLM_DESCRIPTION_CHARS:
        text = text[:_MAX_VLM_DESCRIPTION_CHARS].rstrip()

    try:
        redis = _get_cache_redis_client()
        await cast(
            "Awaitable[object]",
            redis.set(cache_key, text, ex=_VLM_DESC_CACHE_TTL_SECONDS),
        )
    except Exception:
        logger.debug("VLM description cache write failed", exc_info=True)

    return text


def _format_observation_prompt(
    goal: str,
    diagnostics_text: str,
    vlm_description: str | None = None,
) -> str:
    """Combine user goal with optional VLM description and image diagnostics.

    Args:
        goal: Raw user instruction or question.
        diagnostics_text: Formatted `ImageDiagnostics` summary, if any.
        vlm_description: Optional concise visual summary from `vlm_model`.

    Returns:
        Plain-text prompt string for the current user turn.
    """
    parts = [goal]
    if vlm_description:
        parts.append(f"Visual observation: {vlm_description}")
    if diagnostics_text:
        parts.append(diagnostics_text)
    return "\n\n".join(part for part in parts if part)


async def plan_with_llm(
    goal: str,
    canvas_context: str,
    history: Sequence[dict[str, Any]] | None = None,
    *,
    observation: CanvasObservation | None = None,
    model: Runnable[LanguageModelInput, AIMessage] | None = None,
) -> PlannerOutcome:
    """Ask the planner model for tool calls or a conversational reply.

    Args:
        goal: Raw user instruction or question.
        canvas_context: Canvas summary produced by `build_canvas_context`.
        history: Optional chronological conversation history entries.
        observation: Optional rendered canvas thumbnail and image diagnostics.
        model: Optional pre-built planner to use instead of `get_planner()`.
            Callers must bind it to the production tool schemas.

    Returns:
        Structured `PlannerOutcome` distinguishing `plan`, `reply`,
        `unsupported`, and `unavailable`.

    Raises:
        asyncio.CancelledError: If an awaited planner call is cancelled.
    """
    planner = model if model is not None else get_planner()
    if planner is None:
        return PlannerOutcome(mode="unavailable")

    text_prompt = goal
    multimodal_active = False
    current_message = HumanMessage(content=goal)

    if settings.planner_vision_enabled and observation is not None:
        diagnostics_text = (
            observation.diagnostics.to_summary() if observation.diagnostics else ""
        )
        if observation.thumbnail_b64:
            vlm_model = (settings.vlm_model or "").strip()
            if vlm_model and vlm_model != settings.planner_model:
                vlm_desc = await describe_canvas_with_vlm(
                    observation.thumbnail_b64,
                    diagnostics_text,
                    goal,
                    mime_type=observation.mime_type,
                )
                text_prompt = _format_observation_prompt(
                    goal, diagnostics_text, vlm_desc
                )
                current_message = HumanMessage(content=text_prompt)
            else:
                text_prompt = _format_observation_prompt(goal, diagnostics_text)
                current_message = HumanMessage(
                    content=[
                        {"type": "text", "text": text_prompt},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": (
                                    f"data:{observation.mime_type};base64,"
                                    f"{observation.thumbnail_b64}"
                                )
                            },
                        },
                    ]
                )
                multimodal_active = True
        elif diagnostics_text:
            text_prompt = _format_observation_prompt(goal, diagnostics_text)
            current_message = HumanMessage(content=text_prompt)

    messages: list[Any] = [
        SystemMessage(
            content=PLANNER_SYSTEM_PROMPT.format(canvas_context=canvas_context)
        ),
        *build_history_messages(history),
        current_message,
    ]
    steps: list[dict[str, Any]] = []
    seen: set[str] = set()

    planner_breaker = get_circuit_breaker(
        settings.planner_model or "planner", settings.openai_base_url
    )
    # Some OpenAI-compatible gateways return a single function call per turn.
    # Follow up until the model has nothing new to plan.
    for turn_idx in range(_MAX_PLAN_STEPS):
        try:
            planner_breaker.before_call()
            message = await planner.ainvoke(messages)
            planner_breaker.record_success()
        except asyncio.CancelledError:
            planner_breaker.release_probe()
            raise
        except LLMCircuitOpenError:
            logger.warning("Planner circuit breaker open; returning unavailable")
            return PlannerOutcome(mode="unavailable")
        except Exception as exc:
            planner_breaker.record_failure(exc)
            if multimodal_active and turn_idx == 0:
                logger.warning(
                    "Multimodal planner call failed; retrying with text-only prompt",
                    exc_info=True,
                )
                messages = [*messages[:-1], HumanMessage(content=text_prompt)]
                multimodal_active = False
                try:
                    planner_breaker.before_call()
                    message = await planner.ainvoke(messages)
                    planner_breaker.record_success()
                except asyncio.CancelledError:
                    planner_breaker.release_probe()
                    raise
                except LLMCircuitOpenError:
                    logger.warning(
                        "Planner circuit breaker open; returning unavailable"
                    )
                    return PlannerOutcome(mode="unavailable")
                except Exception as retry_exc:
                    planner_breaker.record_failure(retry_exc)
                    logger.warning(
                        "Planning model call failed; falling back", exc_info=True
                    )
                    return PlannerOutcome(mode="unavailable")
            else:
                logger.warning(
                    "Planning model call failed; falling back", exc_info=True
                )
                return PlannerOutcome(mode="unavailable")

        planned = 0
        for call in message.tool_calls:
            if not isinstance(call, dict):
                continue
            name = call.get("name")
            if not isinstance(name, str) or not name:
                continue
            args = call.get("args")
            params = args if isinstance(args, dict) else {}
            step = {
                "tool": name,
                "params": params,
            }
            normalized_params = {k: v for k, v in params.items() if v is not None}
            signature = json.dumps(
                {"tool": name, "params": normalized_params},
                sort_keys=True,
                ensure_ascii=False,
            )
            if signature in seen:
                continue
            seen.add(signature)
            steps.append(step)
            planned += 1
            if len(steps) >= _MAX_PLAN_STEPS:
                return PlannerOutcome(mode="plan", steps=steps)

        if planned == 0:
            if not steps:
                text = _extract_text_content(getattr(message, "content", None))
                if text:
                    if text.upper().startswith(_UNSUPPORTED_PREFIX):
                        cleaned = text[len(_UNSUPPORTED_PREFIX) :].strip()
                        return PlannerOutcome(
                            mode="unsupported",
                            reply_text=cleaned or _DEFAULT_UNSUPPORTED_REPLY,
                        )
                    return PlannerOutcome(mode="reply", reply_text=text)
            break
        tool_acks = [
            ToolMessage(content="Planned.", tool_call_id=call_id)
            for call in message.tool_calls
            if isinstance(call, dict)
            and isinstance(call_id := call.get("id"), str)
            and call_id
        ]
        messages.extend([message, *tool_acks, HumanMessage(content=_FOLLOW_UP)])

    if steps:
        return PlannerOutcome(mode="plan", steps=steps)
    return PlannerOutcome(mode="unavailable")
