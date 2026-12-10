"""Unit and integration tests for the post-execution agent verification loop."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import json
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

from langchain_core.messages import AIMessage, HumanMessage
import pytest

from app.core.config import settings
from app.models.agent_message import AgentMessage
from app.models.plan import ExecutionPlan
from app.models.revision import Revision
from app.models.session import EditSession
from app.schemas.layer_doc import (
    ColorAdjustments,
    LayerDocument,
    LayerNode,
    Transform2D,
)
from app.schemas.verify import (
    SYNC_REFINE_WHITELIST,
    VerifyAutoFixStep,
    VerifyVerdict,
)
from app.schemas.vision_observe import (
    CanvasObservation,
    ImageDiagnostics,
    TextLayoutIssue,
)
from app.services import verify_svc


class _FakeVerifyDB:
    """In-memory AsyncSession stand-in for verification loop tests."""

    def __init__(
        self,
        session: EditSession,
        plan: ExecutionPlan,
        revisions: list[Revision] | None = None,
        messages: list[AgentMessage] | None = None,
    ) -> None:
        self.session = session
        self.plan = plan
        self.revisions = {rev.id: rev for rev in (revisions or [])}
        self.messages = {msg.id: msg for msg in (messages or [])}
        self.events: list[str] = []
        self.locked = False

    def __call__(self) -> _FakeVerifyDB:
        return self

    async def __aenter__(self) -> _FakeVerifyDB:
        return self

    async def __aexit__(self, *_args: object) -> None:
        self.locked = False

    async def get(
        self, entity: type[object], pk: object, **kwargs: object
    ) -> object | None:
        await asyncio.sleep(0)
        if kwargs.get("with_for_update"):
            self.locked = True
        if entity is EditSession and pk == self.session.id:
            return self.session
        if entity is ExecutionPlan and pk == self.plan.id:
            return self.plan
        if entity is Revision and isinstance(pk, uuid.UUID):
            return self.revisions.get(pk)
        if entity is AgentMessage and isinstance(pk, uuid.UUID):
            return self.messages.get(pk)
        return None

    def add(self, obj: object) -> None:
        if isinstance(obj, Revision):
            self.revisions[obj.id] = obj
            self.events.append("add_revision")
        elif isinstance(obj, AgentMessage):
            self.messages[obj.id] = obj
            self.events.append(f"add_message:{obj.role}")

    async def flush(self) -> None:
        await asyncio.sleep(0)

    async def commit(self) -> None:
        await asyncio.sleep(0)
        self.locked = False
        self.events.append("commit")

    async def rollback(self) -> None:
        await asyncio.sleep(0)
        self.locked = False
        self.events.append("rollback")

    async def refresh(self, _obj: object) -> None:
        await asyncio.sleep(0)

    async def execute(self, stmt: object) -> MagicMock:
        await asyncio.sleep(0)
        sql = str(stmt)
        result = MagicMock()
        if "FROM execution_plans" in sql:
            if getattr(stmt, "_for_update_arg", None) is not None:
                self.locked = True
            params = cast("Any", stmt).compile().params
            target_id = params.get("id_1")
            matched = self.plan if target_id in (None, self.plan.id) else None
            result.scalar_one_or_none.return_value = matched
            return result
        if "FROM agent_messages" in sql:
            ordered = sorted(
                self.messages.values(),
                key=lambda msg: msg.created_at,
                reverse=True,
            )
            timestamps = [msg.created_at for msg in ordered]
            result.scalar_one_or_none.return_value = (
                timestamps[0] if timestamps else None
            )
            result.scalars.return_value.all.return_value = timestamps
            return result
        result.scalar_one_or_none.return_value = None
        result.scalars.return_value.all.return_value = []
        return result


def _make_diag(
    *,
    highlight_clip_pct: float = 1.0,
    shadow_clip_pct: float = 2.0,
    text_issues: list[TextLayoutIssue] | None = None,
) -> ImageDiagnostics:
    """Build a deterministic ImageDiagnostics fixture.

    Returns:
        Populated ImageDiagnostics instance.
    """
    return ImageDiagnostics(
        mean_luma=0.45,
        luma_std=0.2,
        highlight_clip_pct=highlight_clip_pct,
        shadow_clip_pct=shadow_clip_pct,
        channel_means=(0.45, 0.45, 0.45),
        sharpness_score=0.15,
        text_layout_issues=text_issues or [],
    )


def _make_verify_fixture(
    *,
    verify_round: int = 0,
    plan_status: str = "completed",
    user_prompt: str = "把标题调清晰一点",
    dag_steps: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a session, before/after revisions, plan, and fake DB for verify tests.

    Returns:
        Dictionary containing session, revisions, plan, db, and redis mock.
    """
    now = datetime.now(UTC)
    session_id = uuid.uuid4()
    user_id = uuid.uuid4()
    before_doc = LayerDocument(
        canvas_width=800,
        canvas_height=600,
        active_layer_id="layer_text",
        layers=[
            LayerNode(
                id="layer_bg",
                name="Background",
                kind="raster",
                role="base",
                z_index=0,
            ),
            LayerNode(
                id="layer_text",
                name="Title",
                kind="text",
                role="text",
                text_content="Summer Sale",
                font_size=36,
                font_color="#E0E0E0",
                transform=Transform2D(x=760.0, y=40.0),
                adjustments=ColorAdjustments(exposure=0.1),
                opacity=0.9,
                z_index=1,
            ),
        ],
    )
    after_doc = before_doc.model_copy(deep=True)
    rev0 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=0,
        parent_revision_id=None,
        document=before_doc.model_dump(mode="json"),
        action_summary="Init",
        created_at=now,
    )
    rev1 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=1,
        parent_revision_id=rev0.id,
        document=after_doc.model_dump(mode="json"),
        action_summary="Add title",
        created_at=now + timedelta(seconds=1),
    )
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Verify Session",
        current_revision_id=rev1.id,
        created_at=now,
        updated_at=now,
    )
    plan = ExecutionPlan(
        id=uuid.uuid4(),
        session_id=session_id,
        base_revision_id=rev0.id,
        started_revision_id=rev0.id,
        completed_revision_id=rev1.id,
        user_prompt=user_prompt,
        status=plan_status,
        verify_status="pending",
        verify_round=verify_round,
        dag_steps=dag_steps
        or [
            {
                "step_id": "step_1",
                "tool_name": "update_text_layer",
                "input_params": {"layer_id": "layer_text", "font_color": "#E0E0E0"},
                "depends_on": [],
                "status": "succeeded",
            }
        ],
        created_at=now,
    )
    assistant_msg = AgentMessage(
        id=uuid.uuid4(),
        session_id=session_id,
        role="assistant",
        content="Applied edit.",
        plan_id=plan.id,
        revision_id=rev1.id,
        meta={"mode": "plan"},
        created_at=now + timedelta(seconds=2),
    )
    db = _FakeVerifyDB(session, plan, [rev0, rev1], [assistant_msg])
    redis = AsyncMock()
    return {
        "session": session,
        "rev0": rev0,
        "rev1": rev1,
        "plan": plan,
        "assistant_msg": assistant_msg,
        "db": db,
        "redis": redis,
    }


def test_level1_diagnostics_detects_new_issues_and_simulated_steps() -> None:
    """Level 1 flags new overflow, low contrast < 2.5, clipping, and simulated."""
    before = _make_diag(
        highlight_clip_pct=16.0,
        shadow_clip_pct=22.0,
        text_issues=[
            TextLayoutIssue(
                layer_id="t_existing_oob",
                layer_name="Old OOB",
                issue_type="out_of_bounds",
                detail="Already outside",
            ),
            TextLayoutIssue(
                layer_id="t_improved_contrast",
                layer_name="Improved",
                issue_type="low_contrast",
                contrast_ratio=1.6,
                detail="Low",
            ),
            TextLayoutIssue(
                layer_id="t_worsened_contrast",
                layer_name="Worsened",
                issue_type="low_contrast",
                contrast_ratio=2.1,
                detail="Low",
            ),
        ],
    )
    after = _make_diag(
        highlight_clip_pct=24.5,
        shadow_clip_pct=21.0,  # improved from 22.0 -> should NOT flag
        text_issues=[
            TextLayoutIssue(
                layer_id="t_existing_oob",
                layer_name="Old OOB",
                issue_type="out_of_bounds",
                detail="Already outside",
            ),
            TextLayoutIssue(
                layer_id="t_new_oob",
                layer_name="New OOB",
                issue_type="out_of_bounds",
                detail="Extends past right edge",
            ),
            TextLayoutIssue(
                layer_id="t_improved_contrast",
                layer_name="Improved",
                issue_type="low_contrast",
                contrast_ratio=2.2,
                detail="Better than 1.6",
            ),
            TextLayoutIssue(
                layer_id="t_worsened_contrast",
                layer_name="Worsened",
                issue_type="low_contrast",
                contrast_ratio=1.4,
                detail="Worse than 2.1",
            ),
            TextLayoutIssue(
                layer_id="t_new_low",
                layer_name="New Low",
                issue_type="low_contrast",
                contrast_ratio=1.9,
                detail="Below 2.5",
            ),
        ],
    )
    steps = [
        {"step_id": "step_1", "tool_name": "decompose_layers", "simulated": True},
        {"step_id": "step_2", "tool_name": "adjust_color", "simulated": False},
    ]

    findings = verify_svc.evaluate_level1_diagnostics(before, after, steps)
    joined = "\n".join(findings)

    assert "t_new_oob" in joined
    assert "t_existing_oob" not in joined
    assert "t_worsened_contrast" in joined
    assert "t_new_low" in joined
    assert "t_improved_contrast" not in joined
    assert "Highlight clipping worsened to 24.5%" in joined
    assert "Shadow clipping" not in joined
    assert "simulated=True" in joined

    # When before_diag is None, shadow clipping > 20% is also flagged.
    no_before = verify_svc.evaluate_level1_diagnostics(
        None,
        _make_diag(highlight_clip_pct=18.0, shadow_clip_pct=25.0),
        [],
    )
    assert any("Highlight clipping" in item for item in no_before)
    assert any("Shadow clipping" in item for item in no_before)


@pytest.mark.asyncio
async def test_level2_vlm_structured_json_and_multimodal_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Level 2 supports structured output, plain JSON, and multimodal fallback."""
    monkeypatch.setattr(settings, "planner_vision_enabled", False)
    assert verify_svc.get_verify_vlm() is None

    monkeypatch.setattr(settings, "planner_vision_enabled", True)
    monkeypatch.setattr(settings, "vlm_model", "verify-vlm")
    assert verify_svc.get_verify_vlm() is not None

    before_obs = CanvasObservation(
        thumbnail_b64="QkVGT1JF",
        mime_type="image/jpeg",
        width=400,
        height=300,
        diagnostics=_make_diag(),
    )
    after_obs = CanvasObservation(
        thumbnail_b64="QUZURVI=",
        mime_type="image/jpeg",
        width=400,
        height=300,
        diagnostics=_make_diag(highlight_clip_pct=19.0),
    )
    doc = LayerDocument(
        canvas_width=400,
        canvas_height=300,
        layers=[
            LayerNode(
                id="layer_t",
                name="Title",
                kind="text",
                role="text",
                text_content="Sale",
                font_size=32,
                font_color="#FFFFFF",
                transform=Transform2D(x=10.0, y=20.0),
                adjustments=ColorAdjustments(exposure=0.2),
                opacity=0.8,
            )
        ],
    )

    # 1. Structured output path
    captured_structured: list[list[Any]] = []

    class StructuredRunner:
        def invoke(self, messages: list[Any]) -> VerifyVerdict:
            captured_structured.append(messages)
            return VerifyVerdict(
                verdict="pass",
                summary="画面清晰自然。",
                issues=[],
                auto_fix_steps=[],
                suggested_actions=[],
            )

    class StructuredVLM:
        def with_structured_output(self, _schema: object) -> StructuredRunner:
            return StructuredRunner()

    monkeypatch.setattr(verify_svc, "get_verify_vlm", lambda: StructuredVLM())
    verdict1 = await verify_svc.evaluate_with_vlm(
        user_prompt="加标题",
        before_obs=before_obs,
        after_obs=after_obs,
        level1_issues=["Highlight clipping worsened to 19.0% (> 15%)"],
        after_doc=doc,
        before_doc=doc,
    )
    assert verdict1 is not None
    assert verdict1.verdict == "pass"
    human_msg = captured_structured[0][1]
    assert isinstance(human_msg, HumanMessage)
    assert isinstance(human_msg.content, list)
    blocks = cast("list[dict[str, Any]]", human_msg.content)
    assert "layer_t" in blocks[0]["text"]
    assert "font_size" in blocks[0]["text"]
    assert "font_color" in blocks[0]["text"]
    assert "adjustments" in blocks[0]["text"]
    assert "opacity" in blocks[0]["text"]
    assert blocks[1]["image_url"]["url"] == "data:image/jpeg;base64,QkVGT1JF"
    assert blocks[2]["image_url"]["url"] == "data:image/jpeg;base64,QUZURVI="

    # 2. Plain JSON + multimodal gateway fallback path
    attempts: list[list[Any]] = []

    class FallbackPlainVLM:
        def invoke(self, messages: list[Any]) -> AIMessage:
            attempts.append(messages)
            if len(attempts) == 1:
                raise RuntimeError("image_url unsupported")
            return AIMessage(
                content=(
                    "```json\n"
                    '{"verdict": "needs_user_action", '
                    '"summary": "高光略微过曝。", '
                    '"issues": ["高光过曝"], '
                    '"auto_fix_steps": [], '
                    '"suggested_actions": ["降低高光"]}\n'
                    "```"
                )
            )

    monkeypatch.setattr(verify_svc, "get_verify_vlm", lambda: FallbackPlainVLM())
    verdict2 = await verify_svc.evaluate_with_vlm(
        user_prompt="调亮",
        before_obs=before_obs,
        after_obs=after_obs,
        level1_issues=[],
        after_doc=doc,
    )
    assert verdict2 is not None
    assert verdict2.verdict == "needs_user_action"
    assert len(attempts) == 2
    assert isinstance(attempts[0][1].content, list)
    assert isinstance(attempts[1][1].content, str)


@pytest.mark.asyncio
async def test_verify_loop_pass_persists_message_and_sse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pass verdict sets verify_status=passed, verify_round=1, and emits SSE."""
    env = _make_verify_fixture()
    db: _FakeVerifyDB = env["db"]
    plan: ExecutionPlan = env["plan"]
    session: EditSession = env["session"]
    rev1: Revision = env["rev1"]
    redis: AsyncMock = env["redis"]

    observe_calls: list[dict[str, Any]] = []

    async def fake_observe(
        _db: object,
        *,
        revision_id: uuid.UUID | None = None,
        include_selection: bool = True,
        commit_before_render: bool = True,
        **_kwargs: object,
    ) -> CanvasObservation:
        await asyncio.sleep(0)
        assert not db.locked
        observe_calls.append(
            {
                "revision_id": revision_id,
                "include_selection": include_selection,
                "commit_before_render": commit_before_render,
            }
        )
        return CanvasObservation(
            thumbnail_b64="QUZURVI=",
            mime_type="image/jpeg",
            width=400,
            height=300,
            diagnostics=_make_diag(),
        )

    async def fake_eval(**_kwargs: object) -> VerifyVerdict:
        await asyncio.sleep(0)
        assert not db.locked
        return VerifyVerdict(
            verdict="pass",
            summary="画面清晰自然, 排版协调。",
            issues=[],
            auto_fix_steps=[],
            suggested_actions=["微调文字大小"],
        )

    monkeypatch.setattr(verify_svc, "observe_canvas", fake_observe)
    monkeypatch.setattr(verify_svc, "evaluate_with_vlm", fake_eval)

    result = await verify_svc.run_plan_verification(
        cast("Any", db),
        redis,
        session_id=session.id,
        plan_id=plan.id,
    )

    assert result["status"] == "passed"
    assert result["verify_round"] == 1
    assert result["revision_updated"] is False
    assert plan.verify_status == "passed"
    assert plan.verify_round == 1
    assert session.current_revision_id == rev1.id
    assert len(db.revisions) == 2
    assert len(observe_calls) == 2
    assert all(
        call["include_selection"] is False and call["commit_before_render"] is True
        for call in observe_calls
    )

    verify_msgs = [m for m in db.messages.values() if m.role == "verify"]
    assert len(verify_msgs) == 1
    msg = verify_msgs[0]
    assert msg.plan_id == plan.id
    assert msg.revision_id == rev1.id
    assert msg.created_at > env["assistant_msg"].created_at
    assert msg.meta["verify_status"] == "passed"
    assert msg.meta["auto_refined"] is False
    assert msg.meta["suggestions"] == ["微调文字大小"]

    redis.publish.assert_awaited_once()
    channel, raw_payload = redis.publish.await_args.args
    assert channel == f"session:{session.id}:events"
    payload = json.loads(raw_payload)
    assert payload["event_type"] == "agent_message"
    assert payload["revision_updated"] is False
    assert payload["message"]["role"] == "verify"
    assert payload["message"]["id"] == str(msg.id)


@pytest.mark.asyncio
async def test_verify_loop_minor_fix_applies_sync_steps_and_commits_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """minor_fix applies <=2 whitelisted sync steps with Agent auto-refine summary."""
    env = _make_verify_fixture()
    db: _FakeVerifyDB = env["db"]
    plan: ExecutionPlan = env["plan"]
    session: EditSession = env["session"]
    rev1: Revision = env["rev1"]
    redis: AsyncMock = env["redis"]

    monkeypatch.setattr(
        verify_svc,
        "observe_canvas",
        AsyncMock(
            return_value=CanvasObservation(
                thumbnail_b64="QUZURVI=",
                diagnostics=_make_diag(),
            )
        ),
    )
    monkeypatch.setattr(
        verify_svc,
        "evaluate_with_vlm",
        AsyncMock(
            return_value=VerifyVerdict(
                verdict="minor_fix",
                summary="标题略微超出右边界且对比度偏低, 已自动微调。",
                issues=["文字越界", "对比度偏低"],
                auto_fix_steps=[
                    VerifyAutoFixStep(
                        tool_name="move_layer",
                        input_params={"layer_id": "layer_text", "dx": -120, "dy": 0},
                    ),
                    VerifyAutoFixStep(
                        tool_name="update_text_layer",
                        input_params={
                            "layer_id": "layer_text",
                            "font_color": "#111111",
                        },
                    ),
                    # Third step must be capped out by MAX_AUTO_FIX_STEPS = 2.
                    VerifyAutoFixStep(
                        tool_name="set_layer_opacity",
                        input_params={"layer_id": "layer_text", "opacity": 0.5},
                    ),
                ],
                suggested_actions=["a", "b", "c", "d"],
            )
        ),
    )

    result = await verify_svc.run_plan_verification(
        cast("Any", db),
        redis,
        session_id=session.id,
        plan_id=plan.id,
    )

    assert result["status"] == "refined"
    assert result["verify_round"] == 1
    assert result["revision_updated"] is True
    assert plan.verify_status == "refined"
    assert plan.verify_round == 1
    assert session.current_revision_id is not None
    assert session.current_revision_id != rev1.id

    new_rev = db.revisions[session.current_revision_id]
    assert new_rev.action_summary == "Agent auto-refine"
    assert new_rev.parent_revision_id == rev1.id
    refined_doc = LayerDocument.model_validate(new_rev.document)
    text_layer = next(lyr for lyr in refined_doc.layers if lyr.id == "layer_text")
    assert text_layer.transform.x == pytest.approx(640.0)
    assert text_layer.font_color == "#111111"
    # Third step was capped out, so opacity stays 0.9.
    assert text_layer.opacity == pytest.approx(0.9)

    verify_msg = next(m for m in db.messages.values() if m.role == "verify")
    assert verify_msg.revision_id == new_rev.id
    assert verify_msg.meta["verify_status"] == "refined"
    assert verify_msg.meta["auto_refined"] is True
    assert len(verify_msg.meta["suggestions"]) == 3

    payload = json.loads(redis.publish.await_args.args[1])
    assert payload["event_type"] == "agent_message"
    assert payload["revision_updated"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_tool", ["inpaint", "generate_image", "decompose_layers"])
async def test_verify_loop_rejects_non_whitelist_async_tool_in_auto_fix(
    monkeypatch: pytest.MonkeyPatch,
    bad_tool: str,
) -> None:
    """Non-whitelist/async tool in auto_fix_steps downgrades to needs_user_action."""
    assert bad_tool not in SYNC_REFINE_WHITELIST
    env = _make_verify_fixture()
    db: _FakeVerifyDB = env["db"]
    plan: ExecutionPlan = env["plan"]
    session: EditSession = env["session"]
    rev1: Revision = env["rev1"]
    redis: AsyncMock = env["redis"]

    monkeypatch.setattr(
        verify_svc,
        "observe_canvas",
        AsyncMock(
            return_value=CanvasObservation(
                thumbnail_b64="QUZURVI=",
                diagnostics=_make_diag(),
            )
        ),
    )
    monkeypatch.setattr(
        verify_svc,
        "evaluate_with_vlm",
        AsyncMock(
            return_value=VerifyVerdict(
                verdict="minor_fix",
                summary="需要局部重绘修复边缘。",
                issues=["边缘瑕疵"],
                auto_fix_steps=[
                    VerifyAutoFixStep(
                        tool_name="adjust_color",
                        input_params={"layer_id": "layer_bg", "exposure": 0.1},
                    ),
                    VerifyAutoFixStep(
                        tool_name=bad_tool,
                        input_params={"prompt": "fix edge"},
                    ),
                ],
                suggested_actions=[],
            )
        ),
    )

    result = await verify_svc.run_plan_verification(
        cast("Any", db),
        redis,
        session_id=session.id,
        plan_id=plan.id,
    )

    assert result["status"] == "needs_user_action"
    assert result["revision_updated"] is False
    assert plan.verify_status == "needs_user_action"
    assert plan.verify_round == 1
    assert session.current_revision_id == rev1.id
    assert len(db.revisions) == 2

    verify_msg = next(m for m in db.messages.values() if m.role == "verify")
    assert verify_msg.meta["verify_status"] == "needs_user_action"
    assert verify_msg.meta["auto_refined"] is False
    assert "已自动微调" not in verify_msg.content
    assert 1 <= len(verify_msg.meta["suggestions"]) <= 3

    payload = json.loads(redis.publish.await_args.args[1])
    assert payload["event_type"] == "agent_message"
    assert payload["revision_updated"] is False


@pytest.mark.asyncio
async def test_verify_loop_single_round_cap_skips_second_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Plans with verify_round >= 1 do not re-run verification."""
    env = _make_verify_fixture(verify_round=1)
    db: _FakeVerifyDB = env["db"]
    plan: ExecutionPlan = env["plan"]
    session: EditSession = env["session"]
    redis: AsyncMock = env["redis"]

    observe_spy = AsyncMock()
    vlm_spy = AsyncMock()
    monkeypatch.setattr(verify_svc, "observe_canvas", observe_spy)
    monkeypatch.setattr(verify_svc, "evaluate_with_vlm", vlm_spy)

    result = await verify_svc.run_plan_verification(
        cast("Any", db),
        redis,
        session_id=session.id,
        plan_id=plan.id,
    )

    assert result["status"] == "skipped"
    observe_spy.assert_not_awaited()
    vlm_spy.assert_not_awaited()
    redis.publish.assert_not_awaited()
    assert not any(m.role == "verify" for m in db.messages.values())


@pytest.mark.asyncio
async def test_verify_loop_optimistic_concurrency_guard_aborts_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent user edit aborts minor_fix write and emits suggestion message."""
    env = _make_verify_fixture()
    db: _FakeVerifyDB = env["db"]
    plan: ExecutionPlan = env["plan"]
    session: EditSession = env["session"]
    rev1: Revision = env["rev1"]
    redis: AsyncMock = env["redis"]

    # Simulate user manually editing the canvas after plan completion.
    rev2 = Revision(
        id=uuid.uuid4(),
        session_id=session.id,
        revision_number=2,
        parent_revision_id=rev1.id,
        document=rev1.document,
        action_summary="Manual user edit",
        created_at=datetime.now(UTC),
    )
    db.revisions[rev2.id] = rev2
    session.current_revision_id = rev2.id
    assert plan.completed_revision_id == rev1.id

    monkeypatch.setattr(
        verify_svc,
        "observe_canvas",
        AsyncMock(
            return_value=CanvasObservation(
                thumbnail_b64="QUZURVI=",
                diagnostics=_make_diag(),
            )
        ),
    )
    monkeypatch.setattr(
        verify_svc,
        "evaluate_with_vlm",
        AsyncMock(
            return_value=VerifyVerdict(
                verdict="minor_fix",
                summary="文字位置偏右。",
                issues=["文字越界"],
                auto_fix_steps=[
                    VerifyAutoFixStep(
                        tool_name="move_layer",
                        input_params={"layer_id": "layer_text", "dx": -80, "dy": 0},
                    )
                ],
                suggested_actions=["把文字往左移动一点"],
            )
        ),
    )

    result = await verify_svc.run_plan_verification(
        cast("Any", db),
        redis,
        session_id=session.id,
        plan_id=plan.id,
    )

    assert result["status"] == "needs_user_action"
    assert result["revision_updated"] is False
    assert session.current_revision_id == rev2.id
    assert len(db.revisions) == 3
    assert plan.verify_status == "needs_user_action"
    assert plan.verify_round == 1

    verify_msg = next(m for m in db.messages.values() if m.role == "verify")
    assert verify_msg.revision_id == rev2.id
    assert verify_msg.meta["auto_refined"] is False
    assert verify_msg.meta["verify_status"] == "needs_user_action"
    assert "已跳过自动微调" in verify_msg.content
    assert verify_msg.meta["suggestions"] == ["把文字往左移动一点"]

    payload = json.loads(redis.publish.await_args.args[1])
    assert payload["event_type"] == "agent_message"
    assert payload["revision_updated"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exc",
    [TimeoutError("VLM timed out"), RuntimeError("VLM gateway error")],
)
async def test_verify_loop_vlm_failure_isolated_as_skipped(
    monkeypatch: pytest.MonkeyPatch,
    exc: Exception,
) -> None:
    """VLM timeout or error sets verify_status=skipped and keeps plan completed."""
    env = _make_verify_fixture()
    db: _FakeVerifyDB = env["db"]
    plan: ExecutionPlan = env["plan"]
    session: EditSession = env["session"]
    redis: AsyncMock = env["redis"]

    monkeypatch.setattr(
        verify_svc,
        "observe_canvas",
        AsyncMock(
            return_value=CanvasObservation(
                thumbnail_b64="QUZURVI=",
                diagnostics=_make_diag(),
            )
        ),
    )
    monkeypatch.setattr(
        verify_svc,
        "evaluate_with_vlm",
        AsyncMock(side_effect=exc),
    )

    result = await verify_svc.run_plan_verification(
        cast("Any", db),
        redis,
        session_id=session.id,
        plan_id=plan.id,
    )

    assert result["status"] == "skipped"
    assert plan.verify_status == "skipped"
    assert plan.status == "completed"
    assert plan.verify_round == 0
    assert not any(m.role == "verify" for m in db.messages.values())
    redis.publish.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("revision_updated", [True, False])
async def test_verify_sse_event_generator_forwards_agent_message(
    revision_updated: bool,
) -> None:
    """session_event_generator forwards agent_message events from Redis Pub/Sub."""
    from app.api.events import session_event_generator

    session_id = uuid.uuid4()
    envelope = {
        "event_type": "agent_message",
        "session_id": str(session_id),
        "message": {
            "id": str(uuid.uuid4()),
            "session_id": str(session_id),
            "role": "verify",
            "content": "Visual check passed.",
            "plan_id": str(uuid.uuid4()),
            "revision_id": str(uuid.uuid4()),
            "meta": {"verify_status": "refined" if revision_updated else "passed"},
            "created_at": datetime.now(UTC).isoformat(),
            "plan": None,
        },
        "revision_updated": revision_updated,
    }

    mock_db = AsyncMock()
    runs_result = MagicMock()
    runs_result.scalars.return_value.all.return_value = []
    mock_db.execute.return_value = runs_result

    mock_pubsub = AsyncMock()
    mock_pubsub.get_message.side_effect = [
        {"type": "message", "data": json.dumps(envelope)},
        None,
    ]
    mock_redis = MagicMock()
    mock_redis.pubsub.return_value = mock_pubsub

    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=mock_db)
    factory.return_value.__aexit__ = AsyncMock(return_value=None)

    with (
        patch("app.api.events.get_redis_client", return_value=mock_redis),
        patch("app.api.events.async_session_factory", factory),
    ):
        gen = session_event_generator(session_id)
        chunk = await anext(gen)
        assert chunk.startswith("event: agent_message\n")
        data_line = next(
            line for line in chunk.splitlines() if line.startswith("data: ")
        )
        parsed = json.loads(data_line.removeprefix("data: "))
        assert parsed["event_type"] == "agent_message"
        assert parsed["revision_updated"] is revision_updated
        assert parsed["message"]["role"] == "verify"
        await gen.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_step",
    [
        VerifyAutoFixStep(
            tool_name="adjust_color",
            input_params={"layer_id": "layer_bg", "exposure": 99.0},
        ),
        VerifyAutoFixStep(
            tool_name="move_layer",
            input_params={"layer_id": "missing_layer", "dx": -20, "dy": 0},
        ),
    ],
)
async def test_verify_loop_invalid_params_or_missing_layer_downgrades_cleanly(
    monkeypatch: pytest.MonkeyPatch,
    bad_step: VerifyAutoFixStep,
) -> None:
    """Invalid params or missing target layer downgrades without committing."""
    env = _make_verify_fixture()
    db: _FakeVerifyDB = env["db"]
    plan: ExecutionPlan = env["plan"]
    session: EditSession = env["session"]
    rev1: Revision = env["rev1"]
    redis: AsyncMock = env["redis"]

    monkeypatch.setattr(
        verify_svc,
        "observe_canvas",
        AsyncMock(
            return_value=CanvasObservation(
                thumbnail_b64="QUZURVI=",
                diagnostics=_make_diag(),
            )
        ),
    )
    monkeypatch.setattr(
        verify_svc,
        "evaluate_with_vlm",
        AsyncMock(
            return_value=VerifyVerdict(
                verdict="minor_fix",
                summary="需要微调。",
                issues=["轻微问题"],
                auto_fix_steps=[bad_step],
                suggested_actions=[],
            )
        ),
    )

    result = await verify_svc.run_plan_verification(
        cast("Any", db),
        redis,
        session_id=session.id,
        plan_id=plan.id,
    )

    assert result["status"] == "needs_user_action"
    assert result["revision_updated"] is False
    assert plan.verify_status == "needs_user_action"
    assert plan.verify_round == 1
    assert session.current_revision_id == rev1.id
    assert len(db.revisions) == 2


@pytest.mark.asyncio
async def test_verify_loop_minor_fix_update_text_layer_ignores_explicit_none_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Explicit None fields in update_text_layer do not wipe text_content or fail."""
    env = _make_verify_fixture()
    db: _FakeVerifyDB = env["db"]
    plan: ExecutionPlan = env["plan"]
    session: EditSession = env["session"]
    redis: AsyncMock = env["redis"]

    monkeypatch.setattr(
        verify_svc,
        "observe_canvas",
        AsyncMock(
            return_value=CanvasObservation(
                thumbnail_b64="QUZURVI=",
                diagnostics=_make_diag(),
            )
        ),
    )
    monkeypatch.setattr(
        verify_svc,
        "evaluate_with_vlm",
        AsyncMock(
            return_value=VerifyVerdict(
                verdict="minor_fix",
                summary="已提高文字对比度。",
                issues=["对比度偏低"],
                auto_fix_steps=[
                    VerifyAutoFixStep(
                        tool_name="update_text_layer",
                        input_params={
                            "layer_id": "layer_text",
                            "text": None,
                            "font_family": None,
                            "font_size": None,
                            "font_color": "#111111",
                        },
                    )
                ],
                suggested_actions=[],
            )
        ),
    )

    result = await verify_svc.run_plan_verification(
        cast("Any", db),
        redis,
        session_id=session.id,
        plan_id=plan.id,
    )

    assert result["status"] == "refined"
    assert result["revision_updated"] is True
    assert session.current_revision_id is not None
    refined_doc = LayerDocument.model_validate(
        db.revisions[session.current_revision_id].document
    )
    text_layer = next(lyr for lyr in refined_doc.layers if lyr.id == "layer_text")
    assert text_layer.text_content == "Summer Sale"
    assert text_layer.font_size == 36
    assert text_layer.font_color == "#111111"


@pytest.mark.asyncio
async def test_verify_prompt_braces_and_level1_fallback_sanitizes_internal_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """VERIFY_SYSTEM_PROMPT uses valid JSON braces and Level 1 hides internal IDs."""
    assert "{{" not in verify_svc.VERIFY_SYSTEM_PROMPT
    assert "}}" not in verify_svc.VERIFY_SYSTEM_PROMPT

    env = _make_verify_fixture(
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "decompose_layers",
                "input_params": {},
                "depends_on": [],
                "status": "succeeded",
                "simulated": True,
            }
        ]
    )
    db: _FakeVerifyDB = env["db"]
    plan: ExecutionPlan = env["plan"]
    session: EditSession = env["session"]
    redis: AsyncMock = env["redis"]

    monkeypatch.setattr(settings, "planner_vision_enabled", False)
    monkeypatch.setattr(
        verify_svc,
        "observe_canvas",
        AsyncMock(
            return_value=CanvasObservation(
                thumbnail_b64=None,
                diagnostics=_make_diag(
                    text_issues=[
                        TextLayoutIssue(
                            layer_id="layer_secret_123",
                            layer_name="Title",
                            issue_type="out_of_bounds",
                            detail="Extends outside canvas",
                        )
                    ]
                ),
            )
        ),
    )

    result = await verify_svc.run_plan_verification(
        cast("Any", db),
        redis,
        session_id=session.id,
        plan_id=plan.id,
    )

    assert result["status"] == "needs_user_action"
    verify_msg = next(m for m in db.messages.values() if m.role == "verify")
    assert "layer_secret_123" not in verify_msg.content
    assert "out_of_bounds" not in verify_msg.content
    assert "decompose_layers" not in verify_msg.content
    assert "simulated=True" not in verify_msg.content


@pytest.mark.asyncio
async def test_verify_loop_unexpected_error_marks_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unexpected errors outside VLM call still mark verify_status=skipped."""
    env = _make_verify_fixture()
    db: _FakeVerifyDB = env["db"]
    plan: ExecutionPlan = env["plan"]
    session: EditSession = env["session"]
    redis: AsyncMock = env["redis"]

    monkeypatch.setattr(
        verify_svc.LayerDocument,
        "model_validate",
        MagicMock(side_effect=RuntimeError("corrupt document")),
    )

    result = await verify_svc.run_plan_verification(
        cast("Any", db),
        redis,
        session_id=session.id,
        plan_id=plan.id,
    )

    assert result["status"] == "skipped"
    assert plan.verify_status == "skipped"
    assert plan.status == "completed"


@pytest.mark.asyncio
async def test_verify_structured_output_fallback_cached_and_total_timeout_skips(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Structured output failure is cached per endpoint and total timeout skips."""
    import json
    from types import SimpleNamespace

    verify_svc.clear_structured_output_cache()
    structured_attempts = 0
    plain_attempts = 0

    class _NoStructuredVLM:
        model_name = "custom-vlm-no-so"

        def with_structured_output(self, _schema: object) -> object:
            class _FailingRunnable:
                async def ainvoke(self, _msgs: list[Any]) -> object:
                    nonlocal structured_attempts
                    await asyncio.sleep(0)
                    structured_attempts += 1
                    raise RuntimeError("structured output unsupported")

            return _FailingRunnable()

        async def ainvoke(self, _msgs: list[Any]) -> object:
            nonlocal plain_attempts
            await asyncio.sleep(0)
            plain_attempts += 1
            return SimpleNamespace(
                content=json.dumps({"verdict": "pass", "summary": "Looks good"})
            )

    try:
        v1 = await verify_svc._call_vlm_once(_NoStructuredVLM(), [])
        v2 = await verify_svc._call_vlm_once(_NoStructuredVLM(), [])
    finally:
        verify_svc.clear_structured_output_cache()

    assert v1.verdict == "pass"
    assert v2.verdict == "pass"
    assert structured_attempts == 1
    assert plain_attempts == 2

    env = _make_verify_fixture()
    db: _FakeVerifyDB = env["db"]
    plan: ExecutionPlan = env["plan"]
    session: EditSession = env["session"]
    redis: AsyncMock = env["redis"]

    async def _slow_observe(*_args: object, **_kwargs: object) -> CanvasObservation:
        await asyncio.sleep(0.5)
        return CanvasObservation()

    monkeypatch.setattr(verify_svc, "observe_canvas", _slow_observe)
    monkeypatch.setattr(verify_svc, "get_verify_timeout_seconds", lambda: 0.05)

    timeout_res = await verify_svc.run_plan_verification(
        cast("Any", db),
        redis,
        session_id=session.id,
        plan_id=plan.id,
    )
    assert timeout_res == {"status": "skipped", "reason": "verify_timeout"}
    assert plan.verify_status == "skipped"
    assert plan.status == "completed"
