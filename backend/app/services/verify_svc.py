"""Post-execution two-level visual verification and bounded synchronous refinement."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import inspect
import json
import logging
import re
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import Mock
import uuid

from langchain_core.messages import HumanMessage, SystemMessage
from openai import APITimeoutError
from pydantic import ValidationError
from sqlalchemy import select

from app.agent.llm_factory import (
    LLMCircuitOpenError,
    LLMClientFactory,
    factory_cached,
    get_circuit_breaker,
    normalize_base_url,
)
from app.core.config import settings
from app.models.agent_message import AgentMessage
from app.models.plan import ExecutionPlan
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.schemas.agent import AgentMessageResponse
from app.schemas.layer_doc import LayerDocument
from app.schemas.plan import DAGStep, PlanResponse
from app.schemas.verify import (
    MAX_AUTO_FIX_STEPS,
    MAX_QA_RETRIES,
    MAX_SUGGESTED_ACTIONS,
    MAX_VERIFY_ROUNDS,
    SYNC_REFINE_WHITELIST,
    QADefect,
    QADefectCategory,
    QAMode,
    QAReport,
    QARetryOutcome,
    QARetryProvenance,
    VerifyAutoFixStep,
    VerifyVerdict,
)
from app.services.plan_svc import apply_sync_tool_to_document
from app.services.revision_svc import RevisionConflictError, commit_revision
from app.services.vision_observe_svc import observe_canvas
from app.tools.registry import tool_registry
from app.worker.worker import publish_revision_updated, publish_session_event

if TYPE_CHECKING:
    from collections.abc import Sequence

    from langchain_openai import ChatOpenAI
    import redis.asyncio as aioredis
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.schemas.vision_observe import CanvasObservation, ImageDiagnostics

logger = logging.getLogger(__name__)

_HIGHLIGHT_CLIP_THRESHOLD_PCT = 15.0
_SHADOW_CLIP_THRESHOLD_PCT = 20.0
_MIN_TEXT_CONTRAST_RATIO = 2.5
_VERIFY_VLM_TIMEOUT_SECONDS = 25.0
_DEFAULT_VERIFY_TOTAL_TIMEOUT_SECONDS = 30.0
_STRUCTURED_OUTPUT_SUPPORT: dict[tuple[str, str], bool] = {}


def get_verify_timeout_seconds() -> float:
    """Return the configured total verification timeout budget in seconds.

    Returns:
        Positive float timeout in seconds (default 30.0s).
    """
    raw = getattr(
        settings, "verify_timeout_seconds", _DEFAULT_VERIFY_TOTAL_TIMEOUT_SECONDS
    )
    try:
        val = float(raw)
        return val if val > 0 else _DEFAULT_VERIFY_TOTAL_TIMEOUT_SECONDS
    except (TypeError, ValueError):
        return _DEFAULT_VERIFY_TOTAL_TIMEOUT_SECONDS


def clear_structured_output_cache() -> None:
    """Clear the cached per-endpoint structured-output capability flags."""
    _STRUCTURED_OUTPUT_SUPPORT.clear()


VERIFY_SYSTEM_PROMPT = """You are a visual quality verifier for an AI photo editor.
Compare the canvas state BEFORE and AFTER the edit plan ran, together with the
deterministic image diagnostics, Level 1 findings, and current layer metadata.

Return ONLY valid JSON matching this exact schema:
{
  "verdict": "pass" | "minor_fix" | "auto_retry" | "needs_user_action",
  "summary": "<concise 1-sentence conclusion in the user's language>",
  "issues": ["<concise issue description>"],
  "defects": [
    {
      "category":
        "subject_distortion" | "cutout_halo" | "text_anomaly" | "crop_out_of_bounds",
      "severity": "low" | "medium" | "high",
      "detail": "<concise defect detail>",
      "layer_id": null,
      "suggested_param_patch": {}
    }
  ],
  "auto_fix_steps": [
    {
      "tool_name": "<whitelisted sync tool name>",
      "input_params": {},
      "description": "<short description>"
    }
  ],
  "suggested_actions": ["<short user-facing follow-up prompt>"]
}

Strict rules:
1. Keep `summary` concise in the same language as the user's prompt. NEVER
   mention internal tool names (such as adjust_color, move_layer, scale_layer,
   update_text_layer, set_layer_opacity, inpaint, decompose_layers, etc.) or
   internal step IDs in `summary` or `suggested_actions`.
2. Cap `suggested_actions` to at most 3 short, actionable user-facing prompts in
   the user's language without internal tool names.
3. Inspect four QA defect categories: `subject_distortion` (warped anatomy or
   deformed subject), `cutout_halo` (fringing or background halo around cutout
   edges), `text_anomaly` (clipped, overlapping, or unreadable text), and
   `crop_out_of_bounds` (subject or crop frame extending outside canvas).
4. Default to `"pass"` when the edit satisfies the user's goal without clear
   defects. Minor subjective aesthetic differences MUST be `"pass"`.
5. Emit `"minor_fix"` ONLY when there is a clear, objective defect (text
   boundary overflow, unreadable text contrast < 2.5, severe highlight/shadow
   clipping, or obvious unintended color cast) that can be fixed cleanly with
   at most 2 steps strictly from: `adjust_color`, `move_layer`, `scale_layer`,
   `update_text_layer`, `set_layer_opacity`. Use exact `layer_id` values from
   the layer metadata.
6. Emit `"auto_retry"` when a clear defect in one of the four QA categories can
   be resolved by re-running the affected step once with adjusted parameters.
7. Emit `"needs_user_action"` when a clear defect requires user judgment,
   persists after retry, or when a step ran in simulated mock mode. NEVER
   put asynchronous or non-whitelisted tools in `auto_fix_steps`."""


def _has_cjk(text: str) -> bool:
    """Return True when text contains CJK Unified Ideographs.

    Args:
        text: Input string to inspect.

    Returns:
        True if any CJK character is present.
    """
    return any("一" <= ch <= "鿿" for ch in text)


def _default_suggestions(user_prompt: str, issues: Sequence[str]) -> list[str]:
    """Build up to 3 user-facing follow-up prompts without internal tool names.

    Args:
        user_prompt: Original user editing prompt for language matching.
        issues: Detected verification issues.

    Returns:
        Up to 3 concise user-facing prompt suggestions.
    """
    joined = " ".join(issues).lower()
    is_zh = _has_cjk(user_prompt)
    suggestions: list[str] = []

    if "out_of_bounds" in joined or "overflow" in joined or "bounds" in joined:
        suggestions.append(
            "把文字往画布内侧移动并缩小字号"
            if is_zh
            else "Move the text inside the canvas and reduce its size"
        )
    if "contrast" in joined:
        suggestions.append(
            "提高文字与背景的对比度"
            if is_zh
            else "Increase text contrast against the background"
        )
    if "highlight" in joined or "shadow" in joined or "clipping" in joined:
        suggestions.append(
            "调整曝光与高光阴影以恢复细节"
            if is_zh
            else "Balance exposure, highlights, and shadows to recover detail"
        )
    if "simulated" in joined or "mock" in joined:
        suggestions.append(
            "配置真实视觉模型后重新执行该编辑"
            if is_zh
            else "Re-run this edit with a live vision provider configured"
        )

    defaults = (
        [
            "微调文字位置与大小",
            "优化画面曝光与色彩平衡",
            "局部重绘或重新生成问题区域",
        ]
        if is_zh
        else [
            "Adjust text position and size",
            "Balance exposure and color tone",
            "Refine or regenerate the affected area",
        ]
    )
    for item in defaults:
        if len(suggestions) >= MAX_SUGGESTED_ACTIONS:
            break
        if item not in suggestions:
            suggestions.append(item)
    return suggestions[:MAX_SUGGESTED_ACTIONS]


def _summarize_issue_for_user(issue: str, *, is_zh: bool) -> str:
    """Map a raw diagnostic string to clean user-facing copy without internal IDs.

    Args:
        issue: Raw Level 1 or VLM issue string.
        is_zh: Whether to emit Chinese copy.

    Returns:
        Sanitized user-facing issue summary.
    """
    lower = issue.lower()
    if "out_of_bounds" in lower or "overflow" in lower or "bounds" in lower:
        return (
            "部分文字超出画布边界"
            if is_zh
            else "Some text extends outside the canvas bounds"
        )
    if "low_contrast" in lower or "contrast" in lower:
        return (
            "文字与背景对比度偏低"
            if is_zh
            else "Text contrast against the background is low"
        )
    if "highlight" in lower:
        return "画面高光区域存在过曝裁切" if is_zh else "Highlights show clipping"
    if "shadow" in lower:
        return "画面暗部区域存在死黑裁切" if is_zh else "Shadows show clipping"
    if "simulated" in lower or "mock" in lower:
        return (
            "当前步骤使用了模拟结果"
            if is_zh
            else "This step used a simulated fallback result"
        )
    return (
        "画面存在可进一步优化的细节"
        if is_zh
        else "Some visual details may need adjustment"
    )


def _default_summary(
    verdict: str,
    user_prompt: str,
    issues: Sequence[str],
    *,
    conflict: bool = False,
) -> str:
    """Build a concise fallback summary in the user's language without tool names.

    Args:
        verdict: Verdict classification (`pass`, `minor_fix`, or `needs_user_action`).
        user_prompt: Original user prompt for language matching.
        issues: Detected issues list.
        conflict: Whether auto-refinement was aborted due to concurrent user edits.

    Returns:
        Concise user-facing summary string.
    """
    is_zh = _has_cjk(user_prompt)
    if conflict:
        if is_zh:
            return "检测到画布已有新编辑, 已跳过自动微调, 请按建议手动调整。"
        return (
            "Canvas changed during verification; skipped auto-refinement. "
            "Please review the suggestions."
        )
    if verdict == "pass":
        return (
            "已完成视觉验收, 当前画面效果符合预期。"
            if is_zh
            else "Visual check passed; the edit looks clean."
        )
    if verdict == "retried_passed":
        return (
            "视觉验收检测到问题后已自动重试并通过。"
            if is_zh
            else "Visual check detected a defect, automatically retried, and passed."
        )
    if verdict == "minor_fix":
        return (
            "检测到轻微排版或曝光问题, 已自动微调。"
            if is_zh
            else "Detected a minor layout or tone issue and refined it automatically."
        )
    if verdict == "auto_retry":
        return (
            "检测到视觉缺陷, 正在调整参数自动重试。"
            if is_zh
            else (
                "Detected a visual defect; retrying automatically with "
                "adjusted parameters."
            )
        )
    if issues:
        safe_issue = _summarize_issue_for_user(issues[0], is_zh=is_zh)
        return (
            f"验收发现需要确认的问题: {safe_issue}。"
            if is_zh
            else f"Verification found an issue to review: {safe_issue}."
        )
    return (
        "验收发现需要进一步调整的地方, 请参考下方建议。"
        if is_zh
        else "Verification found items that need your review."
    )


def evaluate_level1_diagnostics(
    before_diag: ImageDiagnostics | None,
    after_diag: ImageDiagnostics | None,
    dag_steps: Sequence[dict[str, Any] | DAGStep] | None = None,
) -> list[str]:
    """Run deterministic Level 1 checks comparing before/after diagnostics and steps.

    Detects:
    - Newly introduced text `out_of_bounds` issues.
    - Newly introduced or worsened text `low_contrast` (< 2.5) issues.
    - Worsened highlight clipping (> 15%) or shadow clipping (> 20%).
    - Any plan step executed in simulated mock mode (`simulated=True`).

    Args:
        before_diag: Diagnostics from `started_revision_id`, if available.
        after_diag: Diagnostics from `completed_revision_id`, if available.
        dag_steps: Plan DAG steps to inspect for `simulated=True`.

    Returns:
        Ordered list of deterministic Level 1 issue descriptions.
    """
    findings: list[str] = []

    if after_diag is not None:
        before_oob_ids = (
            {
                issue.layer_id
                for issue in before_diag.text_layout_issues
                if issue.issue_type == "out_of_bounds"
            }
            if before_diag is not None
            else set()
        )
        before_low_contrast: dict[str, float | None] = (
            {
                issue.layer_id: issue.contrast_ratio
                for issue in before_diag.text_layout_issues
                if issue.issue_type == "low_contrast"
            }
            if before_diag is not None
            else {}
        )

        for issue in after_diag.text_layout_issues:
            if issue.issue_type == "out_of_bounds":
                if before_diag is None or issue.layer_id not in before_oob_ids:
                    findings.append(
                        f"Text layer '{issue.layer_name}' ({issue.layer_id}) "
                        f"out_of_bounds: {issue.detail}"
                    )
            elif issue.issue_type == "low_contrast" and (
                issue.contrast_ratio is None
                or issue.contrast_ratio < _MIN_TEXT_CONTRAST_RATIO
            ):
                is_new = (
                    before_diag is None or issue.layer_id not in before_low_contrast
                )
                prev_ratio = before_low_contrast.get(issue.layer_id)
                worsened = (
                    not is_new
                    and issue.contrast_ratio is not None
                    and prev_ratio is not None
                    and issue.contrast_ratio < prev_ratio
                )
                if is_new or worsened:
                    ratio_note = (
                        f" ({issue.contrast_ratio:.2f} < "
                        f"{_MIN_TEXT_CONTRAST_RATIO:.1f})"
                        if issue.contrast_ratio is not None
                        else ""
                    )
                    findings.append(
                        f"Text layer '{issue.layer_name}' ({issue.layer_id}) "
                        f"low_contrast{ratio_note}: {issue.detail}"
                    )

        if after_diag.highlight_clip_pct > _HIGHLIGHT_CLIP_THRESHOLD_PCT and (
            before_diag is None
            or after_diag.highlight_clip_pct > before_diag.highlight_clip_pct
        ):
            findings.append(
                f"Highlight clipping worsened to {after_diag.highlight_clip_pct:.1f}% "
                f"(> {_HIGHLIGHT_CLIP_THRESHOLD_PCT:.0f}%)"
            )

        if after_diag.shadow_clip_pct > _SHADOW_CLIP_THRESHOLD_PCT and (
            before_diag is None
            or after_diag.shadow_clip_pct > before_diag.shadow_clip_pct
        ):
            findings.append(
                f"Shadow clipping worsened to {after_diag.shadow_clip_pct:.1f}% "
                f"(> {_SHADOW_CLIP_THRESHOLD_PCT:.0f}%)"
            )

    for raw_step in dag_steps or []:
        if isinstance(raw_step, DAGStep):
            simulated = raw_step.simulated is True
            label = raw_step.step_id or raw_step.tool_name
        elif isinstance(raw_step, dict):
            simulated = raw_step.get("simulated") is True
            label = str(raw_step.get("step_id") or raw_step.get("tool_name") or "step")
        else:
            continue
        if simulated:
            findings.append(
                f"Step '{label}' ran in simulated mock mode (simulated=True)"
            )

    return findings


@factory_cached
def _build_verify_vlm(
    model_name: str,
    base_url: str | None,
    api_key: str,
) -> ChatOpenAI | None:
    """Construct and cache a ChatOpenAI client for verification.

    Args:
        model_name: Configured VLM or planner model identifier.
        base_url: OpenAI-compatible API base URL.
        api_key: API key string.

    Returns:
        Configured ChatOpenAI instance, or None on construction failure.
    """
    try:
        return LLMClientFactory.get_chat_model(
            model_name=model_name,
            base_url=base_url,
            api_key=api_key,
            temperature=0.0,
        )
    except Exception:
        logger.warning("Verify VLM model could not be constructed", exc_info=True)
        return None


def get_verify_vlm() -> ChatOpenAI | None:
    """Return the cached VLM client for post-execution verification.

    Uses `settings.vlm_model or settings.planner_model` when
    `settings.planner_vision_enabled` is True and a model name is configured.

    Returns:
        ChatOpenAI instance, or None when disabled or unconfigured.
    """
    if not settings.planner_vision_enabled:
        return None
    model_name = (settings.vlm_model or settings.planner_model or "").strip()
    if not model_name:
        return None
    return _build_verify_vlm(
        model_name,
        settings.openai_base_url,
        settings.openai_api_key or "local",
    )


def _format_layer_metadata(doc: LayerDocument | None) -> str:
    """Serialize layer metadata needed for verification refinement decisions.

    Args:
        doc: LayerDocument snapshot to summarize.

    Returns:
        Compact JSON string describing canvas dimensions and layer properties.
    """
    if doc is None:
        return "unavailable"
    layers_payload: list[dict[str, Any]] = []
    for layer in doc.layers:
        entry: dict[str, Any] = {
            "id": layer.id,
            "name": layer.name,
            "kind": layer.kind,
            "visible": layer.visible,
            "locked": layer.locked,
            "opacity": layer.opacity,
            "transform": layer.transform.model_dump(mode="json"),
            "adjustments": layer.adjustments.model_dump(mode="json"),
        }
        if layer.kind == "text":
            entry["font_size"] = layer.font_size
            entry["font_color"] = layer.font_color
            entry["text_content"] = (layer.text_content or "")[:120]
        layers_payload.append(entry)
    return json.dumps(
        {
            "canvas_width": doc.canvas_width,
            "canvas_height": doc.canvas_height,
            "active_layer_id": doc.active_layer_id,
            "layers": layers_payload,
        },
        ensure_ascii=False,
    )


def _extract_text_content(content: object) -> str:
    """Extract plain text from a LangChain message content payload.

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


def _parse_verify_verdict(raw: object) -> VerifyVerdict:
    """Parse a structured or plain-JSON VLM response into VerifyVerdict.

    Args:
        raw: Raw response returned by `with_structured_output` or `invoke`.

    Returns:
        Validated VerifyVerdict instance.

    Raises:
        ValueError: If the response cannot be parsed or validated as VerifyVerdict.
    """
    if isinstance(raw, VerifyVerdict):
        return raw
    if isinstance(raw, dict):
        return VerifyVerdict.model_validate(raw)

    text = _extract_text_content(getattr(raw, "content", raw))
    if not text:
        raise ValueError("Empty verification response from VLM")

    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("Verification response did not contain JSON") from None
        try:
            parsed = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ValueError("Invalid JSON in verification response") from exc

    return VerifyVerdict.model_validate(parsed)


async def _invoke_runnable(runnable: object, messages: list[Any]) -> object:
    """Invoke a sync or async LangChain runnable or test stub.

    Args:
        runnable: Model or structured-output runnable.
        messages: Prompt messages to send.

    Returns:
        Raw model response.
    """
    target = cast("Any", runnable)
    if isinstance(runnable, Mock):
        children = getattr(runnable, "_mock_children", {})
        if "ainvoke" in children or (
            type(runnable).__name__ == "AsyncMock" and "invoke" not in children
        ):
            res = target.ainvoke(messages)
            return await res if inspect.isawaitable(res) else res
        res = target.invoke(messages)
        return await res if inspect.isawaitable(res) else res

    ainvoke = getattr(runnable, "ainvoke", None)
    if callable(ainvoke):
        res = ainvoke(messages)
        return await res if inspect.isawaitable(res) else res
    return await asyncio.to_thread(target.invoke, messages)


def _supports_structured_output(vlm: object) -> bool:
    """Return True when `vlm` exposes a usable `with_structured_output` method.

    Args:
        vlm: VLM client or test stub.

    Returns:
        True if `with_structured_output` should be attempted first.
    """
    method = getattr(vlm, "with_structured_output", None)
    if not callable(method):
        return False
    if isinstance(vlm, Mock):
        children = getattr(vlm, "_mock_children", {})
        return "with_structured_output" in children
    return True


async def _call_vlm_once(vlm: object, messages: list[Any]) -> VerifyVerdict:
    """Call the VLM using structured output when available, else plain JSON.

    Caches per-`(model, base_url)` structured-output support so unsupported
    endpoints do not waste an extra failing RTT on every verification.

    Args:
        vlm: VLM client or test stub.
        messages: Prompt messages to send.

    Returns:
        Parsed VerifyVerdict.

    Raises:
        TimeoutError: When the VLM call times out.
        APITimeoutError: When the OpenAI client times out.
    """
    cache_key: tuple[str, str] | None = None
    if not isinstance(vlm, Mock):
        model_name = (
            getattr(vlm, "model_name", None)
            or settings.vlm_model
            or settings.planner_model
            or ""
        )
        if isinstance(model_name, str) and model_name.strip():
            cache_key = (
                model_name.strip(),
                normalize_base_url(settings.openai_base_url),
            )

    cached_support = (
        _STRUCTURED_OUTPUT_SUPPORT.get(cache_key) if cache_key is not None else None
    )
    if cached_support is not False and _supports_structured_output(vlm):
        try:
            structured = cast("Any", vlm).with_structured_output(VerifyVerdict)
            raw_structured = await _invoke_runnable(structured, messages)
            parsed = _parse_verify_verdict(raw_structured)
            if cache_key is not None:
                _STRUCTURED_OUTPUT_SUPPORT[cache_key] = True
            return parsed
        except (TimeoutError, APITimeoutError):
            raise
        except Exception:
            if cache_key is not None:
                _STRUCTURED_OUTPUT_SUPPORT[cache_key] = False
            logger.debug(
                "Structured verify output failed; falling back to plain JSON invoke",
                exc_info=True,
            )

    raw = await _invoke_runnable(vlm, messages)
    return _parse_verify_verdict(raw)


async def evaluate_with_vlm(
    *,
    user_prompt: str,
    before_obs: CanvasObservation | None,
    after_obs: CanvasObservation | None,
    level1_issues: list[str],
    after_doc: LayerDocument | None = None,
    before_doc: LayerDocument | None = None,
) -> VerifyVerdict | None:
    """Run Level 2 VLM comparison over before/after thumbnails and diagnostics.

    Args:
        user_prompt: Original user editing instruction.
        before_obs: Canvas observation before plan execution, if available.
        after_obs: Canvas observation after plan execution, if available.
        level1_issues: Deterministic Level 1 findings.
        after_doc: LayerDocument after plan execution, if available.
        before_doc: LayerDocument before plan execution, if available.

    Returns:
        Parsed VerifyVerdict, or None when VLM verification is disabled/unconfigured.

    Raises:
        TimeoutError: When the VLM call times out.
        APITimeoutError: When the OpenAI client times out.
        LLMCircuitOpenError: When the endpoint circuit breaker is OPEN.
        asyncio.CancelledError: If the awaited VLM call is cancelled.
    """
    vlm = get_verify_vlm()
    if vlm is None:
        return None

    before_diag_text = (
        before_obs.diagnostics.to_summary()
        if before_obs is not None and before_obs.diagnostics is not None
        else "unavailable"
    )
    after_diag_text = (
        after_obs.diagnostics.to_summary()
        if after_obs is not None and after_obs.diagnostics is not None
        else "unavailable"
    )
    level1_text = (
        "\n".join(f"- {item}" for item in level1_issues) if level1_issues else "none"
    )

    image_labels: list[str] = []
    image_blocks: list[dict[str, Any]] = []
    if before_obs is not None and before_obs.thumbnail_b64:
        image_labels.append(f"Image {len(image_blocks) + 1}: BEFORE execution")
        before_url = f"data:{before_obs.mime_type};base64,{before_obs.thumbnail_b64}"
        image_blocks.append(
            {
                "type": "image_url",
                "image_url": {"url": before_url},
            }
        )
    if after_obs is not None and after_obs.thumbnail_b64:
        image_labels.append(f"Image {len(image_blocks) + 1}: AFTER execution")
        after_url = f"data:{after_obs.mime_type};base64,{after_obs.thumbnail_b64}"
        image_blocks.append(
            {
                "type": "image_url",
                "image_url": {"url": after_url},
            }
        )

    prompt_sections = [
        f"User prompt: {user_prompt}",
        f"Before diagnostics:\n{before_diag_text}",
        f"After diagnostics:\n{after_diag_text}",
        f"Level 1 deterministic findings:\n{level1_text}",
        f"After layer metadata:\n{_format_layer_metadata(after_doc)}",
    ]
    if before_doc is not None:
        prompt_sections.append(
            f"Before canvas size: {before_doc.canvas_width}x{before_doc.canvas_height}"
        )
    if image_labels:
        prompt_sections.append("Attached images:\n" + "\n".join(image_labels))

    text_prompt = "\n\n".join(prompt_sections)
    system_msg = SystemMessage(content=VERIFY_SYSTEM_PROMPT)
    text_only_messages: list[Any] = [system_msg, HumanMessage(content=text_prompt)]

    model_name = (settings.vlm_model or settings.planner_model or "verify").strip()
    breaker = get_circuit_breaker(model_name, settings.openai_base_url)
    breaker.before_call()
    if image_blocks:
        multimodal_messages: list[Any] = [
            system_msg,
            HumanMessage(
                content=[{"type": "text", "text": text_prompt}, *image_blocks]
            ),
        ]
        try:
            verdict = await _call_vlm_once(vlm, multimodal_messages)
        except asyncio.CancelledError:
            breaker.release_probe()
            raise
        except (TimeoutError, APITimeoutError, LLMCircuitOpenError) as exc:
            breaker.record_failure(exc)
            raise
        except Exception as exc:
            breaker.record_failure(exc)
            logger.warning(
                "Multimodal verify VLM call failed; retrying with text-only prompt",
                exc_info=True,
            )
            breaker.before_call()
            try:
                verdict = await _call_vlm_once(vlm, text_only_messages)
            except asyncio.CancelledError:
                breaker.release_probe()
                raise
            except Exception as retry_exc:
                breaker.record_failure(retry_exc)
                raise
            breaker.record_success()
            return verdict
        breaker.record_success()
        return verdict

    try:
        verdict = await _call_vlm_once(vlm, text_only_messages)
    except asyncio.CancelledError:
        breaker.release_probe()
        raise
    except Exception as exc:
        breaker.record_failure(exc)
        raise
    breaker.record_success()
    return verdict


def _clean_suggestions(
    suggestions: Sequence[str],
    user_prompt: str,
    issues: Sequence[str],
    *,
    ensure_non_empty: bool,
) -> list[str]:
    """Normalize and bound suggested follow-up actions to at most 3 items.

    Args:
        suggestions: Raw suggestion strings.
        user_prompt: Original user prompt for fallback language matching.
        issues: Detected issues for fallback suggestion generation.
        ensure_non_empty: Whether to populate fallback suggestions when empty.

    Returns:
        Cleaned list of at most 3 suggestion strings.
    """
    cleaned: list[str] = []
    for item in suggestions:
        trimmed = item.strip()
        if trimmed and trimmed not in cleaned:
            cleaned.append(trimmed)
        if len(cleaned) >= MAX_SUGGESTED_ACTIONS:
            break
    if not cleaned and ensure_non_empty:
        return _default_suggestions(user_prompt, issues)
    return cleaned[:MAX_SUGGESTED_ACTIONS]


def _downgrade_to_needs_user_action(
    verdict: VerifyVerdict,
    user_prompt: str,
    *,
    conflict: bool = False,
) -> VerifyVerdict:
    """Downgrade a verdict to `needs_user_action` with cleared auto-fix steps.

    Args:
        verdict: Original verdict to downgrade.
        user_prompt: Original user prompt for language matching.
        conflict: Whether downgrade was caused by a concurrent canvas edit.

    Returns:
        Sanitized `needs_user_action` VerifyVerdict.
    """
    issues = [item.strip() for item in verdict.issues if item.strip()]
    summary = _default_summary(
        "needs_user_action", user_prompt, issues, conflict=conflict
    )

    return VerifyVerdict(
        verdict="needs_user_action",
        summary=summary,
        issues=issues,
        defects=list(verdict.defects),
        auto_fix_steps=[],
        suggested_actions=_clean_suggestions(
            verdict.suggested_actions,
            user_prompt,
            issues,
            ensure_non_empty=True,
        ),
    )


def _sanitize_and_validate_verdict(
    verdict: VerifyVerdict,
    user_prompt: str,
) -> VerifyVerdict:
    """Enforce whitelist, step count cap, and parameter validation on a verdict.

    Args:
        verdict: Raw VerifyVerdict from Level 2 or Level 1 fallback.
        user_prompt: Original user prompt for fallback copy language.

    Returns:
        Validated and bounded VerifyVerdict.
    """
    issues = [item.strip() for item in verdict.issues if item.strip()]
    defects = list(verdict.defects)
    summary = verdict.summary.strip() or _default_summary(
        verdict.verdict, user_prompt, issues
    )
    suggestions = _clean_suggestions(
        verdict.suggested_actions,
        user_prompt,
        issues,
        ensure_non_empty=verdict.verdict == "needs_user_action",
    )

    if verdict.verdict != "minor_fix":
        return VerifyVerdict(
            verdict=verdict.verdict,
            summary=summary,
            issues=issues,
            defects=defects,
            auto_fix_steps=[],
            suggested_actions=suggestions,
        )

    raw_steps = list(verdict.auto_fix_steps)
    if not raw_steps:
        return _downgrade_to_needs_user_action(
            VerifyVerdict(
                verdict="needs_user_action",
                summary=summary,
                issues=issues,
                defects=defects,
                auto_fix_steps=[],
                suggested_actions=suggestions,
            ),
            user_prompt,
        )

    if any(step.tool_name not in SYNC_REFINE_WHITELIST for step in raw_steps):
        return _downgrade_to_needs_user_action(
            VerifyVerdict(
                verdict="needs_user_action",
                summary=summary,
                issues=issues,
                defects=defects,
                auto_fix_steps=[],
                suggested_actions=suggestions,
            ),
            user_prompt,
        )

    bounded_steps: list[VerifyAutoFixStep] = []
    for step in raw_steps[:MAX_AUTO_FIX_STEPS]:
        try:
            spec = tool_registry.get_required(step.tool_name)
            spec.validate_params(step.input_params)
        except (KeyError, ValueError, ValidationError):
            return _downgrade_to_needs_user_action(
                VerifyVerdict(
                    verdict="needs_user_action",
                    summary=summary,
                    issues=issues,
                    defects=defects,
                    auto_fix_steps=[],
                    suggested_actions=suggestions,
                ),
                user_prompt,
            )
        bounded_steps.append(step)

    return VerifyVerdict(
        verdict="minor_fix",
        summary=summary,
        issues=issues,
        defects=defects,
        auto_fix_steps=bounded_steps,
        suggested_actions=suggestions,
    )


def build_level1_qa_defects(
    before_diag: ImageDiagnostics | None,
    after_diag: ImageDiagnostics | None,
) -> list[QADefect]:
    """Derive structured four-category QA defects from Level 1 diagnostics.

    Args:
        before_diag: Diagnostics from `started_revision_id`, if available.
        after_diag: Diagnostics from `completed_revision_id`, if available.

    Returns:
        Structured list of `QADefect` instances detected deterministically.
    """
    if after_diag is None:
        return []

    before_oob_ids = (
        {
            issue.layer_id
            for issue in before_diag.text_layout_issues
            if issue.issue_type == "out_of_bounds"
        }
        if before_diag is not None
        else set()
    )
    defects: list[QADefect] = []
    for issue in after_diag.text_layout_issues:
        if issue.issue_type == "out_of_bounds" and (
            before_diag is None or issue.layer_id not in before_oob_ids
        ):
            defects.append(
                QADefect(
                    category="text_anomaly",
                    severity="high",
                    detail=(
                        f"Text layer '{issue.layer_name}' out_of_bounds: {issue.detail}"
                    ),
                    layer_id=issue.layer_id,
                    suggested_param_patch={"clamp_bounds": True},
                )
            )
        elif issue.issue_type == "low_contrast" and (
            issue.contrast_ratio is None
            or issue.contrast_ratio < _MIN_TEXT_CONTRAST_RATIO
        ):
            defects.append(
                QADefect(
                    category="text_anomaly",
                    severity="medium",
                    detail=(
                        f"Text layer '{issue.layer_name}' low_contrast: {issue.detail}"
                    ),
                    layer_id=issue.layer_id,
                    suggested_param_patch={"font_color": "#FFFFFF"},
                )
            )
    return defects


def evaluate_mock_qa(
    *,
    user_prompt: str,
    attempt: int,
    level1_issues: list[str],
    level1_defects: list[QADefect],
) -> VerifyVerdict:
    """Run deterministic zero-cost QA evaluation under `VISION_PROVIDER_MODE=mock`.

    Args:
        user_prompt: Original user editing instruction.
        attempt: 0 for initial QA pass, >= 1 for post-retry re-evaluation.
        level1_issues: Deterministic Level 1 findings.
        level1_defects: Structured Level 1 QA defects.

    Returns:
        Deterministic VerifyVerdict without external network calls.
    """
    trigger_kw = settings.agent_qa_mock_trigger_keyword
    fail_kw = settings.agent_qa_mock_fail_keyword

    if trigger_kw and trigger_kw in user_prompt:
        if attempt == 0:
            defect = QADefect(
                category="cutout_halo",
                severity="high",
                detail="Simulated cutout halo along subject boundary",
                suggested_param_patch={"feather_px": 1, "edge_decontaminate": True},
            )
            return VerifyVerdict(
                verdict="auto_retry",
                summary=_default_summary("auto_retry", user_prompt, [defect.detail]),
                issues=[defect.detail],
                defects=[defect],
                auto_fix_steps=[],
                suggested_actions=[],
            )
        return VerifyVerdict(
            verdict="pass",
            summary=_default_summary("retried_passed", user_prompt, []),
            issues=[],
            defects=[],
            auto_fix_steps=[],
            suggested_actions=[],
        )

    if fail_kw and fail_kw in user_prompt:
        defect = QADefect(
            category="subject_distortion",
            severity="high",
            detail="Simulated subject distortion artifact",
            suggested_param_patch={"preserve_geometry": True},
        )
        if attempt == 0:
            return VerifyVerdict(
                verdict="auto_retry",
                summary=_default_summary("auto_retry", user_prompt, [defect.detail]),
                issues=[defect.detail],
                defects=[defect],
                auto_fix_steps=[],
                suggested_actions=[],
            )
        return VerifyVerdict(
            verdict="needs_user_action",
            summary=_default_summary("needs_user_action", user_prompt, [defect.detail]),
            issues=[defect.detail],
            defects=[defect],
            auto_fix_steps=[],
            suggested_actions=_default_suggestions(user_prompt, [defect.detail]),
        )

    return _fallback_verdict_from_level1(
        user_prompt, level1_issues, defects=level1_defects
    )


_RGBA_COLOR_RE = re.compile(
    r"^rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})"
    r"(?:\s*,\s*(?:0|1|0?\.\d+))?\s*\)$",
    re.IGNORECASE,
)
_HEX_COLOR_RE = re.compile(r"^#([0-9a-fA-F]{3,8})$")


def _parse_color_luminance(color: str | None) -> float | None:
    """Compute approximate perceptual luminance in [0, 255] for hex or rgb(a) strings.

    Args:
        color: CSS color string (`#RGB`, `#RGBA`, `#RRGGBB`, `#RRGGBBAA`, or `rgb(a)`).

    Returns:
        Luminance value in [0.0, 255.0], or None if the format is unrecognized.
    """
    if not color:
        return None
    cleaned = color.strip()
    hex_match = _HEX_COLOR_RE.match(cleaned)
    if hex_match:
        raw = hex_match.group(1)
        if len(raw) in (3, 4):
            r = int(raw[0] * 2, 16)
            g = int(raw[1] * 2, 16)
            b = int(raw[2] * 2, 16)
            return 0.2126 * r + 0.7152 * g + 0.0722 * b
        if len(raw) in (6, 8):
            r = int(raw[0:2], 16)
            g = int(raw[2:4], 16)
            b = int(raw[4:6], 16)
            return 0.2126 * r + 0.7152 * g + 0.0722 * b
        return None

    rgb_match = _RGBA_COLOR_RE.match(cleaned)
    if rgb_match:
        r = min(255, int(rgb_match.group(1)))
        g = min(255, int(rgb_match.group(2)))
        b = min(255, int(rgb_match.group(3)))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    return None


def _choose_contrasting_font_color(
    current_color: str | None,
    preferred_color: str | None = None,
) -> str:
    """Select a high-contrast fallback font color distinct from `current_color`.

    Args:
        current_color: Existing layer font color string.
        preferred_color: Optional suggested font color from QA defect patch.

    Returns:
        Contrasting hex color string (`#111111` for light text, `#FFFFFF` for dark text,
        or `preferred_color` when it provides sufficient luminance contrast).
    """
    cur_lum = _parse_color_luminance(current_color)
    if preferred_color:
        pref_lum = _parse_color_luminance(preferred_color)
        if pref_lum is not None and (
            cur_lum is None or abs(pref_lum - cur_lum) >= 60.0
        ):
            return preferred_color
    if cur_lum is not None and cur_lum >= 128.0:
        return "#111111"
    return "#FFFFFF"


def _is_contrast_defect(defect: QADefect) -> bool:
    """Return True when a QA defect indicates low text contrast.

    Args:
        defect: QA defect to inspect.

    Returns:
        True if the defect targets text contrast or suggests a `font_color` patch.
    """
    detail_lower = defect.detail.lower()
    return (
        "low_contrast" in detail_lower
        or "contrast" in detail_lower
        or "font_color" in defect.suggested_param_patch
    )


def _is_bounds_text_defect(defect: QADefect) -> bool:
    """Return True when a `text_anomaly` defect requires coordinate/size clamping.

    Args:
        defect: QA defect to inspect.

    Returns:
        True when bounds/overflow clamping applies to this defect.
    """
    if defect.category != "text_anomaly":
        return False
    detail_lower = defect.detail.lower()
    if (
        "clamp_bounds" in defect.suggested_param_patch
        or "out_of_bounds" in detail_lower
        or "overflow" in detail_lower
        or "bounds" in detail_lower
        or "clip" in detail_lower
        or "outside" in detail_lower
    ):
        return True
    return not _is_contrast_defect(defect)


def _build_retry_adjustment(
    dag_steps: Sequence[dict[str, Any]],
    defects: Sequence[QADefect],
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Select the affected step and compute parameter adjustments for a QA retry.

    Args:
        dag_steps: Executed DAG steps from the plan.
        defects: Four-category QA defects triggering the retry.

    Returns:
        Tuple of `(tool_name, merged_input_params, adjusted_params_diff)`.
    """
    categories: list[QADefectCategory] = []
    for defect in defects:
        if defect.category not in categories:
            categories.append(defect.category)

    target_layer_id = next(
        (
            defect.layer_id.strip()
            for defect in defects
            if defect.layer_id and defect.layer_id.strip()
        ),
        None,
    )
    has_contrast_defect = any(_is_contrast_defect(defect) for defect in defects)
    has_bounds_text_defect = any(_is_bounds_text_defect(defect) for defect in defects)

    preferred_tools: set[str] = set()
    if "cutout_halo" in categories:
        preferred_tools.update({"remove_background", "extract_object_to_layer"})
    if "subject_distortion" in categories:
        preferred_tools.update(
            {"generate_image", "inpaint", "replace_selection", "replace_background"}
        )
    if "text_anomaly" in categories:
        preferred_tools.update({"update_text_layer", "add_text_layer"})
    if "crop_out_of_bounds" in categories:
        preferred_tools.update({"crop_canvas", "move_layer", "scale_layer"})

    target_step: dict[str, Any] | None = None
    for step in reversed(dag_steps):
        if str(step.get("tool_name") or "") in preferred_tools:
            target_step = step
            break
    if target_step is None and dag_steps:
        target_step = dag_steps[-1]

    default_tool = (
        "remove_background"
        if "cutout_halo" in categories
        else "update_text_layer"
        if "text_anomaly" in categories
        else "move_layer"
        if "crop_out_of_bounds" in categories
        else "inpaint"
    )
    tool_name = (
        str(target_step.get("tool_name") or default_tool)
        if target_step is not None
        else default_tool
    )
    base_params: dict[str, Any] = (
        dict(target_step.get("input_params") or {})
        if target_step is not None and isinstance(target_step.get("input_params"), dict)
        else {}
    )

    adjusted_params: dict[str, Any] = {}
    for category in categories:
        if category == "subject_distortion":
            existing_prompt = str(base_params.get("prompt") or "").strip()
            guardrail = "preserve subject anatomy, proportions, and natural geometry"
            adjusted_params["prompt"] = (
                f"{existing_prompt}; {guardrail}" if existing_prompt else guardrail
            )
            adjusted_params["preserve_geometry"] = True
        elif category == "cutout_halo":
            adjusted_params["feather_px"] = 1
            adjusted_params["edge_decontaminate"] = True
        elif category == "text_anomaly":
            if has_bounds_text_defect:
                adjusted_params["clamp_bounds"] = True
                current_size = base_params.get("font_size")
                if isinstance(current_size, int | float) and current_size > 48:
                    adjusted_params["font_size"] = 48
            if has_contrast_defect:
                adjusted_params["adjust_contrast"] = True
        elif category == "crop_out_of_bounds":
            adjusted_params["clamp_to_canvas"] = True
            adjusted_params["x"] = 0.0
            adjusted_params["y"] = 0.0

    for defect in defects:
        for key, value in defect.suggested_param_patch.items():
            adjusted_params[key] = value

    merged_params = {**base_params, **adjusted_params}
    if target_layer_id is not None:
        adjusted_params["target_layer_id"] = target_layer_id
        merged_params["target_layer_id"] = target_layer_id
        merged_params["layer_id"] = target_layer_id
    return tool_name, merged_params, adjusted_params


def _apply_qa_retry_to_document(
    doc: LayerDocument,
    tool_name: str,
    merged_params: dict[str, Any],
    defects: Sequence[QADefect],
) -> tuple[LayerDocument, bool]:
    """Apply bounded parameter-adjusted QA retry updates to a LayerDocument copy.

    Args:
        doc: Current LayerDocument snapshot.
        tool_name: Selected tool being retried.
        merged_params: Merged input parameters with QA adjustments.
        defects: Defects that triggered the retry.

    Returns:
        Tuple of `(updated_document, changed)` where `changed` is True only
        when the retry produced an actual document modification.
    """
    before_dump = doc.model_dump(mode="json")
    updated = doc.model_copy(deep=True)

    categories = {defect.category for defect in defects}
    targeted_ids: set[str] = {
        defect.layer_id.strip()
        for defect in defects
        if defect.layer_id and defect.layer_id.strip()
    }
    if not targeted_ids:
        raw_target = merged_params.get("target_layer_id")
        if isinstance(raw_target, str) and raw_target.strip():
            targeted_ids.add(raw_target.strip())

    contrast_defects = [defect for defect in defects if _is_contrast_defect(defect)]
    has_contrast = bool(contrast_defects) or bool(merged_params.get("adjust_contrast"))
    bounds_text_defects = [
        defect for defect in defects if _is_bounds_text_defect(defect)
    ]
    has_text_bounds = bool(bounds_text_defects)

    original_text_colors = {
        layer.id: layer.font_color for layer in updated.layers if layer.kind == "text"
    }

    if tool_name in SYNC_REFINE_WHITELIST:
        try:
            spec = tool_registry.get_required(tool_name)
            valid_keys = set(spec.params_schema.model_fields.keys())
            filtered_params = {
                k: v for k, v in merged_params.items() if k in valid_keys
            }
            if has_contrast and tool_name == "update_text_layer":
                # Defer font_color selection to luminance-aware contrast fallback below.
                filtered_params.pop("font_color", None)
            if filtered_params and set(filtered_params.keys()) != {"layer_id"}:
                spec.validate_params(filtered_params)
                updated = apply_sync_tool_to_document(
                    updated, tool_name, filtered_params
                )
        except Exception:
            logger.debug(
                "Falling back to safe document clamp for QA retry on %s",
                tool_name,
                exc_info=True,
            )

    if has_contrast:
        contrast_target_ids = {
            defect.layer_id.strip()
            for defect in contrast_defects
            if defect.layer_id and defect.layer_id.strip()
        } or targeted_ids
        preferred_color_raw = merged_params.get("font_color")
        preferred_color = (
            preferred_color_raw
            if isinstance(preferred_color_raw, str) and preferred_color_raw.strip()
            else None
        )
        for layer in updated.layers:
            if layer.kind != "text":
                continue
            if contrast_target_ids and layer.id not in contrast_target_ids:
                continue
            original_color = original_text_colors.get(layer.id, layer.font_color)
            if layer.font_color == original_color:
                layer.font_color = _choose_contrasting_font_color(
                    original_color,
                    preferred_color=preferred_color,
                )

    if has_text_bounds:
        text_bounds_ids = {
            defect.layer_id.strip()
            for defect in bounds_text_defects
            if defect.layer_id and defect.layer_id.strip()
        } or targeted_ids
        max_x = max(16.0, updated.canvas_width - 120.0)
        max_y = max(16.0, updated.canvas_height - 64.0)
        for layer in updated.layers:
            if layer.kind != "text":
                continue
            if text_bounds_ids and layer.id not in text_bounds_ids:
                continue
            layer.transform.x = max(16.0, min(layer.transform.x, max_x))
            layer.transform.y = max(16.0, min(layer.transform.y, max_y))
            if layer.font_size is not None and layer.font_size > 48:
                layer.font_size = 48

    if "crop_out_of_bounds" in categories:
        crop_target_ids = {
            defect.layer_id.strip()
            for defect in defects
            if defect.category == "crop_out_of_bounds"
            and defect.layer_id
            and defect.layer_id.strip()
        } or targeted_ids
        for layer in updated.layers:
            if crop_target_ids and layer.id not in crop_target_ids:
                continue
            layer.transform.x = max(
                0.0, min(layer.transform.x, float(updated.canvas_width))
            )
            layer.transform.y = max(
                0.0, min(layer.transform.y, float(updated.canvas_height))
            )

    return updated, updated.model_dump(mode="json") != before_dump


def _fallback_verdict_from_level1(
    user_prompt: str,
    level1_issues: list[str],
    *,
    defects: list[QADefect] | None = None,
) -> VerifyVerdict:
    """Build a deterministic verdict when Level 2 VLM is disabled or unconfigured.

    Args:
        user_prompt: Original user prompt for language matching.
        level1_issues: Deterministic Level 1 findings.
        defects: Optional structured four-category QA defects.

    Returns:
        VerifyVerdict derived from Level 1 findings.
    """
    if level1_issues:
        return VerifyVerdict(
            verdict="needs_user_action",
            summary=_default_summary("needs_user_action", user_prompt, level1_issues),
            issues=list(level1_issues),
            defects=list(defects or []),
            auto_fix_steps=[],
            suggested_actions=_default_suggestions(user_prompt, level1_issues),
        )
    return VerifyVerdict(
        verdict="pass",
        summary=_default_summary("pass", user_prompt, []),
        issues=[],
        defects=[],
        auto_fix_steps=[],
        suggested_actions=[],
    )


async def _lock_plan(db: AsyncSession, plan_id: uuid.UUID) -> ExecutionPlan | None:
    """Lock and refresh an ExecutionPlan row.

    Args:
        db: Active database session.
        plan_id: Target plan UUID.

    Returns:
        Locked ExecutionPlan row, or None when missing.
    """
    result = await db.execute(
        select(ExecutionPlan)
        .where(ExecutionPlan.id == plan_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def _has_verify_message(db: AsyncSession, plan_id: uuid.UUID) -> bool:
    """Return True if a `verify` AgentMessage already exists for the plan.

    Args:
        db: Active database session.
        plan_id: Target ExecutionPlan UUID.

    Returns:
        True when a persisted `verify` message already exists for `plan_id`.
    """
    result = await db.execute(
        select(AgentMessage.id)
        .where(
            AgentMessage.plan_id == plan_id,
            AgentMessage.role == "verify",
        )
        .limit(1)
    )
    return isinstance(result.scalar_one_or_none(), uuid.UUID)


async def _next_message_timestamp(db: AsyncSession, session_id: uuid.UUID) -> datetime:
    """Compute a strictly monotonic UTC timestamp for a new verify message.

    Args:
        db: Active database session.
        session_id: Target editing session UUID.

    Returns:
        UTC datetime strictly greater than any existing message in the session.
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
    return max(now, latest + timedelta(milliseconds=1)) if latest is not None else now


async def _mark_verify_skipped(
    session_factory: async_sessionmaker[AsyncSession],
    plan_id: uuid.UUID,
) -> None:
    """Best-effort mark a completed plan's verification status as skipped.

    Args:
        session_factory: Async SQLAlchemy session factory.
        plan_id: Target ExecutionPlan UUID.
    """
    try:
        async with session_factory() as db:
            plan = await _lock_plan(db, plan_id)
            if plan is not None and plan.status == "completed":
                plan.verify_status = "skipped"
                await db.commit()
    except Exception:
        logger.warning(
            "Failed to mark verify_status=skipped for plan %s",
            plan_id,
            exc_info=True,
        )


async def run_plan_verification(
    session_factory: async_sessionmaker[AsyncSession],
    redis_client: aioredis.Redis | None,
    *,
    session_id: uuid.UUID,
    plan_id: uuid.UUID,
) -> dict[str, Any]:
    """Execute bounded two-level verification and optional sync refinement for a plan.

    Args:
        session_factory: Async SQLAlchemy session factory.
        redis_client: Active async Redis client for thumbnail cache and SSE broadcast.
        session_id: Owning EditSession UUID.
        plan_id: Completed ExecutionPlan UUID.

    Returns:
        Summary dictionary describing verification outcome and message metadata.
    """
    verify_timeout = get_verify_timeout_seconds()
    try:
        return await asyncio.wait_for(
            _run_plan_verification_inner(
                session_factory,
                redis_client,
                session_id=session_id,
                plan_id=plan_id,
            ),
            timeout=verify_timeout,
        )
    except TimeoutError:
        logger.warning(
            "Verification timed out after %.1fs for plan %s; marking skipped",
            verify_timeout,
            plan_id,
        )
        await _mark_verify_skipped(session_factory, plan_id)
        return {"status": "skipped", "reason": "verify_timeout"}
    except Exception:
        logger.warning(
            "Verification failed unexpectedly for plan %s; marking skipped",
            plan_id,
            exc_info=True,
        )
        await _mark_verify_skipped(session_factory, plan_id)
        return {"status": "skipped", "reason": "verify_error"}


async def _run_plan_verification_inner(
    session_factory: async_sessionmaker[AsyncSession],
    redis_client: aioredis.Redis | None,
    *,
    session_id: uuid.UUID,
    plan_id: uuid.UUID,
) -> dict[str, Any]:
    """Execute bounded two-level verification inside failure-isolated wrapper.

    Args:
        session_factory: Async SQLAlchemy session factory.
        redis_client: Active async Redis client for thumbnail cache and SSE broadcast.
        session_id: Owning EditSession UUID.
        plan_id: Completed ExecutionPlan UUID.

    Returns:
        Summary dictionary describing verification outcome and message metadata.
    """
    async with session_factory() as db:
        plan = await _lock_plan(db, plan_id)
        if (
            plan is None
            or plan.status != "completed"
            or (plan.verify_round or 0) >= MAX_VERIFY_ROUNDS
        ):
            await db.commit()
            return {"status": "skipped", "reason": "ineligible"}

        if not settings.agent_qa_enabled or plan.qa_enabled is False:
            plan.verify_status = "skipped"
            await db.commit()
            return {"status": "skipped", "reason": "qa_disabled"}

        edit_session = await db.get(EditSession, session_id)
        if (
            not isinstance(edit_session, EditSession)
            or plan.session_id != edit_session.id
        ):
            await db.commit()
            return {"status": "skipped", "reason": "session_missing"}

        started_rev_id = plan.started_revision_id
        completed_rev_id = (
            plan.completed_revision_id or edit_session.current_revision_id
        )
        user_prompt = plan.user_prompt
        dag_steps = list(plan.dag_steps or [])

        before_doc: LayerDocument | None = None
        if started_rev_id is not None:
            before_rev = await db.get(Revision, started_rev_id)
            if isinstance(before_rev, Revision):
                before_doc = LayerDocument.model_validate(before_rev.document)

        after_doc: LayerDocument | None = None
        if completed_rev_id is not None:
            after_rev = await db.get(Revision, completed_rev_id)
            if isinstance(after_rev, Revision):
                after_doc = LayerDocument.model_validate(after_rev.document)

        # Release the plan lock and DB transaction before rendering and VLM calls.
        await db.commit()

    async def _observe_isolated(
        target_rev_id: uuid.UUID,
        target_doc: LayerDocument | None,
        label: str,
    ) -> CanvasObservation | None:
        try:
            async with session_factory() as obs_db:
                return await observe_canvas(
                    obs_db,
                    session=edit_session,
                    revision_id=target_rev_id,
                    document=target_doc,
                    include_selection=False,
                    redis_client=redis_client,
                    commit_before_render=True,
                )
        except Exception:
            logger.warning(
                "%s-canvas observation failed for plan %s",
                label,
                plan_id,
                exc_info=True,
            )
            return None

    before_obs: CanvasObservation | None = None
    after_obs: CanvasObservation | None = None
    if started_rev_id is not None and completed_rev_id is not None:
        if completed_rev_id == started_rev_id:
            before_obs = await _observe_isolated(started_rev_id, before_doc, "Before")
            after_obs = before_obs
        else:
            before_obs, after_obs = await asyncio.gather(
                _observe_isolated(started_rev_id, before_doc, "Before"),
                _observe_isolated(completed_rev_id, after_doc, "After"),
            )
    elif started_rev_id is not None:
        before_obs = await _observe_isolated(started_rev_id, before_doc, "Before")
    elif completed_rev_id is not None:
        after_obs = await _observe_isolated(completed_rev_id, after_doc, "After")

    before_diag = before_obs.diagnostics if before_obs is not None else None
    after_diag = after_obs.diagnostics if after_obs is not None else None
    level1_issues = evaluate_level1_diagnostics(before_diag, after_diag, dag_steps)
    level1_defects = build_level1_qa_defects(before_diag, after_diag)

    qa_mode: QAMode
    if settings.vision_provider_mode == "mock":
        qa_mode = "mock"
        raw_verdict = evaluate_mock_qa(
            user_prompt=user_prompt,
            attempt=0,
            level1_issues=level1_issues,
            level1_defects=level1_defects,
        )
    else:
        try:
            vlm_verdict = await asyncio.wait_for(
                evaluate_with_vlm(
                    user_prompt=user_prompt,
                    before_obs=before_obs,
                    after_obs=after_obs,
                    level1_issues=level1_issues,
                    after_doc=after_doc,
                    before_doc=before_doc,
                ),
                timeout=_VERIFY_VLM_TIMEOUT_SECONDS,
            )
        except Exception:
            logger.warning(
                "Verification VLM failed for plan %s; marking verify_status=skipped",
                plan_id,
                exc_info=True,
            )
            await _mark_verify_skipped(session_factory, plan_id)
            return {"status": "skipped", "reason": "vlm_error"}

        if vlm_verdict is not None:
            qa_mode = "vlm"
            raw_verdict = vlm_verdict
        else:
            qa_mode = "level1"
            raw_verdict = _fallback_verdict_from_level1(
                user_prompt, level1_issues, defects=level1_defects
            )

    verdict = _sanitize_and_validate_verdict(raw_verdict, user_prompt)
    max_retries = min(settings.agent_qa_max_retries, MAX_QA_RETRIES)

    revision_updated = False
    refined_revision: Revision | None = None
    provenance_list: list[QARetryProvenance] = []
    pending_reeval: dict[str, Any] | None = None
    message_revision_id: uuid.UUID | None = None
    final_verify_status: str = "skipped"
    final_verify_round: int = 1
    final_session_id: uuid.UUID = session_id
    serialized_msg: dict[str, Any] = {}
    verify_msg_id: str = ""

    async with session_factory() as db:
        plan = await _lock_plan(db, plan_id)
        if (
            plan is None
            or plan.status != "completed"
            or (plan.verify_round or 0) >= MAX_VERIFY_ROUNDS
        ):
            await db.commit()
            return {"status": "skipped", "reason": "ineligible"}

        if not settings.agent_qa_enabled or plan.qa_enabled is False:
            plan.verify_status = "skipped"
            await db.commit()
            return {"status": "skipped", "reason": "qa_disabled"}

        edit_session = await db.get(
            EditSession,
            plan.session_id,
            with_for_update=True,
            populate_existing=True,
        )
        if not isinstance(edit_session, EditSession):
            await db.commit()
            return {"status": "skipped", "reason": "session_missing"}

        message_revision_id = (
            edit_session.current_revision_id or plan.completed_revision_id
        )

        if verdict.verdict == "auto_retry":
            current_retries = plan.qa_retry_count or 0
            trigger_defects: list[QADefectCategory] = []
            for defect in verdict.defects:
                if defect.category not in trigger_defects:
                    trigger_defects.append(defect.category)

            if current_retries >= max_retries:
                verdict = _downgrade_to_needs_user_action(verdict, user_prompt)
                plan.verify_status = "needs_user_action"
                plan.verify_round = 1
            elif (
                plan.completed_revision_id is None
                or edit_session.current_revision_id != plan.completed_revision_id
            ):
                source_rev = (
                    plan.completed_revision_id
                    or edit_session.current_revision_id
                    or uuid.uuid4()
                )
                provenance_list.append(
                    QARetryProvenance(
                        attempt=current_retries + 1,
                        source_revision_id=source_rev,
                        retried_revision_id=None,
                        tool_run_id=None,
                        trigger_defects=trigger_defects,
                        adjusted_params={},
                        outcome="aborted_conflict",
                    )
                )
                verdict = _downgrade_to_needs_user_action(
                    verdict, user_prompt, conflict=True
                )
                plan.verify_status = "needs_user_action"
                plan.verify_round = 1
            else:
                current_rev = await db.get(Revision, edit_session.current_revision_id)
                if not isinstance(current_rev, Revision):
                    verdict = _downgrade_to_needs_user_action(verdict, user_prompt)
                    plan.verify_status = "needs_user_action"
                    plan.verify_round = 1
                else:
                    tool_name, merged_params, adjusted_params = _build_retry_adjustment(
                        dag_steps, verdict.defects
                    )
                    retried_doc, doc_changed = _apply_qa_retry_to_document(
                        LayerDocument.model_validate(current_rev.document),
                        tool_name,
                        merged_params,
                        verdict.defects,
                    )
                    if not doc_changed and qa_mode != "mock":
                        # Async visual defects without a real sync mutation must not
                        # commit empty revisions or bill phantom ToolRun charges.
                        verdict = _downgrade_to_needs_user_action(verdict, user_prompt)
                        plan.verify_status = "needs_user_action"
                        plan.verify_round = 1
                    else:
                        retry_started_at = datetime.now(UTC)
                        retry_run = ToolRun(
                            id=uuid.uuid4(),
                            plan_id=plan.id,
                            session_id=edit_session.id,
                            tool_name=tool_name,
                            input_params=merged_params,
                            status="running",
                            progress=10,
                            created_at=retry_started_at,
                            started_at=retry_started_at,
                        )
                        db.add(retry_run)
                        try:
                            retry_label = ", ".join(trigger_defects) or tool_name
                            retried_rev = await commit_revision(
                                db,
                                session_id=edit_session.id,
                                base_revision_id=edit_session.current_revision_id,
                                document=retried_doc,
                                action_summary=f"Agent QA auto-retry ({retry_label})",
                            )
                        except (ValueError, RevisionConflictError):
                            logger.warning(
                                "QA auto-retry commit failed for plan %s; aborting",
                                plan.id,
                                exc_info=True,
                            )
                            retry_run.status = "failed"
                            retry_run.finished_at = datetime.now(UTC)
                            retry_run.error_message = (
                                "Revision conflict during QA retry"
                            )
                            provenance_list.append(
                                QARetryProvenance(
                                    attempt=current_retries + 1,
                                    source_revision_id=current_rev.id,
                                    retried_revision_id=None,
                                    tool_run_id=retry_run.id,
                                    trigger_defects=trigger_defects,
                                    adjusted_params=adjusted_params,
                                    outcome="aborted_conflict",
                                )
                            )
                            verdict = _downgrade_to_needs_user_action(
                                verdict, user_prompt, conflict=True
                            )
                            plan.verify_status = "needs_user_action"
                            plan.verify_round = 1
                        else:
                            retry_finished_at = datetime.now(UTC)
                            retry_duration_ms = max(
                                1,
                                int(
                                    (
                                        retry_finished_at - retry_started_at
                                    ).total_seconds()
                                    * 1000
                                ),
                            )
                            retry_source = (
                                "mock:qa-retry"
                                if qa_mode == "mock"
                                else f"qa-retry:{tool_name}"
                            )
                            # In-process synchronous document mutations incur zero
                            # external vision API spend.
                            retry_cost = 0.0
                            retry_run.status = "succeeded"
                            retry_run.progress = 100
                            retry_run.output_revision_id = retried_rev.id
                            retry_run.finished_at = retry_finished_at
                            retry_run.result_data = {
                                "trace": {
                                    "source": retry_source,
                                    "cost": retry_cost,
                                    "duration_ms": retry_duration_ms,
                                    "qa_retry": True,
                                },
                                "adjusted_params": adjusted_params,
                                "trigger_defects": trigger_defects,
                            }
                            plan.qa_retry_count = current_retries + 1
                            plan.verify_round = 1
                            revision_updated = True
                            refined_revision = retried_rev
                            message_revision_id = retried_rev.id
                            final_session_id = plan.session_id
                            pending_reeval = {
                                "attempt": plan.qa_retry_count,
                                "source_revision_id": current_rev.id,
                                "retried_rev": retried_rev,
                                "retried_doc": retried_doc,
                                "tool_run_id": retry_run.id,
                                "trigger_defects": trigger_defects,
                                "adjusted_params": adjusted_params,
                            }
                            # Release FOR UPDATE locks before observation & VLM.
                            await db.commit()
        elif verdict.verdict == "minor_fix" and verdict.auto_fix_steps:
            if (
                plan.completed_revision_id is None
                or edit_session.current_revision_id != plan.completed_revision_id
            ):
                verdict = _downgrade_to_needs_user_action(
                    verdict, user_prompt, conflict=True
                )
                plan.verify_status = "needs_user_action"
                plan.verify_round = 1
            else:
                current_rev = await db.get(Revision, edit_session.current_revision_id)
                if not isinstance(current_rev, Revision):
                    verdict = _downgrade_to_needs_user_action(verdict, user_prompt)
                    plan.verify_status = "needs_user_action"
                    plan.verify_round = 1
                else:
                    try:
                        refined_doc = LayerDocument.model_validate(current_rev.document)
                        for step in verdict.auto_fix_steps:
                            refined_doc = apply_sync_tool_to_document(
                                refined_doc, step.tool_name, step.input_params
                            )
                        new_rev = await commit_revision(
                            db,
                            session_id=edit_session.id,
                            base_revision_id=edit_session.current_revision_id,
                            document=refined_doc,
                            action_summary="Agent auto-refine",
                        )
                    except (ValueError, RevisionConflictError):
                        logger.warning(
                            "Auto-refine failed for plan %s; downgrading",
                            plan.id,
                            exc_info=True,
                        )
                        verdict = _downgrade_to_needs_user_action(verdict, user_prompt)
                        plan.verify_status = "needs_user_action"
                        plan.verify_round = 1
                    else:
                        plan.verify_status = "refined"
                        plan.verify_round = 1
                        revision_updated = True
                        refined_revision = new_rev
                        message_revision_id = new_rev.id
        else:
            plan.verify_status = (
                "passed" if verdict.verdict == "pass" else "needs_user_action"
            )
            plan.verify_round = 1

        if pending_reeval is None:
            qa_report = QAReport(
                verdict=verdict.verdict,
                defects=list(verdict.defects),
                retry_count=plan.qa_retry_count or 0,
                max_retries=max_retries,
                provenance=provenance_list,
                mode=qa_mode,
            )
            plan.qa_report = qa_report.model_dump(mode="json")

            monotonic_ts = await _next_message_timestamp(db, plan.session_id)
            verify_msg = AgentMessage(
                id=uuid.uuid4(),
                session_id=plan.session_id,
                role="verify",
                content=verdict.summary,
                plan_id=plan.id,
                revision_id=message_revision_id,
                meta={
                    "verify_status": plan.verify_status,
                    "issues": list(verdict.issues),
                    "suggestions": list(
                        verdict.suggested_actions[:MAX_SUGGESTED_ACTIONS]
                    ),
                    "auto_refined": revision_updated,
                    "qa_retry_count": plan.qa_retry_count or 0,
                    "qa_report": plan.qa_report,
                },
                created_at=monotonic_ts,
            )
            db.add(verify_msg)
            await db.commit()
            await db.refresh(verify_msg)

            final_verify_status = plan.verify_status
            final_verify_round = plan.verify_round
            final_session_id = plan.session_id
            verify_msg_id = str(verify_msg.id)
            plan_payload = (
                PlanResponse.model_validate(plan)
                if getattr(plan, "created_at", None) is not None
                else None
            )
            serialized_msg = AgentMessageResponse(
                id=verify_msg.id,
                session_id=verify_msg.session_id,
                role="verify",
                content=verify_msg.content,
                plan_id=verify_msg.plan_id,
                revision_id=verify_msg.revision_id,
                meta=dict(verify_msg.meta or {}),
                created_at=verify_msg.created_at,
                plan=plan_payload,
            ).model_dump(mode="json")

    revision_event_published = False
    if pending_reeval is not None:
        retried_rev = cast("Revision", pending_reeval["retried_rev"])
        retried_doc = cast("LayerDocument", pending_reeval["retried_doc"])

        # Publish revision_updated immediately after tx1 commits retried_rev so
        # the frontend receives the committed canvas update even if re-eval fails.
        if redis_client is not None:
            try:
                await publish_revision_updated(
                    redis_client, final_session_id, retried_rev
                )
            except Exception:
                logger.exception(
                    "Failed to publish revision_updated SSE event for plan %s",
                    plan_id,
                )
            revision_event_published = True

        # Re-observe the retried revision outside any row lock so re-evaluation
        # inspects the updated canvas image and fresh Level 1 diagnostics.
        retried_obs: CanvasObservation | None = None
        async with session_factory() as obs_db:
            obs_session = await obs_db.get(EditSession, session_id)
            if isinstance(obs_session, EditSession):
                try:
                    retried_obs = await observe_canvas(
                        obs_db,
                        session=obs_session,
                        revision_id=retried_rev.id,
                        document=retried_doc,
                        include_selection=False,
                        redis_client=redis_client,
                        commit_before_render=True,
                    )
                except Exception:
                    logger.warning(
                        "Post-retry canvas observation failed for plan %s",
                        plan_id,
                        exc_info=True,
                    )

        retried_diag = (
            retried_obs.diagnostics if retried_obs is not None else after_diag
        )
        retried_level1_issues = evaluate_level1_diagnostics(
            before_diag, retried_diag, dag_steps
        )
        retried_level1_defects = build_level1_qa_defects(before_diag, retried_diag)

        reeval_error = False
        reeval_raw: VerifyVerdict | None = None
        if qa_mode == "mock":
            reeval_raw = evaluate_mock_qa(
                user_prompt=user_prompt,
                attempt=1,
                level1_issues=retried_level1_issues,
                level1_defects=retried_level1_defects,
            )
        else:
            try:
                reeval_vlm = await asyncio.wait_for(
                    evaluate_with_vlm(
                        user_prompt=user_prompt,
                        before_obs=before_obs,
                        after_obs=retried_obs if retried_obs is not None else after_obs,
                        level1_issues=retried_level1_issues,
                        after_doc=retried_doc,
                        before_doc=before_doc,
                    ),
                    timeout=_VERIFY_VLM_TIMEOUT_SECONDS,
                )
            except Exception:
                logger.warning(
                    "QA post-retry re-evaluation failed for plan %s; "
                    "marking verify_status=skipped",
                    plan_id,
                    exc_info=True,
                )
                reeval_error = True
                reeval_vlm = None
            if not reeval_error:
                reeval_raw = (
                    reeval_vlm
                    if reeval_vlm is not None
                    else _fallback_verdict_from_level1(
                        user_prompt,
                        retried_level1_issues,
                        defects=retried_level1_defects,
                    )
                )

        if reeval_error or reeval_raw is None:
            provenance_list.append(
                QARetryProvenance(
                    attempt=int(pending_reeval["attempt"]),
                    source_revision_id=cast(
                        "uuid.UUID", pending_reeval["source_revision_id"]
                    ),
                    retried_revision_id=retried_rev.id,
                    tool_run_id=cast("uuid.UUID", pending_reeval["tool_run_id"]),
                    trigger_defects=cast(
                        "list[QADefectCategory]", pending_reeval["trigger_defects"]
                    ),
                    adjusted_params=cast(
                        "dict[str, Any]", pending_reeval["adjusted_params"]
                    ),
                    outcome="retried_failed",
                )
            )
            async with session_factory() as db:
                plan = await _lock_plan(db, plan_id)
                if plan is None:
                    await db.commit()
                    return {"status": "skipped", "reason": "ineligible"}
                if await _has_verify_message(db, plan.id):
                    await db.commit()
                    return {
                        "status": plan.verify_status,
                        "verify_round": plan.verify_round,
                        "revision_updated": revision_updated,
                        "reason": "already_verified",
                    }
                plan.verify_status = "skipped"
                plan.verify_round = 1
                qa_report = QAReport(
                    verdict="needs_user_action",
                    defects=list(verdict.defects),
                    retry_count=plan.qa_retry_count or 0,
                    max_retries=max_retries,
                    provenance=provenance_list,
                    mode=qa_mode,
                )
                plan.qa_report = qa_report.model_dump(mode="json")
                await db.commit()
            return {
                "status": "skipped",
                "verify_round": 1,
                "revision_updated": revision_updated,
                "reason": "reeval_vlm_error",
            }

        reeval_verdict = _sanitize_and_validate_verdict(reeval_raw, user_prompt)
        outcome: QARetryOutcome
        if reeval_verdict.verdict == "pass":
            outcome = "retried_passed"
            next_verify_status = "retried_passed"
            verdict = VerifyVerdict(
                verdict="pass",
                summary=reeval_verdict.summary
                or _default_summary("retried_passed", user_prompt, []),
                issues=[],
                defects=[],
                auto_fix_steps=[],
                suggested_actions=[],
            )
        else:
            outcome = "retried_failed"
            next_verify_status = "needs_user_action"
            verdict = _downgrade_to_needs_user_action(reeval_verdict, user_prompt)

        provenance_list.append(
            QARetryProvenance(
                attempt=int(pending_reeval["attempt"]),
                source_revision_id=cast(
                    "uuid.UUID", pending_reeval["source_revision_id"]
                ),
                retried_revision_id=retried_rev.id,
                tool_run_id=cast("uuid.UUID", pending_reeval["tool_run_id"]),
                trigger_defects=cast(
                    "list[QADefectCategory]", pending_reeval["trigger_defects"]
                ),
                adjusted_params=cast(
                    "dict[str, Any]", pending_reeval["adjusted_params"]
                ),
                outcome=outcome,
            )
        )

        # Second short transaction: persist final QA verdict and verify message.
        async with session_factory() as db:
            plan = await _lock_plan(db, plan_id)
            if plan is None:
                await db.commit()
                return {"status": "skipped", "reason": "ineligible"}
            if await _has_verify_message(db, plan.id):
                await db.commit()
                return {
                    "status": plan.verify_status,
                    "verify_round": plan.verify_round,
                    "revision_updated": revision_updated,
                    "reason": "already_verified",
                }

            plan.verify_status = next_verify_status
            plan.verify_round = 1
            qa_report = QAReport(
                verdict=verdict.verdict,
                defects=list(verdict.defects),
                retry_count=plan.qa_retry_count or 0,
                max_retries=max_retries,
                provenance=provenance_list,
                mode=qa_mode,
            )
            plan.qa_report = qa_report.model_dump(mode="json")

            monotonic_ts = await _next_message_timestamp(db, plan.session_id)
            verify_msg = AgentMessage(
                id=uuid.uuid4(),
                session_id=plan.session_id,
                role="verify",
                content=verdict.summary,
                plan_id=plan.id,
                revision_id=message_revision_id,
                meta={
                    "verify_status": plan.verify_status,
                    "issues": list(verdict.issues),
                    "suggestions": list(
                        verdict.suggested_actions[:MAX_SUGGESTED_ACTIONS]
                    ),
                    "auto_refined": revision_updated,
                    "qa_retry_count": plan.qa_retry_count or 0,
                    "qa_report": plan.qa_report,
                },
                created_at=monotonic_ts,
            )
            db.add(verify_msg)
            await db.commit()
            await db.refresh(verify_msg)

            final_verify_status = plan.verify_status
            final_verify_round = plan.verify_round
            final_session_id = plan.session_id
            verify_msg_id = str(verify_msg.id)
            plan_payload = (
                PlanResponse.model_validate(plan)
                if getattr(plan, "created_at", None) is not None
                else None
            )
            serialized_msg = AgentMessageResponse(
                id=verify_msg.id,
                session_id=verify_msg.session_id,
                role="verify",
                content=verify_msg.content,
                plan_id=verify_msg.plan_id,
                revision_id=verify_msg.revision_id,
                meta=dict(verify_msg.meta or {}),
                created_at=verify_msg.created_at,
                plan=plan_payload,
            ).model_dump(mode="json")

    if (
        refined_revision is not None
        and redis_client is not None
        and not revision_event_published
    ):
        try:
            await publish_revision_updated(
                redis_client, final_session_id, refined_revision
            )
        except Exception:
            logger.exception(
                "Failed to publish revision_updated SSE event for plan %s", plan_id
            )

    if redis_client is not None:
        try:
            await publish_session_event(
                redis_client,
                str(final_session_id),
                {
                    "event_type": "agent_message",
                    "session_id": str(final_session_id),
                    "message": serialized_msg,
                    "revision_updated": revision_updated,
                },
            )
        except Exception:
            logger.exception(
                "Failed to publish agent_message SSE event for plan %s", plan_id
            )

    return {
        "status": final_verify_status,
        "verify_round": final_verify_round,
        "revision_updated": revision_updated,
        "message_id": verify_msg_id,
    }
