"""Unit tests for the LLM planner's schemas, context and fallback behavior."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING
import uuid

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
import pytest

from app.agent import planner as planner_module
from app.core.config import settings
from app.models.revision import Revision
from app.schemas.layer_doc import (
    ColorAdjustments,
    CropBox,
    LayerDocument,
    LayerNode,
    Transform2D,
)
from app.tools.defs import register_all_tools

if TYPE_CHECKING:
    from typing import Any, ClassVar


def setup_function() -> None:
    """Ensure tools are registered before tests."""
    register_all_tools()


def test_build_tool_schemas_covers_all_tools() -> None:
    """Every registered tool becomes an OpenAI function schema with its name."""
    schemas = planner_module.build_tool_schemas()

    assert len(schemas) == 29
    by_name = {schema["function"]["name"]: schema["function"] for schema in schemas}
    assert "adjust_color" in by_name
    assert "revert_revision" in by_name
    assert {"set_blend_mode", "apply_layer_mask"} <= set(by_name)
    assert by_name["set_blend_mode"]["parameters"]["properties"]["blend_mode"]["enum"]
    assert by_name["adjust_color"]["description"]
    assert by_name["adjust_color"]["parameters"]["type"] == "object"
    assert {"add_text_layer", "update_text_layer"} <= set(by_name)
    assert "text" in by_name["add_text_layer"]["parameters"]["properties"]
    decompose = by_name["decompose_layers"]["parameters"]["properties"]
    assert decompose["include_text"]["default"] is False
    assert decompose["include_text"]["type"] == "boolean"
    erase = by_name["erase_selection"]["parameters"]["properties"]
    assert "prompt" in erase
    assert erase["prompt"]["default"] is None
    replace = by_name["replace_selection"]["parameters"]
    assert "prompt" in replace["required"]


def test_planner_instruction_propagates_erase_intent() -> None:
    """The planner is told to copy the removal target into erase_selection.prompt."""
    assert "erase_selection.prompt" in planner_module.PLANNER_SYSTEM_PROMPT
    assert "replace_selection.prompt" in planner_module.PLANNER_SYSTEM_PROMPT


def test_build_canvas_context_lists_layers() -> None:
    """Canvas summary carries dimensions, ordered layers and active layer."""
    document = LayerDocument(
        canvas_width=800,
        canvas_height=600,
        active_layer_id="layer_a",
        layers=[
            LayerNode(id="layer_b", name="Background", role="background"),
            LayerNode(id="layer_a", name="Subject", role="subject", visible=False),
        ],
    )

    context = planner_module.build_canvas_context(document, revision_number=7)

    assert "800x600" in context
    assert "layer_b=Background(background)" in context
    assert "layer_a=Subject(subject) (hidden)" in context
    assert "active layer layer_a" in context
    assert "revision 7" in context


def test_canvas_context_includes_text_content() -> None:
    """Text layers expose truncated content so the planner can target them."""
    long_text = "Add a bold summer headline over the hero shot" * 3
    document = LayerDocument(
        canvas_width=800,
        canvas_height=600,
        active_layer_id="layer_t",
        layers=[
            LayerNode(
                id="layer_t",
                name="Title",
                kind="text",
                role="text",
                text_content=long_text,
            )
        ],
    )

    context = planner_module.build_canvas_context(document)

    assert 'text="Add a bold summer headline over the hero' in context
    assert long_text not in context


def test_build_canvas_context_includes_transforms_adjustments_and_revisions() -> None:
    """Canvas summary exposes transforms, adjustments, selection, and revisions."""
    session_id = uuid.uuid4()
    now = datetime.now(UTC)
    revisions = [
        Revision(
            id=uuid.uuid4(),
            session_id=session_id,
            revision_number=num,
            document={},
            action_summary=f"Edit #{num}",
            created_at=now,
        )
        for num in range(5, -1, -1)
    ]
    document = LayerDocument(
        canvas_width=1200,
        canvas_height=900,
        active_layer_id="layer_1",
        layers=[
            LayerNode(
                id="layer_1",
                name="Hero",
                role="subject",
                locked=True,
                opacity=0.75,
                transform=Transform2D(
                    x=12.0,
                    y=-8.0,
                    scale_x=1.5,
                    scale_y=1.5,
                    rotation=15.0,
                    flip_x=True,
                    crop=CropBox(x=10, y=20, width=300, height=200),
                ),
                adjustments=ColorAdjustments(exposure=0.3, temperature=-0.2),
            ),
            LayerNode(
                id="layer_2",
                name="Headline",
                kind="text",
                role="text",
                text_content="Summer Sale",
                font_family="Playfair Display",
                font_size=48,
                font_color="#FFAA00",
            ),
        ],
    )

    context = planner_module.build_canvas_context(
        document,
        revision_number=5,
        active_selection=True,
        recent_revisions=revisions,
    )

    assert "(locked)" in context
    assert "pos=(12,-8)" in context
    assert "scale=(1.50,1.50)" in context
    assert "rot=15.0" in context
    assert "flip_x" in context
    assert "crop=(10,20,300,200)" in context
    assert "opacity=0.75" in context
    assert "adj={exposure:+0.30, temperature:-0.20}" in context
    assert 'text="Summer Sale"' in context
    assert 'font="Playfair Display" size=48 color=#FFAA00' in context
    assert "selection=active" in context
    assert "recent revisions: #5: Edit #5" in context
    assert "#1: Edit #1" in context
    assert "#0: Edit #0" not in context


@pytest.mark.asyncio
async def test_text_instruction_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    """A text instruction maps to the registered text tools."""

    class FakeMessage:
        tool_calls: ClassVar[list[dict[str, Any]]] = [
            {
                "name": "add_text_layer",
                "args": {"text": "Summer Sale", "font_size": 64},
            },
            {
                "name": "update_text_layer",
                "args": {"layer_id": "layer_t", "font_color": "#FF0000"},
            },
        ]

    class FakePlanner:
        async def ainvoke(self, _messages: list[Any]) -> FakeMessage:
            return FakeMessage()

    monkeypatch.setattr(planner_module, "get_planner", lambda: FakePlanner())

    outcome = await planner_module.plan_with_llm("加一个促销标题并改成红色", "画布")

    assert outcome.mode == "plan"
    assert outcome.steps == [
        {"tool": "add_text_layer", "params": {"text": "Summer Sale", "font_size": 64}},
        {
            "tool": "update_text_layer",
            "params": {"layer_id": "layer_t", "font_color": "#FF0000"},
        },
    ]


@pytest.mark.asyncio
async def test_plan_with_llm_disabled_returns_unavailable() -> None:
    """A disabled planner returns unavailable without touching the network."""
    outcome = await planner_module.plan_with_llm("调亮", "画布")
    assert outcome.mode == "unavailable"
    assert outcome.steps == []


@pytest.mark.asyncio
async def test_plan_with_llm_parses_tool_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tool calls become the internal `{tool, params}` step shape."""

    class FakeMessage:
        tool_calls: ClassVar[list[dict[str, Any]]] = [
            {"name": "flip_horizontal", "args": {}},
            {"name": "adjust_color", "args": {"layer_id": "l1", "exposure": 0.2}},
        ]

    class FakePlanner:
        async def ainvoke(self, messages: list[Any]) -> FakeMessage:
            assert messages
            return FakeMessage()

    monkeypatch.setattr(planner_module, "get_planner", lambda: FakePlanner())

    outcome = await planner_module.plan_with_llm("翻转并调亮", "画布")

    assert outcome.mode == "plan"
    assert outcome.steps == [
        {"tool": "flip_horizontal", "params": {}},
        {"tool": "adjust_color", "params": {"layer_id": "l1", "exposure": 0.2}},
    ]


@pytest.mark.asyncio
async def test_plan_with_llm_follows_up_until_done(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Single-call-per-turn gateways are followed up until no new steps remain."""
    script: list[list[dict[str, Any]]] = [
        [{"name": "remove_background", "args": {}}],
        [{"name": "flip_horizontal", "args": {}}],
        [{"name": "adjust_color", "args": {"layer_id": "l1", "exposure": 0.2}}],
        [],
    ]

    @dataclass
    class FakeMessage:
        tool_calls: list[dict[str, Any]]

    class ScriptedPlanner:
        def __init__(self) -> None:
            self.turn = 0

        async def ainvoke(self, _messages: list[Any]) -> FakeMessage:
            calls = script[self.turn] if self.turn < len(script) else []
            self.turn += 1
            return FakeMessage(calls)

    planner = ScriptedPlanner()
    monkeypatch.setattr(planner_module, "get_planner", lambda: planner)

    outcome = await planner_module.plan_with_llm("去背景、翻转、调亮", "画布")

    assert outcome.mode == "plan"
    assert [step["tool"] for step in outcome.steps] == [
        "remove_background",
        "flip_horizontal",
        "adjust_color",
    ]
    assert planner.turn == 4


@pytest.mark.asyncio
async def test_plan_with_llm_failure_returns_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A model error must degrade to unavailable for deterministic fallback."""

    class ExplodingPlanner:
        async def ainvoke(self, _messages: list[Any]) -> None:
            raise RuntimeError("planner offline")

    monkeypatch.setattr(planner_module, "get_planner", lambda: ExplodingPlanner())

    outcome = await planner_module.plan_with_llm("调亮", "画布")
    assert outcome.mode == "unavailable"


@pytest.mark.asyncio
async def test_plan_with_llm_ignores_invalid_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Calls without a usable tool name are dropped; empty result is unavailable."""

    class FakeMessage:
        tool_calls: ClassVar[list[Any]] = [
            {"args": {}},
            {"name": "", "args": {}},
            "not-a-dict",
        ]

    class FakePlanner:
        async def ainvoke(self, _messages: list[Any]) -> FakeMessage:
            return FakeMessage()

    monkeypatch.setattr(planner_module, "get_planner", lambda: FakePlanner())

    outcome = await planner_module.plan_with_llm("调亮", "画布")
    assert outcome.mode == "unavailable"


@pytest.mark.asyncio
async def test_plan_with_llm_returns_reply_without_tool_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Natural language answers without tool calls map to mode='reply'."""

    @dataclass
    class FakeMessage:
        tool_calls: list[Any]
        content: object

    class ReplyPlanner:
        async def ainvoke(self, _messages: list[Any]) -> FakeMessage:
            return FakeMessage(
                tool_calls=[],
                content=[{"type": "text", "text": "Try raising exposure by +0.20."}],
            )

    monkeypatch.setattr(planner_module, "get_planner", lambda: ReplyPlanner())

    outcome = await planner_module.plan_with_llm("这张图怎么调更好看?", "画布")
    assert outcome.mode == "reply"
    assert outcome.reply_text == "Try raising exposure by +0.20."
    assert outcome.steps == []


@pytest.mark.asyncio
async def test_plan_with_llm_returns_unsupported_for_prefixed_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Out-of-domain replies prefixed with [UNSUPPORTED] map to mode='unsupported'."""

    @dataclass
    class FakeMessage:
        tool_calls: list[Any]
        content: str

    class UnsupportedPlanner:
        async def ainvoke(self, _messages: list[Any]) -> FakeMessage:
            return FakeMessage(
                tool_calls=[],
                content="[UNSUPPORTED] I can only help with photo editing.",
            )

    monkeypatch.setattr(planner_module, "get_planner", lambda: UnsupportedPlanner())

    outcome = await planner_module.plan_with_llm("帮我写一首诗", "画布")
    assert outcome.mode == "unsupported"
    assert outcome.reply_text == "I can only help with photo editing."
    assert outcome.steps == []


@pytest.mark.asyncio
async def test_plan_with_llm_includes_last_10_history_messages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Planner receives at most the last 10 history messages before the goal."""
    captured: list[Any] = []

    @dataclass
    class FakeMessage:
        tool_calls: list[Any]
        content: str

    class CapturingPlanner:
        async def ainvoke(self, messages: list[Any]) -> FakeMessage:
            captured.extend(messages)
            return FakeMessage(tool_calls=[], content="Done.")

    monkeypatch.setattr(planner_module, "get_planner", lambda: CapturingPlanner())

    history = [
        {
            "role": "user" if idx % 2 == 0 else "assistant",
            "content": f"msg-{idx}",
            **(
                {"plan_summary": "status=completed; steps=[adjust_color(succeeded)]"}
                if idx == 11
                else {}
            ),
        }
        for idx in range(12)
    ]

    outcome = await planner_module.plan_with_llm("再暖一点", "画布", history=history)

    assert outcome.mode == "reply"
    assert isinstance(captured[0], SystemMessage)
    assert isinstance(captured[-1], HumanMessage)
    assert captured[-1].content == "再暖一点"
    history_msgs = captured[1:-1]
    assert len(history_msgs) == 10
    assert all(m.content != "msg-0" for m in history_msgs)
    assert all(m.content != "msg-1" for m in history_msgs)
    assert isinstance(history_msgs[0], HumanMessage)
    assert history_msgs[0].content == "msg-2"
    assert isinstance(history_msgs[-1], AIMessage)
    assert "adjust_color(succeeded)" in str(history_msgs[-1].content)


def test_planner_system_prompt_requires_clarification_for_vague_aesthetic_goals() -> (
    None
):
    """Section 2 explicitly instructs the planner to clarify vague aesthetic goals."""
    rendered = planner_module.PLANNER_SYSTEM_PROMPT.format(
        canvas_context="canvas 1200x800; 1 layers"
    )
    assert "no measurable target" in rendered
    assert "without\n     calling any tools" in rendered
    assert "帮我把它弄得好看一点" in rendered
    assert "make it look better" in rendered
    assert "调亮一点" in rendered
    assert "把标题字号改大一点" in rendered


def test_build_history_messages_strips_multimodal_image_blocks() -> None:
    """Historical entries strip image_url blocks and keep strictly str content."""
    history = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "make it brighter"},
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/jpeg;base64,SECRET_IMG"},
                },
            ],
        },
        {
            "role": "assistant",
            "content": [
                {"type": "image", "url": "https://example.com/old.png"},
                {"type": "text", "text": "Applied exposure +0.2."},
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/jpeg;base64,ONLY_IMG"},
                }
            ],
        },
    ]

    msgs = planner_module.build_history_messages(history)

    assert len(msgs) == 2
    assert isinstance(msgs[0], HumanMessage)
    assert msgs[0].content == "make it brighter"
    assert isinstance(msgs[1], AIMessage)
    assert msgs[1].content == "Applied exposure +0.2."


@pytest.mark.asyncio
async def test_get_vlm_model_and_describe_canvas_with_vlm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """get_vlm_model caches ChatOpenAI and describe_canvas_with_vlm bounds output."""
    monkeypatch.setattr(settings, "vlm_model", None)
    planner_module.get_vlm_model.cache_clear()
    assert planner_module.get_vlm_model() is None

    monkeypatch.setattr(settings, "vlm_model", "vision-helper")
    planner_module.get_vlm_model.cache_clear()
    vlm = planner_module.get_vlm_model()
    assert vlm is not None
    assert vlm.model_name == "vision-helper"
    planner_module.get_vlm_model.cache_clear()

    class FakeVLM:
        async def ainvoke(self, _messages: list[Any]) -> AIMessage:
            return AIMessage(content="  " + ("x" * 150) + "  ")

    monkeypatch.setattr(planner_module, "get_vlm_model", lambda: FakeVLM())
    desc = await planner_module.describe_canvas_with_vlm(
        "thumb-data", "Image diagnostics: luma=0.50", "brighten"
    )
    assert desc is not None
    assert len(desc) == 120

    class ExplodingVLM:
        async def ainvoke(self, _messages: list[Any]) -> AIMessage:
            raise RuntimeError("vlm offline")

    monkeypatch.setattr(planner_module, "get_vlm_model", lambda: ExplodingVLM())
    assert (
        await planner_module.describe_canvas_with_vlm(
            "thumb-data-exploding", "", "brighten"
        )
        is None
    )


@pytest.mark.asyncio
async def test_describe_canvas_with_vlm_caches_objective_summary_in_redis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """describe_canvas_with_vlm caches objective summaries in Redis for 600s."""
    import asyncio

    monkeypatch.setattr(settings, "vlm_model", "vision-helper")
    store: dict[str, str] = {}
    ttls: dict[str, int] = {}

    class _FakeCacheRedis:
        async def get(self, key: str) -> bytes | None:
            await asyncio.sleep(0)
            val = store.get(key)
            return val.encode("utf-8") if val is not None else None

        async def set(self, key: str, value: str, *, ex: int = 0) -> bool:
            await asyncio.sleep(0)
            store[key] = value
            ttls[key] = ex
            return True

    vlm_calls = 0

    class _CountingVLM:
        async def ainvoke(self, _messages: list[Any]) -> AIMessage:
            nonlocal vlm_calls
            await asyncio.sleep(0)
            vlm_calls += 1
            return AIMessage(content="Portrait photo with warm lighting.")

    monkeypatch.setattr(planner_module, "get_vlm_model", lambda: _CountingVLM())
    monkeypatch.setattr(
        planner_module, "_get_cache_redis_client", lambda: _FakeCacheRedis()
    )

    desc1 = await planner_module.describe_canvas_with_vlm(
        "same-thumb-b64", "luma=0.50", "brighten"
    )
    desc2 = await planner_module.describe_canvas_with_vlm(
        "same-thumb-b64", "luma=0.50", "make warmer"
    )

    assert desc1 == "Portrait photo with warm lighting."
    assert desc2 == desc1
    assert vlm_calls == 1
    assert any(k.startswith("obs:vlm_desc:") and ttls[k] == 600 for k in ttls)


def test_planner_system_prompt_documents_derived_layers_uuids_and_revert() -> None:
    """Section 1 covers active_layer, UUID hygiene, and revert_revision."""
    rendered = planner_module.PLANNER_SYSTEM_PROMPT.format(
        canvas_context="canvas 1080x1080; 1 layers"
    )
    assert '"active_layer"' in rendered
    assert "source_asset_id" in rendered
    assert "revert_revision" in rendered


@pytest.mark.asyncio
async def test_plan_with_llm_acknowledges_tool_call_ids_and_deduplicates_nulls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Follow-up turns attach ToolMessage acks and ignore None-only param diffs."""
    seen_messages: list[list[Any]] = []

    @dataclass
    class FakeMessage:
        tool_calls: list[dict[str, Any]]
        content: str = ""

    script = [
        [
            {
                "id": "call_1",
                "name": "decompose_layers",
                "args": {"source_asset_id": None, "include_text": False},
            }
        ],
        [
            {
                "id": "call_2",
                "name": "decompose_layers",
                "args": {"include_text": False},
            },
            {
                "id": "call_3",
                "name": "scale_layer",
                "args": {"layer_id": "active_layer", "scale_x": 2.0, "scale_y": 2.0},
            },
        ],
        [],
    ]

    class CapturingPlanner:
        def __init__(self) -> None:
            self.turn = 0

        async def ainvoke(self, messages: list[Any]) -> FakeMessage:
            seen_messages.append(list(messages))
            calls = script[self.turn] if self.turn < len(script) else []
            self.turn += 1
            return FakeMessage(tool_calls=calls)

    monkeypatch.setattr(planner_module, "get_planner", lambda: CapturingPlanner())

    outcome = await planner_module.plan_with_llm(
        "Split subject and background, then scale subject 2x", "canvas 1080x1080"
    )

    assert outcome.mode == "plan"
    assert [step["tool"] for step in outcome.steps] == [
        "decompose_layers",
        "scale_layer",
    ]
    assert len(seen_messages) == 3
    turn1_tool_msgs = [m for m in seen_messages[1] if isinstance(m, ToolMessage)]
    assert len(turn1_tool_msgs) == 1
    assert turn1_tool_msgs[0].tool_call_id == "call_1"
    turn2_tool_msgs = [m for m in seen_messages[2] if isinstance(m, ToolMessage)]
    assert [m.tool_call_id for m in turn2_tool_msgs] == ["call_1", "call_2", "call_3"]
