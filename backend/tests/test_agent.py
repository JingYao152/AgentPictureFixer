"""Unit tests for DAG plan validation, cycle detection, and LangGraph workflow."""

from __future__ import annotations

import uuid

import pytest

from app.agent.graph import (
    PlanGraphState,
    PlanInstructionUnrecognizedError,
    decompose_prompt_to_steps,
    plan_graph,
)
from app.agent.planner import PlannerOutcome
from app.agent.validator import PlanValidationError, validate_dag_plan
from app.schemas.plan import DAGStep
from app.tools.defs import register_all_tools


def setup_function() -> None:
    """Ensure tools are registered before tests."""
    register_all_tools()


def test_validate_valid_dag_topological_sort() -> None:
    """Verify valid multi-step DAG is validated and ordered topologically."""
    step1 = DAGStep(
        step_id="step_1",
        tool_name="remove_background",
        input_params={},
        depends_on=[],
    )
    step2 = DAGStep(
        step_id="step_2",
        tool_name="flip_horizontal",
        input_params={},
        depends_on=["step_1"],
    )
    step3 = DAGStep(
        step_id="step_3",
        tool_name="adjust_color",
        input_params={"layer_id": "l1", "exposure": 0.2},
        depends_on=["step_2"],
    )

    # Pass in shuffled order
    shuffled = [step3, step1, step2]
    sorted_steps = validate_dag_plan(shuffled)

    assert [s.step_id for s in sorted_steps] == ["step_1", "step_2", "step_3"]


def test_validate_cyclic_dependency_rejected() -> None:
    """Verify circular dependencies are caught and rejected."""
    step1 = DAGStep(
        step_id="step_a",
        tool_name="flip_horizontal",
        input_params={},
        depends_on=["step_b"],
    )
    step2 = DAGStep(
        step_id="step_b",
        tool_name="flip_vertical",
        input_params={},
        depends_on=["step_a"],
    )

    with pytest.raises(PlanValidationError, match="Cyclic dependency detected"):
        validate_dag_plan([step1, step2])


def test_validate_max_steps_exceeded() -> None:
    """Verify plan with > 8 steps is rejected."""
    steps = [
        DAGStep(
            step_id=f"step_{i}",
            tool_name="flip_horizontal",
            input_params={},
            depends_on=[f"step_{i - 1}"] if i > 0 else [],
        )
        for i in range(9)
    ]

    with pytest.raises(PlanValidationError, match="exceeds maximum limit of 8 steps"):
        validate_dag_plan(steps)


def test_validate_unknown_tool_rejected() -> None:
    """Verify tool not present in ToolRegistry is rejected."""
    step = DAGStep(
        step_id="s1",
        tool_name="teleport_image",
        input_params={},
        depends_on=[],
    )

    with pytest.raises(PlanValidationError, match="not registered in ToolRegistry"):
        validate_dag_plan([step])


def test_validate_self_dependency_rejected() -> None:
    """Verify step depending on itself is rejected."""
    step = DAGStep(
        step_id="s1",
        tool_name="flip_horizontal",
        input_params={},
        depends_on=["s1"],
    )

    with pytest.raises(PlanValidationError, match="cannot depend on itself"):
        validate_dag_plan([step])


def test_decompose_prompt_to_steps() -> None:
    """Verify rule-based prompt decomposition."""
    prompt = "先去背景,然后水平翻转,最后把主体调亮"
    steps = decompose_prompt_to_steps(prompt)

    assert len(steps) == 3
    assert steps[0].tool_name == "remove_background"
    assert steps[1].tool_name == "flip_horizontal"
    assert steps[2].tool_name == "adjust_color"
    assert steps[1].depends_on == ["step_1"]
    assert steps[2].depends_on == ["step_2"]


@pytest.mark.parametrize(
    "prompt",
    ["拆层并识别文字", "拆出文字层", "decompose layers with OCR"],
)
def test_decompose_prompt_enables_text_extraction(prompt: str) -> None:
    """Text wording maps to a decomposition step with OCR enabled."""
    steps = decompose_prompt_to_steps(prompt)

    assert len(steps) == 1
    assert steps[0].tool_name == "decompose_layers"
    assert steps[0].input_params["include_text"] is True


def test_plain_decompose_prompt_disables_text_extraction() -> None:
    """A plain decomposition request keeps OCR off."""
    steps = decompose_prompt_to_steps("拆层")

    assert len(steps) == 1
    assert steps[0].tool_name == "decompose_layers"
    assert steps[0].input_params["include_text"] is False


def test_unrecognized_instruction_fails_closed() -> None:
    """An instruction matching no rule fails instead of generating an image."""
    with pytest.raises(PlanInstructionUnrecognizedError, match="漂亮的网站"):
        decompose_prompt_to_steps("做一个漂亮的网站")


@pytest.mark.asyncio
async def test_langgraph_single_step_auto_execute() -> None:
    """Verify single-step plan transitions directly to running status."""
    init_state: PlanGraphState = {
        "session_id": "test_sess",
        "user_prompt": "水平翻转",
        "base_revision_id": None,
        "plan_id": None,
        "steps": [],
        "status": "initial",
        "error": None,
    }

    final_state = await plan_graph.ainvoke(init_state)
    assert final_state["status"] == "running"
    assert len(final_state["steps"]) == 1
    assert final_state["steps"][0]["tool_name"] == "flip_horizontal"


@pytest.mark.asyncio
async def test_langgraph_multi_step_pending_confirm() -> None:
    """Verify multi-step plan pauses at pending_confirm status for HITL."""
    init_state: PlanGraphState = {
        "session_id": "test_sess",
        "user_prompt": "去背景并且水平翻转",
        "base_revision_id": None,
        "plan_id": None,
        "steps": [],
        "status": "initial",
        "error": None,
    }

    final_state = await plan_graph.ainvoke(init_state)
    assert final_state["status"] == "pending_confirm"
    assert len(final_state["steps"]) == 2
    assert final_state["error"] is None


@pytest.mark.asyncio
async def test_langgraph_uses_llm_steps_when_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LLM tool calls become an assembled, validated and waiting DAG."""

    def fake_planner(
        _goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        return PlannerOutcome(
            mode="plan",
            steps=[
                {"tool": "remove_background", "params": {}},
                {"tool": "flip_horizontal", "params": {}},
            ],
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", fake_planner)
    init_state: PlanGraphState = {
        "session_id": "test_sess",
        "user_prompt": "去掉背景然后翻转",
        "base_revision_id": None,
        "plan_id": None,
        "steps": [],
        "status": "initial",
        "error": None,
        "use_llm": True,
        "canvas_context": "canvas 1080x1080",
    }

    final_state = await plan_graph.ainvoke(init_state)

    assert final_state["status"] == "pending_confirm"
    assert final_state["outcome_mode"] == "plan"
    assert [step["tool_name"] for step in final_state["steps"]] == [
        "remove_background",
        "flip_horizontal",
    ]
    assert final_state["steps"][1]["depends_on"] == ["step_1"]
    assert all(step["status"] == "waiting" for step in final_state["steps"])


@pytest.mark.asyncio
async def test_langgraph_keeps_the_planner_erase_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The user's removal target survives planner assembly into the step."""

    def fake_planner(
        _goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        return PlannerOutcome(
            mode="plan",
            steps=[
                {
                    "tool": "erase_selection",
                    "params": {
                        "layer_id": "layer_1",
                        "prompt": "去掉左侧绿衣女士",
                    },
                }
            ],
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", fake_planner)
    init_state: PlanGraphState = {
        "session_id": "test_sess",
        "user_prompt": "去掉左侧绿衣女士",
        "base_revision_id": None,
        "plan_id": None,
        "steps": [],
        "status": "initial",
        "error": None,
        "use_llm": True,
        "canvas_context": "canvas 1080x1080",
        "active_mask_id": str(uuid.uuid4()),
    }

    final_state = await plan_graph.ainvoke(init_state)

    assert final_state["status"] == "running"
    assert final_state["steps"][0]["tool_name"] == "erase_selection"
    assert final_state["steps"][0]["input_params"]["prompt"] == "去掉左侧绿衣女士"


@pytest.mark.asyncio
async def test_langgraph_falls_back_when_llm_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unavailable planner falls back to deterministic keyword steps."""

    def unavailable_planner(
        _goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        return PlannerOutcome(mode="unavailable")

    monkeypatch.setattr("app.agent.graph.plan_with_llm", unavailable_planner)
    init_state: PlanGraphState = {
        "session_id": "test_sess",
        "user_prompt": "水平翻转",
        "base_revision_id": None,
        "plan_id": None,
        "steps": [],
        "status": "initial",
        "error": None,
        "use_llm": True,
        "canvas_context": "",
    }

    final_state = await plan_graph.ainvoke(init_state)

    assert final_state["status"] == "running"
    assert [step["tool_name"] for step in final_state["steps"]] == ["flip_horizontal"]


@pytest.mark.asyncio
async def test_langgraph_reply_skips_deterministic_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A conversational reply must not trigger deterministic keyword fallback."""

    def reply_planner(
        _goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        return PlannerOutcome(
            mode="reply",
            reply_text="Try raising shadows slightly instead of exposure.",
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", reply_planner)
    init_state: PlanGraphState = {
        "session_id": "test_sess",
        "user_prompt": "为什么调亮后还是偏暗?",
        "base_revision_id": None,
        "plan_id": None,
        "steps": [],
        "status": "initial",
        "error": None,
        "use_llm": True,
        "canvas_context": "canvas 1080x1080",
    }

    final_state = await plan_graph.ainvoke(init_state)

    assert final_state["status"] == "reply"
    assert final_state["outcome_mode"] == "reply"
    assert final_state["steps"] == []
    assert (
        final_state["reply_text"] == "Try raising shadows slightly instead of exposure."
    )
    assert final_state["error"] is None


@pytest.mark.asyncio
async def test_langgraph_unsupported_skips_deterministic_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unsupported outcome routes to END without creating steps."""

    def unsupported_planner(
        _goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        return PlannerOutcome(
            mode="unsupported",
            reply_text="I can only help with photo editing.",
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", unsupported_planner)
    init_state: PlanGraphState = {
        "session_id": "test_sess",
        "user_prompt": "帮我写一首诗",
        "base_revision_id": None,
        "plan_id": None,
        "steps": [],
        "status": "initial",
        "error": None,
        "use_llm": True,
        "canvas_context": "canvas 1080x1080",
    }

    final_state = await plan_graph.ainvoke(init_state)

    assert final_state["status"] == "unsupported"
    assert final_state["outcome_mode"] == "unsupported"
    assert final_state["steps"] == []
    assert final_state["reply_text"] == "I can only help with photo editing."


@pytest.mark.asyncio
async def test_langgraph_forwards_history_to_planner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Conversation history in PlanGraphState is forwarded to plan_with_llm."""
    seen_history: list[object] = []

    def capturing_planner(
        _goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        seen_history.append(history)
        return PlannerOutcome(
            mode="plan",
            steps=[{"tool": "flip_horizontal", "params": {}}],
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", capturing_planner)
    history = [{"role": "user", "content": "make it warmer"}]
    init_state: PlanGraphState = {
        "session_id": "test_sess",
        "user_prompt": "水平翻转",
        "base_revision_id": None,
        "plan_id": None,
        "steps": [],
        "status": "initial",
        "error": None,
        "use_llm": True,
        "canvas_context": "canvas 1080x1080",
        "history": history,
    }

    final_state = await plan_graph.ainvoke(init_state)

    assert final_state["status"] == "running"
    assert seen_history == [history]
