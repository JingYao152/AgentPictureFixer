"""Unit tests for the LangGraph ReAct state machine and guardrails."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
import uuid

from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableLambda
import pytest

from app.agent.react import CanvasSnapshot, InMemoryReactRuntime, run_react_loop
from app.schemas.layer_doc import LayerDocument, LayerNode
from app.tools.defs import register_all_tools

if TYPE_CHECKING:
    from app.schemas.agent import ReactTraceEntry


def setup_function() -> None:
    """Ensure all 26 tools are registered before each test."""
    register_all_tools()


def _make_doc(*, locked: bool = False) -> LayerDocument:
    """Create a single-layer test document.

    Returns:
        LayerDocument with active layer `l1`.
    """
    return LayerDocument(
        canvas_width=1080,
        canvas_height=1080,
        active_layer_id="l1",
        layers=[LayerNode(id="l1", name="Base", role="base", locked=locked)],
    )


def _scripted_model(
    responses: list[AIMessage],
    seen_messages: list[list[Any]] | None = None,
) -> RunnableLambda[Any, AIMessage]:
    """Build a fake chat model returning scripted AIMessage responses in order.

    Returns:
        RunnableLambda yielding scripted responses.
    """
    index = 0

    def _invoke(messages: object) -> AIMessage:
        nonlocal index
        if seen_messages is not None and isinstance(messages, list):
            seen_messages.append(list(messages))
        if index >= len(responses):
            return AIMessage(content="Done.")
        reply = responses[index]
        index += 1
        return reply

    return RunnableLambda(_invoke)


@pytest.mark.asyncio
async def test_react_two_sequential_sync_edits_expose_observation() -> None:
    """Two sync iterations create two revisions and expose first edit to second step."""
    runtime = InMemoryReactRuntime(_make_doc())
    emitted: list[ReactTraceEntry] = []

    def _capture(entry: ReactTraceEntry) -> None:
        emitted.append(entry)

    runtime.on_step = _capture
    seen_messages: list[list[Any]] = []
    model = _scripted_model(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "c1",
                        "name": "adjust_color",
                        "args": {"layer_id": "l1", "exposure": 0.2},
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "c2",
                        "name": "adjust_color",
                        "args": {"layer_id": "l1", "exposure": 0.4},
                    }
                ],
            ),
            AIMessage(content="已分两步将曝光提升至 +0.40。"),
        ],
        seen_messages=seen_messages,
    )

    result = await run_react_loop(
        session_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        prompt="先提亮一点看看效果, 再决定下一步",
        runtime=runtime,
        model=model,
    )

    assert result.stop_reason == "completed"
    assert result.iterations == 2
    assert result.reply_text == "已分两步将曝光提升至 +0.40。"
    assert len(result.trace) == 2
    assert len(emitted) == 2
    assert len(runtime.revisions) == 3  # initial + 2 edits
    assert runtime.document.layers[0].adjustments.exposure == pytest.approx(0.4)
    assert result.latest_revision_number == 2
    assert result.trace[0].revision_number == 1
    assert result.trace[1].revision_number == 2

    # Second Reason call must observe the first edit's exposure and revision #1
    second_call_msgs = seen_messages[1]
    system_msg = next(m for m in second_call_msgs if isinstance(m, SystemMessage))
    tool_msg = next(m for m in second_call_msgs if isinstance(m, ToolMessage))
    assert "exposure:+0.20" in str(system_msg.content)
    assert "revision 1" in str(system_msg.content)
    assert "exposure:+0.20" in str(tool_msg.content)
    assert "revision=#1" in str(tool_msg.content)


@pytest.mark.asyncio
async def test_react_direct_final_text_and_invalid_model_outputs() -> None:
    """Direct text completes with 0 iterations; invalid output stops safely."""
    runtime = InMemoryReactRuntime(_make_doc())
    direct_result = await run_react_loop(
        session_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        prompt="画面需要调吗",
        runtime=runtime,
        model=_scripted_model([AIMessage(content="当前曝光正常, 无需调整。")]),
    )
    assert direct_result.stop_reason == "completed"
    assert direct_result.iterations == 0
    assert direct_result.trace == []
    assert len(runtime.revisions) == 1

    empty_result = await run_react_loop(
        session_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        prompt="调亮",
        runtime=InMemoryReactRuntime(_make_doc()),
        model=_scripted_model([AIMessage(content="   ")]),
    )
    assert empty_result.stop_reason == "invalid_model_output"
    assert empty_result.iterations == 0

    malformed_result = await run_react_loop(
        session_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        prompt="调亮",
        runtime=InMemoryReactRuntime(_make_doc()),
        model=RunnableLambda(
            lambda _msgs: AIMessage(
                content="",
                tool_calls=[{"id": "bad", "name": "", "args": {}}],
            )
        ),
    )
    assert malformed_result.stop_reason == "invalid_model_output"
    assert malformed_result.iterations == 0

    def _raise(_msgs: object) -> AIMessage:
        raise RuntimeError("gateway down")

    error_result = await run_react_loop(
        session_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        prompt="调亮",
        runtime=InMemoryReactRuntime(_make_doc()),
        model=RunnableLambda(_raise),
    )
    assert error_result.stop_reason == "model_unavailable"
    assert error_result.error == "gateway down"


@pytest.mark.asyncio
async def test_react_aborts_on_concurrent_revision_conflict() -> None:
    """Re-reading current revision before Act aborts on concurrent modification."""
    runtime = InMemoryReactRuntime(_make_doc())

    class _ConflictingRuntime(InMemoryReactRuntime):
        def __init__(self) -> None:
            super().__init__(_make_doc())
            self._loads = 0

        async def load_snapshot(self) -> CanvasSnapshot:
            self._loads += 1
            if self._loads == 2:
                # Simulate another client committing a revision before Act runs
                self.revision_id = uuid.uuid4()
                self.revision_number += 1
            return await super().load_snapshot()

    conflict_runtime = _ConflictingRuntime()
    result = await run_react_loop(
        session_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        prompt="水平翻转",
        runtime=conflict_runtime,
        model=_scripted_model(
            [
                AIMessage(
                    content="",
                    tool_calls=[{"id": "c1", "name": "flip_horizontal", "args": {}}],
                )
            ]
        ),
    )

    assert result.stop_reason == "revision_conflict"
    assert result.trace[0].status == "blocked"
    assert "conflict" in result.trace[0].observation.lower()
    assert len(conflict_runtime.revisions) == 1
    assert runtime.document.layers[0].transform.flip_x is False


@pytest.mark.asyncio
async def test_react_stops_at_max_6_iterations_without_executing_seventh() -> None:
    """Requesting a 7th tool call stops with max_iterations without executing it."""
    runtime = InMemoryReactRuntime(_make_doc())
    calls = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "id": f"c{i}",
                    "name": "adjust_color",
                    "args": {"layer_id": "l1", "exposure": round(0.1 * i, 2)},
                }
            ],
        )
        for i in range(1, 8)
    ]

    result = await run_react_loop(
        session_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        prompt="一步步提亮",
        runtime=runtime,
        model=_scripted_model(calls),
    )

    assert result.stop_reason == "max_iterations"
    assert result.iterations == 6
    assert len(result.trace) == 6
    assert len(runtime.revisions) == 7  # initial + 6 edits
    assert runtime.document.layers[0].adjustments.exposure == pytest.approx(0.6)


@pytest.mark.asyncio
async def test_react_stops_after_two_consecutive_identical_tool_calls() -> None:
    """Third consecutive identical tool+params call is blocked with repeated_action."""
    runtime = InMemoryReactRuntime(_make_doc())
    identical = AIMessage(
        content="",
        tool_calls=[{"id": "c", "name": "flip_horizontal", "args": {"layer_id": "l1"}}],
    )

    result = await run_react_loop(
        session_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        prompt="反复翻转",
        runtime=runtime,
        model=_scripted_model([identical, identical, identical]),
    )

    assert result.stop_reason == "repeated_action"
    assert result.iterations == 2
    assert len(result.trace) == 2
    assert len(runtime.revisions) == 3  # initial + 2 flips


@pytest.mark.asyncio
async def test_react_rejects_invalid_params_and_locked_layer() -> None:
    """Invalid params and locked-layer mutations are blocked before mutation."""
    invalid_runtime = InMemoryReactRuntime(_make_doc())
    invalid_result = await run_react_loop(
        session_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        prompt="调亮",
        runtime=invalid_runtime,
        model=_scripted_model(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "c1",
                            "name": "adjust_color",
                            "args": {"layer_id": "l1", "exposure": 5.0},
                        }
                    ],
                )
            ]
        ),
    )
    assert invalid_result.stop_reason == "validation_failed"
    assert invalid_result.trace[0].status == "blocked"
    assert len(invalid_runtime.revisions) == 1

    locked_runtime = InMemoryReactRuntime(_make_doc(locked=True))
    locked_result = await run_react_loop(
        session_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        prompt="删除图层",
        runtime=locked_runtime,
        model=_scripted_model(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "c1",
                            "name": "delete_layer",
                            "args": {"layer_id": "l1"},
                        }
                    ],
                )
            ]
        ),
    )
    assert locked_result.stop_reason == "locked_layer"
    assert locked_result.trace[0].status == "blocked"
    assert "locked-layer guard" in locked_result.trace[0].observation.lower()
    assert len(locked_runtime.revisions) == 1


@pytest.mark.asyncio
async def test_react_preserves_prior_revision_when_second_tool_fails() -> None:
    """A failure on iteration 2 preserves iteration 1's committed revision."""
    runtime = InMemoryReactRuntime(_make_doc())
    result = await run_react_loop(
        session_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        prompt="先提亮再裁剪",
        runtime=runtime,
        model=_scripted_model(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "c1",
                            "name": "adjust_color",
                            "args": {"layer_id": "l1", "exposure": 0.3},
                        }
                    ],
                ),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "c2",
                            "name": "crop_canvas",
                            "args": {"x": 5000, "y": 0, "width": 100, "height": 100},
                        }
                    ],
                ),
            ]
        ),
    )

    assert result.stop_reason == "tool_failed"
    assert result.iterations == 2
    assert result.trace[0].status == "succeeded"
    assert result.trace[1].status == "failed"
    assert len(runtime.revisions) == 2  # initial + iteration 1 preserved
    assert runtime.document.layers[0].adjustments.exposure == pytest.approx(0.3)
    assert result.latest_revision_number == 1


@pytest.mark.asyncio
async def test_react_async_tool_triggers_handoff_without_extra_iteration() -> None:
    """Selecting an ASYNC_WORKER tool stops ReAct with async_handoff."""
    runtime = InMemoryReactRuntime(_make_doc())
    model_calls = 0

    def _invoke(_msgs: object) -> AIMessage:
        nonlocal model_calls
        model_calls += 1
        return AIMessage(
            content="",
            tool_calls=[{"id": "c1", "name": "remove_background", "args": {}}],
        )

    result = await run_react_loop(
        session_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        prompt="去掉背景",
        runtime=runtime,
        model=RunnableLambda(_invoke),
    )

    assert model_calls == 1
    assert result.stop_reason == "async_handoff"
    assert result.iterations == 1
    assert result.handoff_plan == {"tool": "remove_background", "params": {}}
    assert result.trace[0].status == "handoff"
    assert len(runtime.revisions) == 1  # no inline mutation


def _make_reference_doc() -> LayerDocument:
    """Create a two-subject document whose active layer is the background.

    Returns:
        LayerDocument with person and background layers.
    """
    return LayerDocument(
        canvas_width=1080,
        canvas_height=1080,
        active_layer_id="bg",
        layers=[
            LayerNode(id="base", name="Base", role="base", z_index=0),
            LayerNode(id="person", name="人物", role="subject", z_index=1),
            LayerNode(id="bg", name="背景", role="background", z_index=2),
        ],
    )


@pytest.mark.asyncio
async def test_react_reference_target_overrides_active_layer() -> None:
    """A resolved reference fills a symbolic layer target and records its id."""
    runtime = InMemoryReactRuntime(_make_reference_doc())
    seen_messages: list[list[Any]] = []
    model = _scripted_model(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "c1",
                        "name": "adjust_color",
                        "args": {"layer_id": "active_layer", "exposure": 0.2},
                    }
                ],
            ),
            AIMessage(content="已提亮人物。"),
        ],
        seen_messages=seen_messages,
    )

    result = await run_react_loop(
        session_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        prompt="再把它调亮一点",
        runtime=runtime,
        model=model,
        resolved_target_layer_id="person",
        reference_context=(
            "reference target: person=人物(subject) adj={exposure:+0.00}; "
            "use layer_id=person for the referenced edit"
        ),
    )

    assert result.stop_reason == "completed"
    assert result.trace[0].params_summary["layer_id"] == "person"
    person = next(layer for layer in runtime.document.layers if layer.id == "person")
    background = next(layer for layer in runtime.document.layers if layer.id == "bg")
    assert person.adjustments.exposure == pytest.approx(0.2)
    assert background.adjustments.exposure == pytest.approx(0.0)
    system_msg = next(m for m in seen_messages[0] if isinstance(m, SystemMessage))
    assert "Follow-up reference:" in str(system_msg.content)
    assert "layer_id=person" in str(system_msg.content)


@pytest.mark.asyncio
async def test_react_reference_target_conflict_blocks_before_revision() -> None:
    """A model-chosen layer that contradicts the resolved reference is blocked."""
    runtime = InMemoryReactRuntime(_make_reference_doc())
    result = await run_react_loop(
        session_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        prompt="再把它调亮一点",
        runtime=runtime,
        model=_scripted_model(
            [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "c1",
                            "name": "adjust_color",
                            "args": {"layer_id": "bg", "exposure": 0.2},
                        }
                    ],
                )
            ]
        ),
        resolved_target_layer_id="person",
    )

    assert result.stop_reason == "validation_failed"
    assert result.trace[0].status == "blocked"
    assert "person" in result.trace[0].observation
    assert len(runtime.revisions) == 1
    background = next(layer for layer in runtime.document.layers if layer.id == "bg")
    assert background.adjustments.exposure == pytest.approx(0.0)


@pytest.mark.asyncio
async def test_react_outer_timeout_preserves_partial_revisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exceeding the outer ReAct timeout preserves committed earlier revisions."""
    import asyncio

    import app.agent.react as react_module

    monkeypatch.setattr(react_module, "get_turn_timeout_seconds", lambda: 0.08)
    runtime = InMemoryReactRuntime(_make_reference_doc())
    turn = {"idx": 0}

    class _SlowOnSecondTurn:
        async def ainvoke(self, _messages: object) -> AIMessage:
            turn["idx"] += 1
            if turn["idx"] == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "c1",
                            "name": "adjust_color",
                            "args": {"layer_id": "bg", "exposure": 0.25},
                        }
                    ],
                )
            await asyncio.sleep(1.0)
            return AIMessage(content="too late")

    result = await run_react_loop(
        session_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        prompt="调亮一点看看效果",
        runtime=runtime,
        model=_SlowOnSecondTurn(),  # type: ignore[arg-type]
    )

    assert result.stop_reason == "model_unavailable"
    assert result.error is not None
    assert "timed out" in result.error.lower()
    assert len(runtime.revisions) == 2
    assert result.latest_revision_id == runtime.revision_id
    assert len(result.trace) == 1


@pytest.mark.asyncio
async def test_react_circuit_breaker_open_preserves_prior_revision() -> None:
    """When the LLM circuit breaker opens mid-loop, ReAct fast-fails cleanly."""
    from app.agent.llm_factory import clear_llm_client_cache, get_circuit_breaker
    from app.core.config import settings

    clear_llm_client_cache(reset_breakers=True)

    def _trip_breaker_after_step(_entry: object) -> None:
        breaker = get_circuit_breaker(
            settings.planner_model or "planner", settings.openai_base_url
        )
        for _ in range(5):
            breaker.record_failure(TimeoutError("upstream down"))

    runtime = InMemoryReactRuntime(
        _make_reference_doc(), on_step=_trip_breaker_after_step
    )
    calls = {"count": 0}

    class _TripAfterFirst:
        async def ainvoke(self, _messages: object) -> AIMessage:
            calls["count"] += 1
            if calls["count"] == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "c1",
                            "name": "adjust_color",
                            "args": {"layer_id": "bg", "exposure": 0.3},
                        }
                    ],
                )
            raise AssertionError("Should not invoke model when circuit is OPEN")

    try:
        result = await run_react_loop(
            session_id=uuid.uuid4(),
            message_id=uuid.uuid4(),
            prompt="调亮一点看看效果",
            runtime=runtime,
            model=_TripAfterFirst(),  # type: ignore[arg-type]
        )
    finally:
        clear_llm_client_cache(reset_breakers=True)

    assert result.stop_reason == "model_unavailable"
    assert calls["count"] == 1
    assert len(runtime.revisions) == 2
    assert result.latest_revision_id == runtime.revision_id


@pytest.mark.asyncio
async def test_react_caches_vlm_description_and_sends_image_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ReAct computes vlm_desc once and attaches base64 image only on iteration 0."""
    import asyncio
    from typing import cast

    from app.agent.llm_factory import clear_llm_client_cache
    from app.core.config import settings
    from app.schemas.vision_observe import CanvasObservation

    clear_llm_client_cache(reset_breakers=True)
    obs_dict = CanvasObservation(
        thumbnail_b64="ZmFrZV90aHVtYg==", mime_type="image/jpeg"
    ).model_dump(mode="json")

    monkeypatch.setattr(settings, "planner_vision_enabled", True)
    monkeypatch.setattr(settings, "planner_model", "gpt-planner")
    monkeypatch.setattr(settings, "vlm_model", "gpt-vlm")

    vlm_calls = 0

    async def _fake_vlm_desc(*_args: object, **_kwargs: object) -> str:
        nonlocal vlm_calls
        await asyncio.sleep(0)
        vlm_calls += 1
        return "Dark portrait with centered subject"

    monkeypatch.setattr("app.agent.react.describe_canvas_with_vlm", _fake_vlm_desc)

    step_num = 0

    class _TwoStepModel:
        async def ainvoke(self, _messages: object) -> AIMessage:
            nonlocal step_num
            await asyncio.sleep(0)
            step_num += 1
            if step_num == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "c1",
                            "name": "adjust_color",
                            "args": {"layer_id": "bg", "exposure": 0.2},
                        }
                    ],
                )
            return AIMessage(content="Adjusted exposure.")

    runtime1 = InMemoryReactRuntime(_make_reference_doc())
    res1 = await run_react_loop(
        session_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        prompt="brighten portrait",
        runtime=runtime1,
        observation=obs_dict,
        model=_TwoStepModel(),  # type: ignore[arg-type]
    )
    assert res1.stop_reason == "completed"
    assert vlm_calls == 1

    monkeypatch.setattr(settings, "vlm_model", None)
    seen_image_flags: list[bool] = []

    class _InspectingMultimodalModel:
        async def ainvoke(self, messages: list[Any]) -> AIMessage:
            await asyncio.sleep(0)
            has_image = any(
                isinstance(getattr(m, "content", None), list)
                and any(
                    isinstance(b, dict) and b.get("type") == "image_url"
                    for b in cast("list[Any]", getattr(m, "content", []))
                )
                for m in messages
            )
            seen_image_flags.append(has_image)
            if len(seen_image_flags) == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "c1",
                            "name": "adjust_color",
                            "args": {"layer_id": "bg", "exposure": 0.1},
                        }
                    ],
                )
            return AIMessage(content="Done.")

    runtime2 = InMemoryReactRuntime(_make_reference_doc())
    res2 = await run_react_loop(
        session_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        prompt="brighten portrait",
        runtime=runtime2,
        observation=obs_dict,
        model=_InspectingMultimodalModel(),  # type: ignore[arg-type]
    )
    assert res2.stop_reason == "completed"
    assert seen_image_flags == [True, False]
