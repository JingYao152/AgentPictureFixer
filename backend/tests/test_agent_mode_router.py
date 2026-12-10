"""Unit tests for deterministic mode routing and tool-free clarification."""

from __future__ import annotations

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
import pytest

from app.agent import mode_router
from app.agent.mode_router import (
    build_style_preset_turn,
    clarify_instruction,
    match_style_preset,
    route_turn_mode,
)
from app.schemas.layer_doc import LayerDocument, LayerNode
from app.schemas.style_preset import STYLE_PRESETS, preset_patch


@pytest.mark.parametrize(
    "prompt",
    [
        "先提亮一点看看效果，再决定下一步",  # ruff: ignore[ambiguous-unicode-character-string]
        "试着调暖一点看看",
        "一步步把画面调亮",
        "Try brightening a bit and see how it looks, then decide next",
        "Adjust exposure step by step",
    ],
)
def test_auto_routes_iterative_prompts_to_react(prompt: str) -> None:
    """Iterative or observational prompts route to ReAct under auto."""
    decision = route_turn_mode(prompt, requested_mode="auto")
    assert decision.resolved_mode == "react"
    assert decision.reason == "iterative_marker"


@pytest.mark.parametrize(
    "prompt",
    [
        "去掉背景，水平翻转，再调暖一点",  # ruff: ignore[ambiguous-unicode-character-string]
        "去背景并水平翻转",
        "水平翻转并调亮",
        "删除背景图层",
        "裁剪成 800x800",
        "Remove the background, flip horizontally, and warm the image",
    ],
)
def test_auto_routes_multi_action_async_or_destructive_to_plan(prompt: str) -> None:
    """Multi-action, async, and destructive prompts route to plan under auto."""
    decision = route_turn_mode(prompt, requested_mode="auto")
    assert decision.resolved_mode == "plan"
    assert decision.reason == "multi_action_or_async"


@pytest.mark.parametrize(
    "prompt",
    [
        "水平翻转",
        "调亮一点",
        "再暖一点",
        "再亮一点，大小保持",  # ruff: ignore[ambiguous-unicode-character-string]
        "旋转90度",
        "Flip horizontally",
        "Increase exposure slightly",
    ],
)
def test_auto_keeps_single_explicit_sync_edit_on_plan(prompt: str) -> None:
    """Auto never routes a single explicit sync edit away from plan."""
    decision = route_turn_mode(prompt, requested_mode="auto")
    assert decision.resolved_mode == "plan"
    assert decision.reason == "default_plan"


@pytest.mark.parametrize(
    "prompt",
    [
        "帮我把它弄得好看一点",
        "你觉得这张照片怎么调会更好看？",  # ruff: ignore[ambiguous-unicode-character-string]
        "帮我美化一下",
        "Make it look better",
        "How should I edit this photo?",
    ],
)
def test_auto_routes_ambiguous_or_advisory_to_clarify(prompt: str) -> None:
    """Ambiguous or advisory prompts without measurable targets route to clarify."""
    decision = route_turn_mode(prompt, requested_mode="auto")
    assert decision.resolved_mode == "clarify"
    assert decision.reason == "ambiguous_or_advisory"


@pytest.mark.parametrize(
    ("prompt", "mode", "reason"),
    [
        ("先提亮一点再帮我把背景换成海边", "plan", "multi_action_or_async"),
        ("把背景换掉，再调亮一点", "plan", "multi_action_or_async"),  # ruff: ignore[ambiguous-unicode-character-string]
        ("换个背景看看效果", "plan", "multi_action_or_async"),
        ("把文字放大一点看看效果", "react", "iterative_marker"),
        ("加个文字看看效果", "react", "iterative_marker"),
        ("帮我把上面那行字改成新品上市", "plan", "default_plan"),
        ("把照片里的文字提取出来", "plan", "default_plan"),
    ],
)
def test_auto_colloquial_compound_instruction_matrix(
    prompt: str, mode: str, reason: str
) -> None:
    """Colloquial Chinese compound instructions keep their expected route."""
    decision = route_turn_mode(prompt, requested_mode="auto")
    assert decision.resolved_mode == mode
    assert decision.reason == reason


def test_explicit_mode_bypasses_all_markers() -> None:
    """Explicit react or plan overrides every automatic routing marker."""
    # Multi-action + async prompt forced to react
    react_decision = route_turn_mode(
        "去掉背景并水平翻转",
        requested_mode="react",
    )
    assert react_decision.resolved_mode == "react"
    assert react_decision.reason == "explicit_react"

    # Iterative prompt forced to plan
    plan_decision = route_turn_mode(
        "先提亮一点看看效果，再决定下一步",  # ruff: ignore[ambiguous-unicode-character-string]
        requested_mode="plan",
    )
    assert plan_decision.resolved_mode == "plan"
    assert plan_decision.reason == "explicit_plan"

    # Ambiguous prompt forced to plan or react
    assert (
        route_turn_mode("帮我把它弄得好看一点", requested_mode="plan").resolved_mode
        == "plan"
    )
    assert (
        route_turn_mode("帮我把它弄得好看一点", requested_mode="react").resolved_mode
        == "react"
    )


@pytest.mark.asyncio
async def test_clarify_instruction_uses_unbound_model_and_extracts_options() -> None:
    """Clarification calls the model without tool bindings and caps options at 3."""
    seen_messages: list[object] = []

    def fake_invoke(messages: object) -> AIMessage:
        seen_messages.append(messages)
        return AIMessage(
            content=(
                "你希望先调整哪一项?\n"
                "1. 提高曝光与阴影\n"
                "2. 调整为暖色调\n"
                "3. 裁剪构图\n"
                "4. 额外第四项应被截断"
            )
        )

    fake_model = RunnableLambda(fake_invoke)
    result = await clarify_instruction(
        "帮我把它弄得好看一点",
        "canvas 1080x1080; 1 layers",
        history=[{"role": "user", "content": "你好"}],
        model=fake_model,
    )

    assert result.used_fallback is False
    assert "你希望先调整哪一项" in result.reply_text
    assert result.suggestions == ["提高曝光与阴影", "调整为暖色调", "裁剪构图"]
    assert len(seen_messages) == 1


@pytest.mark.asyncio
async def test_clarify_instruction_falls_back_on_model_failure_zh_and_en(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Model failure or unavailability falls back to localized templates."""

    def failing_invoke(_messages: object) -> AIMessage:
        raise RuntimeError("upstream timeout")

    failing_model = RunnableLambda(failing_invoke)

    zh_result = await clarify_instruction(
        "帮我把它弄得好看一点",
        "canvas 1080x1080",
        model=failing_model,
    )
    assert zh_result.used_fallback is True
    assert "?" in zh_result.reply_text
    assert len(zh_result.suggestions) == 3

    en_result = await clarify_instruction(
        "Make it look better",
        "canvas 1080x1080",
        model=failing_model,
    )
    assert en_result.used_fallback is True
    assert "?" in en_result.reply_text
    assert len(en_result.suggestions) == 3

    monkeypatch.setattr(mode_router, "get_clarification_model", lambda: None)
    unavailable_result = await clarify_instruction(
        "How should I edit this photo?",
        "canvas 1080x1080",
    )
    assert unavailable_result.used_fallback is True
    assert len(unavailable_result.suggestions) == 3


JAPANESE_FRESH = STYLE_PRESETS[0]


@pytest.mark.parametrize(
    "prompt",
    [
        "日系清新",
        "调成日系清新",
        "应用日系清新。",
        "Japanese Fresh",
        "apply Japanese Fresh",
        "APPLY JAPANESE FRESH.",
    ],
)
def test_match_style_preset_accepts_standalone_forms(prompt: str) -> None:
    """Standalone names and application phrases match one preset."""
    assert match_style_preset(prompt) == JAPANESE_FRESH


@pytest.mark.parametrize(
    "prompt",
    [
        "这张图适合日系清新吗？",  # ruff: ignore[ambiguous-unicode-character-string]
        "调成日系清新，然后去背景",  # ruff: ignore[ambiguous-unicode-character-string]
        "不要调成日系清新",
        "do not apply Japanese Fresh",
        "apply Japanese Fresh now",
        "电影感和日系清新",
        "Japanese Fresh?",
    ],
)
def test_match_style_preset_rejects_question_negation_and_compound(
    prompt: str,
) -> None:
    """Questions, negations, and compound requests keep their full text."""
    assert match_style_preset(prompt) is None


def _preset_document(
    *,
    active_layer_id: str | None = "l1",
    kind: str = "raster",
    locked: bool = False,
) -> LayerDocument:
    """Build a one-layer document with a configurable active target.

    Returns:
        Layer document used to resolve preset targets.
    """
    return LayerDocument(
        canvas_width=800,
        canvas_height=600,
        active_layer_id=active_layer_id,
        layers=[
            LayerNode(
                id="l1",
                name="Base",
                kind=kind,  # type: ignore[arg-type]
                locked=locked,
            )
        ],
    )


def test_build_style_preset_turn_targets_active_raster_layer() -> None:
    """A valid target produces one adjust_color step with only recipe fields."""
    turn = build_style_preset_turn(JAPANESE_FRESH, _preset_document())

    assert turn.blocked_reason is None
    assert turn.step is not None
    assert turn.step.tool_name == "adjust_color"
    assert turn.step.input_params == {
        "layer_id": "active_layer",
        **preset_patch(JAPANESE_FRESH),
    }


@pytest.mark.parametrize(
    ("active_layer_id", "kind", "locked", "reason"),
    [
        (None, "raster", False, "missing_active_layer"),
        ("l1", "raster", True, "locked_layer"),
        ("l1", "text", False, "non_raster_layer"),
    ],
)
def test_build_style_preset_turn_blocks_ineligible_target(
    active_layer_id: str | None,
    kind: str,
    locked: bool,
    reason: str,
) -> None:
    """Ineligible targets produce a blocked reason and no step."""
    turn = build_style_preset_turn(
        JAPANESE_FRESH,
        _preset_document(
            active_layer_id=active_layer_id,
            kind=kind,
            locked=locked,
        ),
    )

    assert turn.step is None
    assert turn.blocked_reason == reason
