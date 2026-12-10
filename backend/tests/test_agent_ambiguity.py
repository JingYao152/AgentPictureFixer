"""Unit and service tests for the deterministic aesthetic ambiguity guard."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock
import uuid

import pytest

from app.agent.ambiguity import clarification_reply, detect_ambiguous_aesthetic
from app.agent.mode_router import route_turn_mode
from app.agent.planner import PlannerOutcome
from app.models.agent_message import AgentMessage
from app.models.plan import ExecutionPlan
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.schemas.layer_doc import LayerDocument, LayerNode
from app.services.agent_svc import create_turn
from app.tools.defs import register_all_tools


@pytest.fixture(autouse=True)
def _admit_plan_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep agent tests independent of the live session admission gate.

    Args:
        monkeypatch: Pytest patching helper.
    """
    monkeypatch.setattr(
        "app.services.plan_svc.ensure_session_execution_slot", AsyncMock()
    )


def setup_function() -> None:
    """Ensure all tools are registered before each test."""
    register_all_tools()


class _CountingAgentDB:
    """In-memory AsyncSession stand-in tracking messages, plans, runs, revisions."""

    def __init__(self, session: EditSession, rev0: Revision) -> None:
        self.sessions = {session.id: session}
        self.revisions = {rev0.id: rev0}
        self.plans: dict[uuid.UUID, ExecutionPlan] = {}
        self.messages: dict[uuid.UUID, AgentMessage] = {}
        self.tool_runs: dict[uuid.UUID, ToolRun] = {}

    async def get(
        self, entity: type[object], pk: object, **_kwargs: object
    ) -> object | None:
        await asyncio.sleep(0)
        if not isinstance(pk, uuid.UUID):
            return None
        if entity is EditSession:
            return self.sessions.get(pk)
        if entity is Revision:
            return self.revisions.get(pk)
        if entity is ExecutionPlan:
            return self.plans.get(pk)
        if entity is AgentMessage:
            return self.messages.get(pk)
        if entity is ToolRun:
            return self.tool_runs.get(pk)
        return None

    def add(self, obj: object) -> None:
        if isinstance(obj, AgentMessage):
            self.messages[obj.id] = obj
        elif isinstance(obj, ExecutionPlan):
            self.plans[obj.id] = obj
        elif isinstance(obj, Revision):
            self.revisions[obj.id] = obj
        elif isinstance(obj, ToolRun):
            self.tool_runs[obj.id] = obj

    async def flush(self) -> None:
        await asyncio.sleep(0)

    async def commit(self) -> None:
        await asyncio.sleep(0)

    async def rollback(self) -> None:
        await asyncio.sleep(0)

    async def refresh(self, _obj: object) -> None:
        await asyncio.sleep(0)

    async def scalar(self, _stmt: object) -> int:
        await asyncio.sleep(0)
        return len(self.tool_runs)

    async def execute(self, stmt: object) -> MagicMock:
        await asyncio.sleep(0)
        sql = str(stmt)
        params = cast("Any", stmt).compile().params
        result = MagicMock()

        if "FROM agent_messages" in sql:
            session_id = params.get("session_id_1")
            matching = [
                msg
                for msg in self.messages.values()
                if session_id is None or msg.session_id == session_id
            ]
            matching.sort(
                key=lambda msg: (msg.created_at, msg.id),
                reverse="DESC" in sql,
            )
            if "SELECT agent_messages.created_at" in sql:
                timestamps = [msg.created_at for msg in matching]
                result.scalars.return_value.all.return_value = timestamps
                result.scalar_one_or_none.return_value = (
                    timestamps[0] if timestamps else None
                )
            else:
                result.scalars.return_value.all.return_value = matching
                result.scalar_one_or_none.return_value = (
                    matching[0] if matching else None
                )
            return result

        if "FROM execution_plans" in sql:
            target_ids: set[uuid.UUID] = set()
            for val in params.values():
                if isinstance(val, uuid.UUID):
                    target_ids.add(val)
            matching_plans = [
                plan
                for plan in self.plans.values()
                if not target_ids or plan.id in target_ids
            ]
            result.scalars.return_value.all.return_value = matching_plans
            result.scalar_one_or_none.return_value = (
                matching_plans[0] if matching_plans else None
            )
            return result

        if "FROM revisions" in sql:
            revs = sorted(
                self.revisions.values(),
                key=lambda rev: (rev.revision_number, rev.created_at),
                reverse=True,
            )
            result.scalars.return_value.all.return_value = revs
            return result

        result.scalars.return_value.all.return_value = []
        result.scalar_one_or_none.return_value = None
        return result


@pytest.mark.parametrize(
    "prompt",
    [
        "帮我把它弄得好看一点",
        "帮我美化一下",
        "把这张图弄得漂亮一点",
        "修一下这张照片",
        "make it look better",
        "polish this photo",
        "enhance it",
    ],
)
def test_detect_ambiguous_aesthetic_positive(prompt: str) -> None:
    """Vague aesthetic prompts without measurable targets trigger the guard."""
    assert detect_ambiguous_aesthetic(prompt) is True


@pytest.mark.parametrize(
    "prompt",
    [
        "调亮一点",
        "把标题字号改大一点",
        "优化背景并换成海边",
        "帮我优化一下背景，换成海边",  # ruff: ignore[ambiguous-unicode-character-string]
        "make it brighter",
        "帮我写一首诗优化一下",
        "做一个漂亮的网站",
        "画面怎么样?",
    ],
)
def test_detect_ambiguous_aesthetic_negative(prompt: str) -> None:
    """Measurable targets and out-of-domain prompts do not hit the guard."""
    assert detect_ambiguous_aesthetic(prompt) is False
    assert route_turn_mode(prompt, requested_mode="auto").resolved_mode != "clarify"


def test_clarification_reply_localized_zh_and_en() -> None:
    """Clarification replies match prompt language and include up to 3 options."""
    zh = clarification_reply("帮我把它弄得好看一点")
    assert "?" in zh.reply_text
    assert 1 <= len(zh.options) <= 3
    assert any("一" <= ch <= "鿿" for ch in zh.reply_text)

    en = clarification_reply("make it look better")
    assert "?" in en.reply_text
    assert 1 <= len(en.options) <= 3
    assert not any("一" <= ch <= "鿿" for ch in en.reply_text)
    assert all(len(opt) > 0 for opt in en.options)


@pytest.mark.asyncio
async def test_create_turn_clarifies_vague_prompt_without_plan_run_or_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Vague aesthetic turn persists paired messages with no plan, run, or revision."""
    now = datetime.now(UTC)
    session_id = uuid.uuid4()
    doc = LayerDocument(
        canvas_width=1200,
        canvas_height=800,
        active_layer_id="l1",
        layers=[LayerNode(id="l1", name="Base", role="base")],
    )
    rev0 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=0,
        document=doc.model_dump(mode="json"),
        action_summary="Canvas initialized",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="Ambiguity Session",
        current_revision_id=rev0.id,
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )
    db = _CountingAgentDB(session, rev0)

    planner_calls = 0

    def _unexpected_planner(
        _goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        nonlocal planner_calls
        _ = history
        planner_calls += 1
        return PlannerOutcome(
            mode="plan",
            steps=[
                {
                    "tool": "adjust_color",
                    "params": {"layer_id": "active_layer", "exposure": 0.2},
                }
            ],
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", _unexpected_planner)
    monkeypatch.setattr("app.agent.mode_router.get_clarification_model", lambda: None)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())

    zh_turn = await create_turn(
        cast("Any", db),
        session=session,
        prompt="帮我把它弄得好看一点",
    )
    assert planner_calls == 0
    assert zh_turn.plan is None
    assert zh_turn.resolved_mode == "clarify"
    assert zh_turn.assistant_message.plan_id is None
    assert zh_turn.assistant_message.meta["mode"] == "reply"
    assert zh_turn.assistant_message.meta["clarification"] is True
    assert 1 <= len(zh_turn.assistant_message.meta["options"]) <= 3
    assert (
        zh_turn.assistant_message.meta["suggestions"]
        == (zh_turn.assistant_message.meta["options"])
    )
    assert len(db.messages) == 2
    assert len(db.plans) == 0
    assert len(db.tool_runs) == 0
    assert len(db.revisions) == 1

    en_turn = await create_turn(
        cast("Any", db),
        session=session,
        prompt="make it look better",
    )
    assert planner_calls == 0
    assert en_turn.plan is None
    assert "?" in en_turn.assistant_message.content
    assert not any("一" <= ch <= "鿿" for ch in en_turn.assistant_message.content)
    assert len(db.messages) == 4
    assert len(db.plans) == 0
    assert len(db.tool_runs) == 0
    assert len(db.revisions) == 1

    # Measurable target proceeds through the normal planner path.
    explicit_turn = await create_turn(
        cast("Any", db),
        session=session,
        prompt="调亮一点",
    )
    assert planner_calls == 1
    assert explicit_turn.plan is not None
    assert explicit_turn.resolved_mode == "plan"
    assert len(db.plans) == 1
    assert len(db.revisions) == 2
