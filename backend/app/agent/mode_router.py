"""Deterministic execution mode router and tool-free clarification helper."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import TYPE_CHECKING, Any, Literal

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, ConfigDict, Field

from app.agent.ambiguity import (
    clarification_reply,
    detect_ambiguous_aesthetic,
    is_chinese_prompt,
)
from app.agent.llm_factory import (
    LLMCircuitOpenError,
    LLMClientFactory,
    factory_cached,
    get_circuit_breaker,
)
from app.agent.planner import _extract_text_content, build_history_messages
from app.core.config import settings
from app.schemas.agent import AgentExecutionMode, ResolvedAgentMode
from app.schemas.plan import DAGStep
from app.schemas.style_preset import STYLE_PRESETS, StylePreset, preset_patch

if TYPE_CHECKING:
    from collections.abc import Sequence

    from langchain_core.language_models import LanguageModelInput
    from langchain_core.runnables import Runnable

    from app.schemas.layer_doc import LayerDocument

logger = logging.getLogger(__name__)

CLARIFY_SYSTEM_PROMPT = """You are an AI photo editing assistant.
The user's request is advisory or lacks a measurable editing target.
Do NOT call any tools and do NOT claim any edit has been applied.
Reply in the same language as the user's message with either:
- ONE concise clarifying question, or
- Up to 3 concrete, actionable photo-editing options the user can pick from.

Current canvas: {canvas_context}"""

_ITERATIVE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"看看效果"),
    re.compile(r"看效果"),
    re.compile(r"再决定"),
    re.compile(r"根据结果"),
    re.compile(r"一步步"),
    re.compile(r"逐步"),
    re.compile(r"边调边看"),
    re.compile(r"先试"),
    re.compile(r"试着"),
    re.compile(r"试试看"),
    re.compile(r"先.{1,16}看看"),
    re.compile(r"step\s+by\s+step", re.IGNORECASE),
    re.compile(r"\biterativ(?:e|ely)\b", re.IGNORECASE),
    re.compile(r"see\s+how\s+it\s+looks", re.IGNORECASE),
    re.compile(r"then\s+decide", re.IGNORECASE),
    re.compile(r"\btry\b.{1,30}\band\s+(?:see|check)\b", re.IGNORECASE),
)

_ASYNC_MARKERS: tuple[str, ...] = (
    "去背景",
    "移除背景",
    "去掉背景",
    "抠图",
    "抠出",
    "拆层",
    "拆分图层",
    "拆出文字",
    "换背景",
    "替换背景",
    "背景换成",
    "背景换掉",
    "背景替换",
    "换个背景",
    "重打光",
    "打光",
    "超分",
    "扩图",
    "文生图",
    "生成图片",
    "生成一张",
    "消除",
    "擦除",
    "局部重绘",
    "替换选区",
    "选中",
    "remove background",
    "remove the background",
    "decompose",
    "split layers",
    "replace background",
    "relight",
    "upscale",
    "outpaint",
    "generate image",
    "erase",
    "inpaint",
    "replace selection",
    "select region",
)

_DESTRUCTIVE_MARKERS: tuple[str, ...] = (
    "删除图层",
    "删掉图层",
    "删除",
    "裁剪",
    "裁切",
    "撤销",
    "恢复版本",
    "重置颜色",
    "重置调色",
    "delete layer",
    "crop",
    "revert",
    "undo",
    "reset color",
)

_CONCRETE_ACTION_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("flip_h", ("水平翻转", "左右翻转", "flip horizontal", "flip horizontally")),
    ("flip_v", ("垂直翻转", "上下翻转", "flip vertical", "flip vertically")),
    ("rotate", ("旋转", "rotate")),
    ("scale", ("缩放", "放大两倍", "放大2倍", "缩小", "scale", "resize")),
    ("move", ("移动", "平移", "move layer", "move it")),
    (
        "brightness",
        (
            "调亮",
            "提亮",
            "变亮",
            "再亮",
            "曝光",
            "调暗",
            "压暗",
            "brighten",
            "brightness",
            "exposure",
            "darken",
        ),
    ),
    (
        "warmth",
        (
            "调暖",
            "暖色",
            "色温",
            "变暖",
            "再暖",
            "调冷",
            "冷色",
            "warm",
            "temperature",
            "cool",
        ),
    ),
    ("contrast", ("对比度", "contrast")),
    ("saturation", ("饱和度", "鲜艳", "saturation", "vibrance")),
    ("opacity", ("透明度", "不透明度", "opacity")),
    ("visibility", ("隐藏图层", "显示图层", "hide layer", "show layer")),
    ("reorder", ("置顶", "置底", "上移", "下移", "reorder")),
    (
        "text",
        ("加文字", "添加文字", "字号", "字体", "add text", "update text", "font size"),
    ),
)

_OPTION_LINE_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)、])\s*(.+?)\s*$")


class RouteDecision(BaseModel):
    """Deterministic routing decision for an agent turn."""

    model_config = ConfigDict(extra="forbid")

    resolved_mode: ResolvedAgentMode = Field(description="Selected execution strategy")
    reason: Literal[
        "explicit_react",
        "explicit_plan",
        "iterative_marker",
        "multi_action_or_async",
        "ambiguous_or_advisory",
        "default_plan",
    ] = Field(description="Rule that produced the routing decision")


class ClarificationResult(BaseModel):
    """Conversational clarification reply and bounded option chips."""

    model_config = ConfigDict(extra="forbid")

    reply_text: str = Field(
        min_length=1, description="Clarification question or advice"
    )
    suggestions: list[str] = Field(
        default_factory=list,
        max_length=3,
        description="Up to three concrete follow-up options",
    )
    used_fallback: bool = Field(
        default=False,
        description="Whether the deterministic template fallback was used",
    )


class StylePresetTurn(BaseModel):
    """Deterministic single-step outcome for a standalone preset instruction."""

    model_config = ConfigDict(extra="forbid")

    preset: StylePreset = Field(description="Matched built-in preset")
    step: DAGStep | None = Field(
        default=None, description="Prebuilt adjust_color step when a target is valid"
    )
    blocked_reason: (
        Literal["missing_active_layer", "locked_layer", "non_raster_layer"] | None
    ) = Field(
        default=None, description="Why the active layer cannot receive the preset"
    )


_PRESET_TRAILING_PUNCTUATION = "。.!！;； "  # ruff: ignore[ambiguous-unicode-character-string]
_PRESET_NEGATION_MARKERS_ZH: tuple[str, ...] = (
    "不要",
    "不用",
    "别",
    "取消",
    "撤销",
    "不想",
    "禁止",
)
_PRESET_NEGATION_RE = re.compile(r"\b(?:not|never|no)\b|n't\b", re.IGNORECASE)
_PRESET_APPLY_PREFIXES_ZH: tuple[str, ...] = (
    "调成",
    "调为",
    "应用",
    "套用",
    "换成",
    "用",
)
_PRESET_APPLY_PREFIXES_EN: tuple[str, ...] = ("apply", "use")


def _preset_match_forms(preset: StylePreset) -> tuple[set[str], set[str]]:
    """Build the accepted Chinese and lowercase English standalone forms.

    Args:
        preset: Built-in preset to derive phrase forms for.

    Returns:
        Tuple of Chinese forms and lowercase English forms.
    """
    name_zh = preset.name_zh
    name_en = preset.name_en.lower()
    zh_forms = {name_zh}
    zh_forms.update(f"{prefix}{name_zh}" for prefix in _PRESET_APPLY_PREFIXES_ZH)
    en_forms = {
        name_en,
        *(f"{prefix} {name_en}" for prefix in _PRESET_APPLY_PREFIXES_EN),
        *(f"{prefix} the {name_en} preset" for prefix in _PRESET_APPLY_PREFIXES_EN),
    }
    return zh_forms, en_forms


def match_style_preset(prompt: str) -> StylePreset | None:
    """Match a standalone preset name or application phrase.

    The whole normalized instruction must equal one accepted form. Questions,
    negations, and compound requests keep their original text for normal
    routing instead of being reduced to a preset edit.

    Args:
        prompt: Raw user instruction.

    Returns:
        The matched preset, or None when the instruction is not a standalone
        preset request.
    """
    normalized = " ".join(prompt.strip().split()).rstrip(_PRESET_TRAILING_PUNCTUATION)
    if not normalized or "?" in normalized or "？" in normalized:  # ruff: ignore[ambiguous-unicode-character-string]
        return None
    if any(marker in normalized for marker in _PRESET_NEGATION_MARKERS_ZH):
        return None
    lower = normalized.lower()
    if _PRESET_NEGATION_RE.search(lower):
        return None

    matches = [
        preset
        for preset in STYLE_PRESETS
        if normalized in _preset_match_forms(preset)[0]
        or lower in _preset_match_forms(preset)[1]
    ]
    return matches[0] if len(matches) == 1 else None


def build_style_preset_turn(
    preset: StylePreset, document: LayerDocument
) -> StylePresetTurn:
    """Build the deterministic adjust_color step or report an ineligible target.

    Args:
        preset: Matched built-in preset.
        document: Current layer document whose active layer receives the patch.

    Returns:
        A turn carrying either one `adjust_color` step or a blocked reason.
    """
    active_layer = next(
        (
            layer
            for layer in document.layers
            if document.active_layer_id is not None
            and layer.id == document.active_layer_id
        ),
        None,
    )
    if active_layer is None:
        return StylePresetTurn(preset=preset, blocked_reason="missing_active_layer")
    if active_layer.locked:
        return StylePresetTurn(preset=preset, blocked_reason="locked_layer")
    if active_layer.kind != "raster":
        return StylePresetTurn(preset=preset, blocked_reason="non_raster_layer")

    step = DAGStep(
        step_id="step_1",
        tool_name="adjust_color",
        input_params={"layer_id": "active_layer", **preset_patch(preset)},
        description=f"Apply {preset.name_en} style preset",
    )
    return StylePresetTurn(preset=preset, step=step)


def style_preset_blocked_reply(
    preset: StylePreset, reason: str, prompt: str
) -> ClarificationResult:
    """Build a localized reply asking for an editable raster target.

    Args:
        preset: Matched preset that cannot be applied.
        reason: Blocked reason key from `StylePresetTurn`.
        prompt: Original user instruction used to select the reply language.

    Returns:
        Deterministic clarification result with no plan.
    """
    if is_chinese_prompt(prompt):
        detail = {
            "missing_active_layer": "当前没有活动图层。",
            "locked_layer": "当前图层已锁定。",
            "non_raster_layer": "当前图层不是可编辑的栅格图层。",
        }[reason]
        return ClarificationResult(
            reply_text=(
                f"「{preset.name_zh}」只能应用到可编辑的栅格图层。"
                f"{detail}请先选择一个可编辑的栅格图层，再应用预设。"  # ruff: ignore[ambiguous-unicode-character-string]
            ),
            used_fallback=True,
        )

    detail = {
        "missing_active_layer": "There is no active layer.",
        "locked_layer": "The active layer is locked.",
        "non_raster_layer": "The active layer is not a raster layer.",
    }[reason]
    return ClarificationResult(
        reply_text=(
            f'"{preset.name_en}" can only be applied to an editable raster layer. '
            f"{detail} Select an editable raster layer and apply the preset again."
        ),
        used_fallback=True,
    )


def _count_concrete_actions(lower_prompt: str) -> int:
    """Count distinct concrete editing action groups mentioned in a prompt.

    Args:
        lower_prompt: Lowercased user prompt.

    Returns:
        Number of distinct concrete action groups matched.
    """
    matched = 0
    for _, keywords in _CONCRETE_ACTION_GROUPS:
        if any(keyword in lower_prompt for keyword in keywords):
            matched += 1
    return matched


def route_turn_mode(
    prompt: str,
    *,
    requested_mode: AgentExecutionMode = "auto",
) -> RouteDecision:
    """Route a turn to `react`, `plan`, or `clarify` deterministically.

    Explicit `react` and `plan` selections always bypass automatic markers.
    Under `auto`, async/destructive/multi-action instructions route to `plan`,
    explicitly iterative instructions route to `react`, advisory or ambiguous
    instructions without a measurable target route to `clarify`, and all other
    instructions default to `plan` to preserve backward compatibility.

    Args:
        prompt: Raw user instruction or question.
        requested_mode: Requested mode (`auto`, `react`, or `plan`).

    Returns:
        Deterministic `RouteDecision` with resolved mode and rule reason.
    """
    if requested_mode == "react":
        return RouteDecision(resolved_mode="react", reason="explicit_react")
    if requested_mode == "plan":
        return RouteDecision(resolved_mode="plan", reason="explicit_plan")

    normalized = " ".join(prompt.strip().split())
    lower = normalized.lower()

    has_async = any(marker in lower for marker in _ASYNC_MARKERS)
    has_destructive = any(marker in lower for marker in _DESTRUCTIVE_MARKERS)
    action_count = _count_concrete_actions(lower)
    has_iterative = any(pattern.search(normalized) for pattern in _ITERATIVE_PATTERNS)

    if has_async or has_destructive:
        return RouteDecision(resolved_mode="plan", reason="multi_action_or_async")

    if action_count >= 2 and not has_iterative:
        return RouteDecision(resolved_mode="plan", reason="multi_action_or_async")

    if has_iterative:
        return RouteDecision(resolved_mode="react", reason="iterative_marker")

    if action_count >= 2:
        return RouteDecision(resolved_mode="plan", reason="multi_action_or_async")

    if action_count == 0 and detect_ambiguous_aesthetic(normalized):
        return RouteDecision(resolved_mode="clarify", reason="ambiguous_or_advisory")

    return RouteDecision(resolved_mode="plan", reason="default_plan")


@factory_cached
def get_clarification_model() -> Runnable[LanguageModelInput, AIMessage] | None:
    """Build the cached chat model without tool bindings for clarification.

    Returns:
        Unbound ChatOpenAI runnable, or None when planner is disabled.
    """
    if not settings.planner_enabled or not settings.planner_model:
        return None
    try:
        return LLMClientFactory.get_chat_model(
            model_name=settings.planner_model,
            base_url=settings.openai_base_url,
            api_key=settings.openai_api_key or "local",
            temperature=0.0,
        )
    except Exception:
        logger.warning("Clarification model could not be constructed", exc_info=True)
        return None


def _deterministic_clarification(prompt: str) -> ClarificationResult:
    """Build a deterministic clarification reply with up to three options.

    Args:
        prompt: User prompt text used to select Chinese or English copy.

    Returns:
        Deterministic `ClarificationResult` fallback.
    """
    reply = clarification_reply(prompt)
    return ClarificationResult(
        reply_text=reply.reply_text,
        suggestions=reply.options,
        used_fallback=True,
    )


def _extract_options(text: str) -> list[str]:
    """Extract up to three concise option lines from a clarification reply.

    Args:
        text: Model-generated clarification text.

    Returns:
        Up to three extracted option strings.
    """
    options: list[str] = []
    for line in text.splitlines():
        match = _OPTION_LINE_RE.match(line)
        if not match:
            continue
        candidate = (
            match.group(1)
            .strip()
            .rstrip("。.;")
            .replace("**", "")
            .replace("__", "")
            .replace("`", "")
        )
        if candidate and len(candidate) <= 80:
            options.append(candidate)
        if len(options) >= 3:
            break
    return options


async def clarify_instruction(
    prompt: str,
    canvas_context: str,
    history: Sequence[dict[str, Any]] | None = None,
    *,
    model: Runnable[LanguageModelInput, AIMessage] | None = None,
) -> ClarificationResult:
    """Generate a tool-free clarification reply with deterministic fallback.

    Args:
        prompt: Ambiguous or advisory user prompt.
        canvas_context: Current canvas summary string.
        history: Optional chronological conversation history entries.
        model: Optional injected runnable without tool bindings for testing.

    Returns:
        `ClarificationResult` containing reply text and up to three options.

    Raises:
        asyncio.CancelledError: If the awaited clarification call is cancelled.
    """
    active_model = model if model is not None else get_clarification_model()
    if active_model is None:
        return _deterministic_clarification(prompt)

    messages: list[Any] = [
        SystemMessage(
            content=CLARIFY_SYSTEM_PROMPT.format(canvas_context=canvas_context)
        ),
        *build_history_messages(history),
        HumanMessage(content=prompt),
    ]
    breaker = get_circuit_breaker(
        settings.planner_model or "clarify", settings.openai_base_url
    )
    try:
        breaker.before_call()
        response = await active_model.ainvoke(messages)
        breaker.record_success()
    except asyncio.CancelledError:
        breaker.release_probe()
        raise
    except LLMCircuitOpenError:
        logger.warning(
            "Clarification circuit breaker open; using deterministic fallback"
        )
        return _deterministic_clarification(prompt)
    except Exception as exc:
        breaker.record_failure(exc)
        logger.warning(
            "Clarification model call failed; using deterministic fallback",
            exc_info=True,
        )
        return _deterministic_clarification(prompt)

    text = _extract_text_content(getattr(response, "content", None))
    if not text:
        return _deterministic_clarification(prompt)

    return ClarificationResult(
        reply_text=text,
        suggestions=_extract_options(text),
        used_fallback=False,
    )
