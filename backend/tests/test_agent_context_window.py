"""Unit tests for follow-up reference resolution and edit evidence collection."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, cast
import uuid

import pytest

from app.agent.context_window import (
    MAX_REFERENCE_CANDIDATES,
    EditCandidate,
    ReferenceBlock,
    ReferenceResolution,
    apply_reference_layers,
    apply_reference_target,
    collect_edit_candidates,
    format_reference_context,
    reference_question,
    resolve_layer_mentions,
    resolve_reference,
)
from app.agent.graph import PlanGraphState, plan_node, validate_node
from app.models.agent_message import AgentMessage
from app.models.plan import ExecutionPlan
from app.schemas.layer_doc import LayerDocument, LayerNode
from app.tools.defs import register_all_tools


def setup_function() -> None:
    """Ensure all tools are registered before each test."""
    register_all_tools()


def _make_doc(
    *, person_locked: bool = False, duplicate_name: bool = False
) -> LayerDocument:
    """Create a document with base, person, and background layers.

    Returns:
        LayerDocument with an active background layer.
    """
    layers = [
        LayerNode(id="base", name="Base", role="base"),
        LayerNode(
            id="person",
            name="人物",
            role="subject",
            locked=person_locked,
        ),
        LayerNode(id="bg", name="背景", role="background"),
    ]
    layers[1].adjustments.exposure = 0.2
    if duplicate_name:
        layers.insert(
            1,
            LayerNode(id="person_copy", name="人物", role="subject"),
        )
    return LayerDocument(
        canvas_width=100,
        canvas_height=100,
        active_layer_id="bg",
        layers=layers,
    )


def _candidate(layer_id: str = "person", revision_number: int = 1) -> EditCandidate:
    """Create one committed ReAct edit candidate.

    Returns:
        Candidate pointing at `layer_id`.
    """
    return EditCandidate(
        layer_id=layer_id,
        tool_name="adjust_color",
        revision_id=uuid.uuid4(),
        revision_number=revision_number,
        source="react",
    )


def _message(
    *,
    meta: dict[str, Any] | None = None,
    plan_id: uuid.UUID | None = None,
    revision_id: uuid.UUID | None = None,
    created_at: datetime | None = None,
) -> AgentMessage:
    """Create an assistant message row for candidate collection tests.

    Returns:
        Persisted-shape AgentMessage instance.
    """
    return AgentMessage(
        id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        role="assistant",
        content="done",
        plan_id=plan_id,
        revision_id=revision_id,
        meta=meta or {},
        created_at=created_at or datetime.now(UTC),
    )


def _plan(
    *,
    session_id: uuid.UUID,
    status: str,
    layer_id: str,
    step_status: str = "succeeded",
    completed_revision_id: uuid.UUID | None = None,
) -> ExecutionPlan:
    """Create an execution plan row with one layer edit step.

    Returns:
        ExecutionPlan instance.
    """
    return ExecutionPlan(
        id=uuid.uuid4(),
        session_id=session_id,
        base_revision_id=None,
        user_prompt="edit",
        status=status,
        verify_status="none",
        verify_round=0,
        completed_revision_id=completed_revision_id,
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "adjust_color",
                "input_params": {"layer_id": layer_id, "exposure": 0.2},
                "depends_on": [],
                "status": step_status,
            }
        ],
        created_at=datetime.now(UTC),
    )


def test_pronoun_targets_committed_edit_not_active_layer() -> None:
    """A follow-up pronoun resolves to the edited layer, not the active one."""
    doc = _make_doc()

    resolution = resolve_reference(
        "再把它调亮一点",
        doc,
        [_candidate()],
        include_selection=True,
        active_mask_id=None,
    )

    assert resolution is not None
    assert resolution.blocked is None
    assert resolution.target_layer_id == "person"
    context = format_reference_context(doc, resolution)
    assert context is not None
    assert "reference target: person=人物(subject)" in context
    assert "exposure:+0.20" in context
    assert "use layer_id=person" in context


def test_explicit_name_and_role_resolve_from_current_document() -> None:
    """Layer names and known roles resolve without prior edit evidence."""
    doc = _make_doc()

    by_name = resolve_reference(
        "把人物调亮一点",
        doc,
        [],
        include_selection=True,
        active_mask_id=None,
    )
    by_role = resolve_reference(
        "把背景调亮一点",
        doc,
        [],
        include_selection=True,
        active_mask_id=None,
    )

    assert by_name is not None
    assert by_name.target_layer_id == "person"
    assert by_role is not None
    assert by_role.target_layer_id == "bg"


def test_background_operation_is_not_a_layer_reference() -> None:
    """Background removal and replacement keep their existing routing."""
    doc = _make_doc()

    assert (
        resolve_reference(
            "去掉背景",
            doc,
            [],
            include_selection=True,
            active_mask_id=None,
        )
        is None
    )
    assert (
        resolve_reference(
            "优化背景并换成海边",
            doc,
            [],
            include_selection=True,
            active_mask_id=None,
        )
        is None
    )


def test_same_name_layers_are_ambiguous() -> None:
    """Two layers sharing a name require an explicit choice."""
    doc = _make_doc(duplicate_name=True)

    resolution = resolve_reference(
        "把人物调亮一点",
        doc,
        [],
        include_selection=True,
        active_mask_id=None,
    )

    assert resolution is not None
    assert resolution.blocked == "ambiguous"
    text, options = reference_question("把人物调亮一点", resolution, doc)
    assert "多个图层" in text
    assert len(options) <= 3


def test_compound_explicit_targets_keep_normal_path() -> None:
    """Prompts naming several layers are compound, not reference ambiguities."""
    doc = _make_doc()

    for prompt in (
        "把背景虚化，人物保持清晰",  # ruff: ignore[ambiguous-unicode-character-string]
        "人物调亮，背景调暗",  # ruff: ignore[ambiguous-unicode-character-string]
        "把人物移到背景上方",
    ):
        assert (
            resolve_reference(
                prompt, doc, [], include_selection=True, active_mask_id=None
            )
            is None
        )


def test_english_role_keywords_match_whole_words_only() -> None:
    """English role keywords do not match inside longer words."""
    doc = LayerDocument(
        canvas_width=100,
        canvas_height=100,
        layers=[
            LayerNode(id="person", name="Subject", role="subject"),
            LayerNode(id="title", name="Caption", role="text", kind="text"),
        ],
    )

    for prompt in (
        "add some texture to the photo",
        "make the image more personal",
    ):
        assert (
            resolve_reference(
                prompt, doc, [], include_selection=True, active_mask_id=None
            )
            is None
        )


def test_plural_pronoun_keeps_normal_path() -> None:
    """Plural '它们' does not resolve to a single recently edited layer."""
    doc = _make_doc()

    assert (
        resolve_reference(
            "让它们都亮一点",
            doc,
            [_candidate()],
            include_selection=True,
            active_mask_id=None,
        )
        is None
    )


def test_deleted_candidate_layer_requires_a_new_target() -> None:
    """A resolved layer that left the document blocks the edit."""
    doc = LayerDocument(
        canvas_width=100,
        canvas_height=100,
        layers=[LayerNode(id="bg", name="背景", role="background")],
    )

    resolution = resolve_reference(
        "再把它调亮一点",
        doc,
        [_candidate("person")],
        include_selection=True,
        active_mask_id=None,
    )

    assert resolution is not None
    assert resolution.blocked == "missing_layer"


def test_locked_target_blocks_destructive_reference_edit() -> None:
    """Locked layers block delete/reorder requests but allow color edits."""
    doc = _make_doc(person_locked=True)

    destructive = resolve_reference(
        "删除它",
        doc,
        [_candidate()],
        include_selection=True,
        active_mask_id=None,
    )
    color = resolve_reference(
        "把它调亮一点",
        doc,
        [_candidate()],
        include_selection=True,
        active_mask_id=None,
    )

    assert destructive is not None
    assert destructive.blocked == "locked"
    assert color is not None
    assert color.blocked is None
    assert color.target_layer_id == "person"


def test_selection_reference_follows_turn_scope() -> None:
    """Selection references bind only when selection context is enabled."""
    doc = _make_doc()
    mask_id = uuid.uuid4()

    allowed = resolve_reference(
        "刚才那个选区调亮一点",
        doc,
        [],
        include_selection=True,
        active_mask_id=mask_id,
    )
    excluded = resolve_reference(
        "刚才那个选区调亮一点",
        doc,
        [],
        include_selection=False,
        active_mask_id=mask_id,
    )
    cleared = resolve_reference(
        "刚才那个选区调亮一点",
        doc,
        [],
        include_selection=True,
        active_mask_id=None,
    )

    assert allowed is not None
    assert allowed.selection_mask_id == mask_id
    assert excluded is not None
    assert excluded.blocked == "selection_unavailable"
    assert cleared is not None
    assert cleared.blocked == "selection_unavailable"


def test_ordinary_instruction_has_no_reference() -> None:
    """Instructions without a back-reference keep the normal path."""
    doc = _make_doc()

    assert (
        resolve_reference(
            "调亮一点",
            doc,
            [_candidate()],
            include_selection=True,
            active_mask_id=None,
        )
        is None
    )


def test_weak_english_pronoun_without_evidence_keeps_normal_path() -> None:
    """A bare English "it" without prior edits does not force a question."""
    doc = _make_doc()

    assert (
        resolve_reference(
            "make it brighter",
            doc,
            [],
            include_selection=True,
            active_mask_id=None,
        )
        is None
    )


def test_collect_candidates_reads_committed_only_and_caps_window() -> None:
    """Only succeeded committed edits count, capped to the latest eight."""
    now = datetime.now(UTC)
    session_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    messages: list[AgentMessage] = []

    for index in range(10):
        messages.append(
            _message(
                meta={
                    "react_trace": [
                        {
                            "iteration": 1,
                            "tool": "adjust_color",
                            "params_summary": {
                                "layer_id": f"layer_{index}",
                                "exposure": 0.1,
                            },
                            "status": "succeeded",
                            "revision_id": str(uuid.uuid4()),
                            "revision_number": index + 1,
                        }
                    ]
                },
                created_at=now + timedelta(seconds=index),
            )
        )

    messages.append(
        _message(
            meta={
                "react_trace": [
                    {
                        "iteration": 1,
                        "tool": "adjust_color",
                        "params_summary": {"layer_id": "failed_layer"},
                        "status": "failed",
                    },
                    {
                        "iteration": 1,
                        "tool": "scale_layer",
                        "params_summary": {"layer_id": "active_layer"},
                        "status": "succeeded",
                    },
                    {
                        "iteration": 1,
                        "tool": "remove_background",
                        "params_summary": {"layer_id": "handoff_layer"},
                        "status": "handoff",
                    },
                ]
            },
            created_at=now + timedelta(seconds=20),
        )
    )

    pending_plan = _plan(
        session_id=session_id,
        status="pending_confirm",
        layer_id="pending_layer",
        step_status="waiting",
    )
    messages.append(
        _message(
            plan_id=pending_plan.id,
            created_at=now + timedelta(seconds=21),
        )
    )
    completed_plan = _plan(
        session_id=session_id,
        status="completed",
        layer_id="plan_layer",
        completed_revision_id=revision_id,
    )
    messages.append(
        _message(
            plan_id=completed_plan.id,
            revision_id=revision_id,
            created_at=now + timedelta(seconds=22),
        )
    )

    candidates = collect_edit_candidates(
        messages,
        {pending_plan.id: pending_plan, completed_plan.id: completed_plan},
    )

    assert len(candidates) == MAX_REFERENCE_CANDIDATES
    assert candidates[-1].layer_id == "plan_layer"
    assert {candidate.layer_id for candidate in candidates} == {
        *(f"layer_{index}" for index in range(3, 10)),
        "plan_layer",
    }

    pending_only = collect_edit_candidates(
        [messages[-2]], {pending_plan.id: pending_plan}
    )
    assert pending_only == []


def test_apply_reference_target_fills_matches_conflicts_and_skips() -> None:
    """Fill default targets, reject mismatches, and skip non-layer tools."""
    params: dict[str, Any] = {"layer_id": "active_layer", "exposure": 0.2}
    assert apply_reference_target("adjust_color", params, "person") == "filled"
    assert params["layer_id"] == "person"

    matched: dict[str, Any] = {"layer_id": "person"}
    assert apply_reference_target("adjust_color", matched, "person") == "matched"

    conflict: dict[str, Any] = {"layer_id": "bg"}
    assert apply_reference_target("adjust_color", conflict, "person") == "conflict"
    assert conflict["layer_id"] == "bg"

    crop: dict[str, Any] = {"width": 10, "height": 10}
    assert apply_reference_target("crop_canvas", crop, "person") == "not_applicable"


@pytest.mark.parametrize(
    ("blocked", "zh_fragment", "en_fragment"),
    [
        ("no_target", "最近编辑", "recent edit"),
        ("missing_layer", "已不存在", "no longer"),
        ("ambiguous", "多个图层", "More than one"),
        ("selection_unavailable", "选区", "selection"),
    ],
)
def test_reference_question_is_localized(
    blocked: str, zh_fragment: str, en_fragment: str
) -> None:
    """Targeted questions follow the prompt language."""
    doc = _make_doc()
    resolution = ReferenceResolution(blocked=cast("ReferenceBlock", blocked))
    zh_text, _ = reference_question("把它调亮一点", resolution, doc)
    en_text, _ = reference_question("make it brighter", resolution, doc)

    assert zh_fragment in zh_text
    assert en_fragment in en_text


def _mention_doc() -> LayerDocument:
    """Build a canvas with a model, a product, and a hidden style reference.

    Returns:
        LayerDocument containing mention targets.
    """
    return LayerDocument(
        layers=[
            LayerNode(id="person", name="模特", role="subject"),
            LayerNode(id="bag", name="ProductBag", role="object"),
            LayerNode(
                id="style",
                name="StyleRef",
                role="reference",
                visible=False,
            ),
        ]
    )


def test_layer_mentions_resolve_in_prompt_order() -> None:
    """Mentions keep prompt order, dedupe, and ignore repeated references."""
    document = _mention_doc()

    mentions = resolve_layer_mentions(
        "把 @StyleRef 和 @ProductBag 放到 @StyleRef 旁边", document
    )

    assert mentions == ["style", "bag"]


def test_mention_is_a_reference_not_the_edit_target() -> None:
    """`@ProductBag` conditions the edit while the role keyword picks the target."""
    document = _mention_doc()

    resolution = resolve_reference(
        "把 @ProductBag 放到模特手里",
        document,
        [],
        include_selection=True,
        active_mask_id=None,
    )

    assert resolution is not None
    assert resolution.target_layer_id == "person"
    assert resolve_layer_mentions("把 @ProductBag 放到模特手里", document) == ["bag"]


def test_apply_reference_layers_only_updates_capable_tools() -> None:
    """Mention binding is limited to tools declaring reference layers."""
    params: dict[str, Any] = {"prompt": "scene"}
    assert apply_reference_layers("generate_image", params, ["bag", "style"]) is True
    assert params["reference_layer_ids"] == ["bag", "style"]

    merged: dict[str, Any] = {"reference_layer_ids": ["a", "b", "c"]}
    assert apply_reference_layers("replace_background", merged, ["d", "e"]) is True
    assert merged["reference_layer_ids"] == ["a", "b", "c", "d"]

    crop: dict[str, Any] = {"width": 10, "height": 10}
    assert apply_reference_layers("crop_canvas", crop, ["bag"]) is False
    assert "reference_layer_ids" not in crop


@pytest.mark.asyncio
async def test_plan_graph_binds_mentions_and_rejects_unknown_ids() -> None:
    """Plan assembly attaches mentions before validation checks layer ids."""
    state = cast(
        "PlanGraphState",
        {
            "steps": [
                {
                    "step_id": "step_1",
                    "tool_name": "generate_image",
                    "input_params": {"prompt": "scene"},
                }
            ],
            "reference_layer_ids": ["bag"],
            "layer_ids": ["bag"],
        },
    )

    planned = await plan_node(state)
    steps = cast("list[dict[str, Any]]", planned["steps"])
    assert steps[0]["input_params"]["reference_layer_ids"] == ["bag"]

    invalid = validate_node(
        cast(
            "PlanGraphState",
            {
                "steps": planned["steps"],
                "status": "planned",
                "include_selection": True,
                "active_mask_id": None,
                "layer_ids": ["other"],
            },
        )
    )
    assert invalid["status"] == "failed"
