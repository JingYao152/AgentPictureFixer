"""Integration and service tests for multi-turn agent conversation endpoints."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock
import uuid

from fastapi import status
import httpx
import pytest

from app.agent.planner import PlannerOutcome
from app.api.auth import get_current_user
from app.core.database import get_db_session
from app.main import app
from app.models.agent_message import AgentMessage
from app.models.plan import ExecutionPlan
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.user import User
from app.schemas.layer_doc import LayerDocument, LayerNode
from app.services.selection_svc import SelectionState


@pytest.fixture(autouse=True)
def _admit_plan_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep conversation tests independent of the live admission gate.

    Args:
        monkeypatch: Pytest patching helper.
    """
    monkeypatch.setattr(
        "app.services.plan_svc.ensure_session_execution_slot", AsyncMock()
    )


class _FakeAgentDB:
    """In-memory AsyncSession stand-in for agent conversation tests."""

    def __init__(
        self,
        sessions: list[EditSession],
        revisions: list[Revision] | None = None,
        plans: list[ExecutionPlan] | None = None,
        messages: list[AgentMessage] | None = None,
    ) -> None:
        self.sessions = {s.id: s for s in sessions}
        self.revisions = {r.id: r for r in (revisions or [])}
        self.plans = {p.id: p for p in (plans or [])}
        self.messages = {m.id: m for m in (messages or [])}
        self.events: list[str] = []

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
        return None

    def add(self, obj: object) -> None:
        if isinstance(obj, AgentMessage):
            self.messages[obj.id] = obj
            self.events.append(f"add_message:{obj.role}")
        elif isinstance(obj, ExecutionPlan):
            self.plans[obj.id] = obj
            self.events.append("add_plan")
        elif isinstance(obj, Revision):
            self.revisions[obj.id] = obj
            self.events.append("add_revision")

    async def flush(self) -> None:
        await asyncio.sleep(0)

    async def commit(self) -> None:
        await asyncio.sleep(0)
        self.events.append("commit")

    async def rollback(self) -> None:
        await asyncio.sleep(0)
        self.events.append("rollback")

    async def refresh(self, _obj: object) -> None:
        await asyncio.sleep(0)

    async def execute(self, stmt: object) -> MagicMock:
        await asyncio.sleep(0)
        sql = str(stmt)
        params = cast("Any", stmt).compile().params
        result = MagicMock()

        if "FROM agent_messages" in sql:
            session_id = params.get("session_id_1")
            plan_id = params.get("plan_id_1")
            matching = [
                msg
                for msg in self.messages.values()
                if (session_id is None or msg.session_id == session_id)
                and (plan_id is None or msg.plan_id == plan_id)
            ]
            descending = "DESC" in sql
            matching.sort(
                key=lambda msg: (msg.created_at, msg.id),
                reverse=descending,
            )
            if "LIMIT" in sql:
                limit = next(
                    (
                        val
                        for key, val in params.items()
                        if key.startswith("param_") and isinstance(val, int)
                    ),
                    10,
                )
                matching = matching[:limit]
            if "SELECT agent_messages.meta" in sql:
                metas = [msg.meta for msg in matching]
                result.scalars.return_value.all.return_value = metas
                result.scalar_one_or_none.return_value = metas[0] if metas else None
            elif "SELECT agent_messages.created_at" in sql:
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
                elif isinstance(val, list | tuple | set):
                    for item in cast("list[Any]", list(val)):
                        if isinstance(item, uuid.UUID):
                            target_ids.add(item)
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
            session_id = params.get("session_id_1")
            matching_revs = [
                rev
                for rev in self.revisions.values()
                if session_id is None or rev.session_id == session_id
            ]
            matching_revs.sort(
                key=lambda rev: (rev.revision_number, rev.created_at),
                reverse=True,
            )
            if "max(" in sql.lower():
                result.scalar_one.return_value = max(
                    (rev.revision_number for rev in matching_revs), default=-1
                )
            result.scalars.return_value.all.return_value = matching_revs
            return result

        result.scalars.return_value.all.return_value = []
        result.scalar_one_or_none.return_value = None
        return result


def _make_session_fixture(
    user_id: uuid.UUID,
) -> tuple[EditSession, Revision]:
    """Create an EditSession with an initial Revision 0.

    Returns:
        Session and initial revision pair.
    """
    now = datetime.now(UTC)
    session_id = uuid.uuid4()
    doc = LayerDocument(
        canvas_width=1080,
        canvas_height=1080,
        active_layer_id="l1",
        layers=[LayerNode(id="l1", name="Base", role="base")],
    )
    rev0 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=0,
        parent_revision_id=None,
        document=doc.model_dump(mode="json"),
        action_summary="Canvas initialized",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Agent Session",
        current_revision_id=rev0.id,
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )
    return session, rev0


@pytest.mark.asyncio
async def test_list_agent_messages_orders_ascending_with_embedded_plan() -> None:
    """GET /agent/messages returns ascending messages with linked plan summaries."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    user = User(id=user_id, email="conv@example.com", password_hash="hash")
    session, rev0 = _make_session_fixture(user_id)
    plan = ExecutionPlan(
        id=uuid.uuid4(),
        session_id=session.id,
        base_revision_id=rev0.id,
        user_prompt="水平翻转",
        status="completed",
        verify_status="none",
        verify_round=0,
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "flip_horizontal",
                "input_params": {},
                "depends_on": [],
                "status": "succeeded",
            }
        ],
        created_at=now,
    )
    m1 = AgentMessage(
        id=uuid.uuid4(),
        session_id=session.id,
        role="user",
        content="水平翻转",
        created_at=now,
    )
    m2 = AgentMessage(
        id=uuid.uuid4(),
        session_id=session.id,
        role="assistant",
        content="Applied edit.",
        plan_id=plan.id,
        revision_id=rev0.id,
        meta={"mode": "plan"},
        created_at=now + timedelta(seconds=1),
    )
    db = _FakeAgentDB([session], [rev0], [plan], [m2, m1])

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.get(f"/api/sessions/{session.id}/agent/messages")
            assert resp.status_code == status.HTTP_200_OK
            items = resp.json()
            assert [item["id"] for item in items] == [str(m1.id), str(m2.id)]
            assert items[0]["plan"] is None
            assert items[1]["plan"]["id"] == str(plan.id)
            assert items[1]["plan"]["status"] == "completed"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_create_turn_reply_persists_without_plan_or_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pure conversational reply persists user+assistant with plan=null."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="reply@example.com", password_hash="hash")
    session, rev0 = _make_session_fixture(user_id)
    db = _FakeAgentDB([session], [rev0])

    def reply_planner(
        _goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        return PlannerOutcome(
            mode="reply",
            reply_text="Try raising shadows slightly instead of exposure.",
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", reply_planner)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            # Prompt contains "调亮" which matches deterministic rules if fallback runs.
            resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "为什么调亮后还是偏暗?"},
            )
            assert resp.status_code == status.HTTP_201_CREATED
            body = resp.json()
            assert body["plan"] is None
            assert body["user_message"]["role"] == "user"
            assert body["user_message"]["content"] == "为什么调亮后还是偏暗?"
            assert body["assistant_message"]["role"] == "assistant"
            assert (
                body["assistant_message"]["content"]
                == "Try raising shadows slightly instead of exposure."
            )
            assert body["assistant_message"]["plan"] is None
            assert len(db.plans) == 0
            assert len(db.messages) == 2
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_create_turn_unsupported_persists_refusal_while_plans_rejects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unsupported outcome returns polite refusal on /turns and 422 on /plans."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="unsup@example.com", password_hash="hash")
    session, rev0 = _make_session_fixture(user_id)
    db = _FakeAgentDB([session], [rev0])

    def unsupported_planner(
        _goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        return PlannerOutcome(
            mode="unsupported",
            reply_text="I can only help with photo editing tasks.",
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", unsupported_planner)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            turn_resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "帮我写一首诗"},
            )
            assert turn_resp.status_code == status.HTTP_201_CREATED
            turn_body = turn_resp.json()
            assert turn_body["plan"] is None
            assert (
                turn_body["assistant_message"]["content"]
                == "I can only help with photo editing tasks."
            )
            assert turn_body["assistant_message"]["meta"]["unsupported"] is True
            assert len(db.plans) == 0

            plan_resp = await client.post(
                f"/api/sessions/{session.id}/plans",
                json={"prompt": "帮我写一首诗"},
            )
            assert plan_resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
            assert plan_resp.json()["error_code"] == "plan.instruction_unrecognized"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_create_turn_multi_step_plan_persists_atomically(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Multi-step plan persists user, plan, and assistant without tool names."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="plan@example.com", password_hash="hash")
    session, rev0 = _make_session_fixture(user_id)
    db = _FakeAgentDB([session], [rev0])

    def multi_planner(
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

    monkeypatch.setattr("app.agent.graph.plan_with_llm", multi_planner)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "去背景并水平翻转"},
            )
            assert resp.status_code == status.HTTP_201_CREATED
            body = resp.json()
            assert body["plan"] is not None
            assert body["plan"]["status"] == "pending_confirm"
            assert len(body["plan"]["dag_steps"]) == 2
            assert body["assistant_message"]["plan_id"] == body["plan"]["id"]
            assert body["assistant_message"]["plan"]["id"] == body["plan"]["id"]
            assistant_text = body["assistant_message"]["content"]
            assert "remove_background" not in assistant_text
            assert "flip_horizontal" not in assistant_text
            assert "-step" not in assistant_text
            assert len(db.messages) == 2
            assert len(db.plans) == 1
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_create_turn_failure_leaves_no_orphaned_user_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unavailable planner + unrecognized prompt returns 422 with no orphan rows."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="fail@example.com", password_hash="hash")
    session, rev0 = _make_session_fixture(user_id)
    db = _FakeAgentDB([session], [rev0])

    def unavailable_planner(
        _goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        return PlannerOutcome(mode="unavailable")

    monkeypatch.setattr("app.agent.graph.plan_with_llm", unavailable_planner)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "做一个漂亮的网站"},
            )
            assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
            assert resp.json()["error_code"] == "plan.instruction_unrecognized"
            assert len(db.messages) == 0
            assert len(db.plans) == 0
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_create_turn_commits_before_invoking_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Database transaction is committed before invoking the planning model."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="order@example.com", password_hash="hash")
    session, rev0 = _make_session_fixture(user_id)
    db = _FakeAgentDB([session], [rev0])

    async def fake_ainvoke(_state: dict[str, Any]) -> dict[str, Any]:
        db.events.append("llm")
        await asyncio.sleep(0)
        return {
            "status": "reply",
            "outcome_mode": "reply",
            "steps": [],
            "reply_text": "Looks balanced.",
        }

    monkeypatch.setattr("app.services.agent_svc.plan_graph.ainvoke", fake_ainvoke)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "画面怎么样?"},
            )
            assert resp.status_code == status.HTTP_201_CREATED
            assert "commit" in db.events
            assert "llm" in db.events
            assert db.events.index("commit") < db.events.index("llm")
            assert db.events.index("llm") < db.events.index("add_message:user")
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_agent_endpoints_reject_cross_user_access() -> None:
    """Cross-user GET /messages and POST /turns fail with 404 session.not_found."""
    owner_id = uuid.uuid4()
    other_user = User(id=uuid.uuid4(), email="other@example.com", password_hash="hash")
    session, rev0 = _make_session_fixture(owner_id)
    db = _FakeAgentDB([session], [rev0])

    app.dependency_overrides[get_current_user] = lambda: other_user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            get_resp = await client.get(f"/api/sessions/{session.id}/agent/messages")
            assert get_resp.status_code == status.HTTP_404_NOT_FOUND
            assert get_resp.json()["error_code"] == "session.not_found"

            post_resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "调亮"},
            )
            assert post_resp.status_code == status.HTTP_404_NOT_FOUND
            assert post_resp.json()["error_code"] == "session.not_found"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_create_turn_passes_10_message_history_and_selection_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Planner receives last 10 messages chronologically and respects selection."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    user = User(id=user_id, email="hist@example.com", password_hash="hash")
    session, rev0 = _make_session_fixture(user_id)
    plan = ExecutionPlan(
        id=uuid.uuid4(),
        session_id=session.id,
        base_revision_id=rev0.id,
        user_prompt="调暖",
        status="completed",
        verify_status="none",
        verify_round=0,
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "adjust_color",
                "input_params": {"layer_id": "l1", "temperature": 0.2},
                "depends_on": [],
                "status": "succeeded",
            }
        ],
        created_at=now,
    )
    seeded_messages = [
        AgentMessage(
            id=uuid.uuid4(),
            session_id=session.id,
            role="user" if idx % 2 == 0 else "assistant",
            content=f"turn-{idx}",
            plan_id=plan.id if idx == 11 else None,
            created_at=now - timedelta(seconds=20 - idx),
        )
        for idx in range(12)
    ]
    db = _FakeAgentDB([session], [rev0], [plan], seeded_messages)
    captured: list[tuple[str, list[dict[str, Any]]]] = []

    def capturing_planner(
        _goal: str, context: str, history: list[dict[str, Any]] | None = None
    ) -> PlannerOutcome:
        captured.append((context, list(history or [])))
        return PlannerOutcome(mode="reply", reply_text="Noted.")

    async def fake_selection_get(
        _self: object, _sid: uuid.UUID, _rid: uuid.UUID
    ) -> SelectionState:
        await asyncio.sleep(0)
        return SelectionState(mask_asset_id=uuid.uuid4())

    monkeypatch.setattr("app.agent.graph.plan_with_llm", capturing_planner)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr(
        "app.services.plan_svc.SelectionService.get", fake_selection_get
    )

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp1 = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "再暖一点", "include_selection": False},
            )
            assert resp1.status_code == status.HTTP_201_CREATED

            resp2 = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "只改选区", "include_selection": True},
            )
            assert resp2.status_code == status.HTTP_201_CREATED
    finally:
        app.dependency_overrides.clear()

    assert len(captured) == 2
    ctx1, hist1 = captured[0]
    assert "selection=none" in ctx1
    assert len(hist1) == 10
    assert [entry["content"] for entry in hist1] == [
        f"turn-{idx}" for idx in range(2, 12)
    ]
    assert "adjust_color(succeeded)" in hist1[-1]["plan_summary"]

    ctx2, hist2 = captured[1]
    assert "selection=active" in ctx2
    assert len(hist2) == 10
    assert hist2[-2]["content"] == "再暖一点"
    assert hist2[-1]["content"] == "Noted."


@pytest.mark.asyncio
async def test_create_turn_single_step_plan_auto_executes_and_links_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Single-step plan auto-executes and links the resulting revision to assistant."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="single@example.com", password_hash="hash")
    session, rev0 = _make_session_fixture(user_id)
    db = _FakeAgentDB([session], [rev0])

    def single_planner(
        _goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        return PlannerOutcome(
            mode="plan",
            steps=[{"tool": "flip_horizontal", "params": {}}],
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", single_planner)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "水平翻转"},
            )
            assert resp.status_code == status.HTTP_201_CREATED
            body = resp.json()
            assert body["plan"]["status"] == "completed"
            assert session.current_revision_id != rev0.id
            assert body["assistant_message"]["revision_id"] == str(
                session.current_revision_id
            )
            assert body["assistant_message"]["meta"]["plan_status"] == "completed"
            assert body["assistant_message"]["content"].startswith("Applied edit:")
            assert "flip_horizontal" not in body["assistant_message"]["content"]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_create_turn_single_step_sync_failure_updates_assistant_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Single-step sync failure updates assistant_msg instead of leaving Applying."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="syncfail@example.com", password_hash="hash")
    session, rev0 = _make_session_fixture(user_id)
    db = _FakeAgentDB([session], [rev0])

    def revert_planner(
        _goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        return PlannerOutcome(
            mode="plan",
            steps=[{"tool": "revert_revision", "params": {}}],
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", revert_planner)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "撤销上一步"},
            )
            assert resp.status_code == status.HTTP_201_CREATED
            body = resp.json()
            assert body["plan"]["status"] == "failed"
            assert body["assistant_message"]["meta"]["plan_status"] == "failed"
            content = body["assistant_message"]["content"]
            assert not content.startswith("Applying")
            assert "failed" in content.lower()
            assert "revert_revision" not in content
            assert body["assistant_message"]["revision_id"] == str(rev0.id)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_create_turn_validation_failure_returns_422_without_persisting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """validate_node failure returns 422 with no failed plan or orphaned user msg."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="valfail@example.com", password_hash="hash")
    session, rev0 = _make_session_fixture(user_id)
    db = _FakeAgentDB([session], [rev0])

    def invalid_planner(
        _goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        return PlannerOutcome(
            mode="plan",
            steps=[{"tool": "erase_selection", "params": {"layer_id": "l1"}}],
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", invalid_planner)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "擦除选区", "include_selection": False},
            )
            assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
            assert resp.json()["error_code"] == "plan.instruction_unrecognized"
            assert len(db.plans) == 0
            assert len(db.messages) == 0
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_create_turn_selection_aware_erase_and_monotonic_timestamps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """include_selection=True injects mask_asset_id and turns stay monotonic."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="sel@example.com", password_hash="hash")
    session, rev0 = _make_session_fixture(user_id)
    mask_id = uuid.uuid4()
    future_msg = AgentMessage(
        id=uuid.uuid4(),
        session_id=session.id,
        role="assistant",
        content="Earlier reply",
        created_at=datetime.now(UTC) + timedelta(seconds=5),
    )
    db = _FakeAgentDB([session], [rev0], messages=[future_msg])
    seen_contexts: list[str] = []

    def erase_planner(
        _goal: str, context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        seen_contexts.append(context)
        return PlannerOutcome(
            mode="plan",
            steps=[{"tool": "erase_selection", "params": {"layer_id": "l1"}}],
        )

    async def fake_selection_get(
        _self: object, _sid: uuid.UUID, _rid: uuid.UUID
    ) -> SelectionState:
        await asyncio.sleep(0)
        return SelectionState(mask_asset_id=mask_id)

    monkeypatch.setattr("app.agent.graph.plan_with_llm", erase_planner)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr(
        "app.services.plan_svc.SelectionService.get", fake_selection_get
    )
    monkeypatch.setattr(
        "app.services.plan_svc.QueueService.enqueue_tool_job", AsyncMock()
    )
    monkeypatch.setattr("app.services.plan_svc.ensure_queue_slot", AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "擦除选中物体", "include_selection": True},
            )
            assert resp.status_code == status.HTTP_201_CREATED
            body = resp.json()
            assert f"selection=active (mask_asset_id={mask_id})" in seen_contexts[0]
            assert body["plan"]["status"] == "running"
            assert body["plan"]["dag_steps"][0]["input_params"]["mask_asset_id"] == str(
                mask_id
            )
            assert body["assistant_message"]["meta"]["include_selection"] is True
            user_ts = datetime.fromisoformat(body["user_message"]["created_at"])
            assistant_ts = datetime.fromisoformat(
                body["assistant_message"]["created_at"]
            )
            assert user_ts > future_msg.created_at
            assert assistant_ts > user_ts
    finally:
        app.dependency_overrides.clear()


def _make_doc_session_fixture(
    user_id: uuid.UUID, doc: LayerDocument
) -> tuple[EditSession, Revision]:
    """Create an EditSession whose initial revision holds a custom document.

    Returns:
        Session and initial revision pair.
    """
    now = datetime.now(UTC)
    session_id = uuid.uuid4()
    rev0 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=0,
        parent_revision_id=None,
        document=doc.model_dump(mode="json"),
        action_summary="Canvas initialized",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Reference Session",
        current_revision_id=rev0.id,
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )
    return session, rev0


def _reference_doc(
    *,
    person_locked: bool = False,
    duplicate_person: bool = False,
    include_person: bool = True,
) -> LayerDocument:
    """Build a canvas with a person, a background, and an active person layer.

    Returns:
        LayerDocument for follow-up reference tests.
    """
    layers = [LayerNode(id="base", name="Base", role="base", z_index=0)]
    if include_person:
        layers.append(
            LayerNode(
                id="person",
                name="人物",
                role="subject",
                z_index=1,
                locked=person_locked,
            )
        )
    if duplicate_person:
        layers.append(
            LayerNode(id="person_copy", name="人物", role="subject", z_index=2)
        )
    layers.append(LayerNode(id="bg", name="背景", role="background", z_index=3))
    return LayerDocument(
        canvas_width=1080,
        canvas_height=1080,
        active_layer_id="person" if include_person else "bg",
        layers=layers,
    )


def _seed_react_edit(
    db: _FakeAgentDB,
    session: EditSession,
    *,
    layer_id: str,
    revision_id: uuid.UUID | None = None,
) -> AgentMessage:
    """Seed one committed ReAct edit message into the fake database.

    Returns:
        Persisted-shape assistant message.
    """
    message = AgentMessage(
        id=uuid.uuid4(),
        session_id=session.id,
        role="assistant",
        content="Applied edit.",
        revision_id=revision_id,
        meta={
            "mode": "react",
            "react_trace": [
                {
                    "iteration": 1,
                    "tool": "adjust_color",
                    "params_summary": {"layer_id": layer_id, "exposure": 0.2},
                    "status": "succeeded",
                    "revision_number": 1,
                }
            ],
        },
        created_at=datetime.now(UTC),
    )
    db.messages[message.id] = message
    return message


async def _post_reference_turn(
    monkeypatch: pytest.MonkeyPatch,
    *,
    user: User,
    session: EditSession,
    db: _FakeAgentDB,
    prompt: str,
    include_selection: bool = True,
) -> tuple[dict[str, Any], list[str]]:
    """Post one turn while asserting the planner is not invoked.

    Returns:
        Response body and a list of planner context strings (normally empty).
    """
    planner_contexts: list[str] = []

    def unavailable_planner(
        _goal: str, context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        planner_contexts.append(context)
        return PlannerOutcome(mode="unavailable")

    monkeypatch.setattr("app.agent.graph.plan_with_llm", unavailable_planner)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": prompt, "include_selection": include_selection},
            )
            assert resp.status_code == status.HTTP_201_CREATED
            return cast("dict[str, Any]", resp.json()), planner_contexts
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_follow_up_reference_survives_reload_and_active_layer_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reloaded follow-up edits the previously edited layer, not the active one."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="ref@example.com", password_hash="hash")
    session, rev0 = _make_doc_session_fixture(user_id, _reference_doc())
    db = _FakeAgentDB([session], [rev0])

    def first_planner(
        _goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        return PlannerOutcome(
            mode="plan",
            steps=[
                {
                    "tool": "adjust_color",
                    "params": {"layer_id": "active_layer", "exposure": 0.2},
                }
            ],
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", first_planner)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            first = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "把人物调亮一点"},
            )
            assert first.status_code == status.HTTP_201_CREATED
            first_body = first.json()
            assert first_body["plan"]["status"] == "completed"
            first_step = first_body["plan"]["dag_steps"][0]
            assert first_step["input_params"]["layer_id"] == "person"
            assert first_step["input_params"]["exposure"] == pytest.approx(0.2)
            first_revision_id = uuid.UUID(
                first_body["assistant_message"]["revision_id"]
            )
            first_doc = LayerDocument.model_validate(
                db.revisions[first_revision_id].document
            )
            first_person = next(
                layer for layer in first_doc.layers if layer.id == "person"
            )
            assert first_person.adjustments.exposure == pytest.approx(0.2)

            # Simulate a page reload where the user selects the background layer.
            reloaded_doc = first_doc.model_copy(deep=True)
            reloaded_doc.active_layer_id = "bg"
            reload_rev = Revision(
                id=uuid.uuid4(),
                session_id=session.id,
                revision_number=2,
                parent_revision_id=first_revision_id,
                document=reloaded_doc.model_dump(mode="json"),
                action_summary="Selected background",
                created_at=datetime.now(UTC),
            )
            db.revisions[reload_rev.id] = reload_rev
            session.current_revision_id = reload_rev.id

            pending_plan = ExecutionPlan(
                id=uuid.uuid4(),
                session_id=session.id,
                base_revision_id=reload_rev.id,
                user_prompt="把背景换掉",
                status="pending_confirm",
                verify_status="none",
                verify_round=0,
                dag_steps=[
                    {
                        "step_id": "step_1",
                        "tool_name": "remove_background",
                        "input_params": {"layer_id": "bg"},
                        "depends_on": [],
                        "status": "waiting",
                    }
                ],
                created_at=datetime.now(UTC),
            )
            pending_msg = AgentMessage(
                id=uuid.uuid4(),
                session_id=session.id,
                role="assistant",
                content="Prepared edit plan awaiting your confirmation.",
                plan_id=pending_plan.id,
                revision_id=reload_rev.id,
                meta={"mode": "plan"},
                created_at=datetime.now(UTC) + timedelta(seconds=1),
            )
            db.plans[pending_plan.id] = pending_plan
            db.messages[pending_msg.id] = pending_msg

            captured: list[str] = []

            def followup_planner(
                _goal: str, context: str, history: object = None
            ) -> PlannerOutcome:
                _ = history
                captured.append(context)
                return PlannerOutcome(
                    mode="plan",
                    steps=[
                        {
                            "tool": "adjust_color",
                            "params": {
                                "layer_id": "active_layer",
                                "exposure": 0.4,
                            },
                        }
                    ],
                )

            monkeypatch.setattr("app.agent.graph.plan_with_llm", followup_planner)
            second = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "再把它调亮一点"},
            )
            assert second.status_code == status.HTTP_201_CREATED
            second_body = second.json()
    finally:
        app.dependency_overrides.clear()

    assert second_body["plan"]["status"] == "completed"
    second_step = second_body["plan"]["dag_steps"][0]
    assert second_step["input_params"]["layer_id"] == "person"
    assert second_step["input_params"]["exposure"] == pytest.approx(0.4)
    second_revision_id = uuid.UUID(second_body["assistant_message"]["revision_id"])
    assert second_revision_id != first_revision_id
    assert db.revisions[second_revision_id].revision_number == 3
    final_doc = LayerDocument.model_validate(db.revisions[second_revision_id].document)
    final_person = next(layer for layer in final_doc.layers if layer.id == "person")
    final_bg = next(layer for layer in final_doc.layers if layer.id == "bg")
    assert final_person.adjustments.exposure == pytest.approx(0.4)
    assert final_bg.adjustments.exposure == pytest.approx(0.0)
    assert "reference target: person=人物(subject)" in captured[0]
    assert "exposure:+0.20" in captured[0]
    assert db.plans[pending_plan.id].status == "pending_confirm"


@pytest.mark.asyncio
async def test_reference_without_evidence_asks_without_edit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A pronoun with no committed edit asks for a target and applies nothing."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="notarget@example.com", password_hash="hash")
    session, rev0 = _make_doc_session_fixture(user_id, _reference_doc())
    db = _FakeAgentDB([session], [rev0])

    body, planner_contexts = await _post_reference_turn(
        monkeypatch,
        user=user,
        session=session,
        db=db,
        prompt="再把它调亮一点",
    )

    assert planner_contexts == []
    assert body["plan"] is None
    assert body["resolved_mode"] == "clarify"
    assert body["stop_reason"] == "clarification"
    assert body["assistant_message"]["meta"]["reference_blocked"] == "no_target"
    assert "最近编辑" in body["assistant_message"]["content"]
    assert len(db.plans) == 0
    assert len(db.revisions) == 1


@pytest.mark.asyncio
async def test_selection_reference_requires_turn_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A selection reference outside the turn's selection context asks first."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="nosel@example.com", password_hash="hash")
    session, rev0 = _make_doc_session_fixture(user_id, _reference_doc())
    db = _FakeAgentDB([session], [rev0])

    body, planner_contexts = await _post_reference_turn(
        monkeypatch,
        user=user,
        session=session,
        db=db,
        prompt="只改选区",
        include_selection=False,
    )

    assert planner_contexts == []
    assert body["plan"] is None
    assert (
        body["assistant_message"]["meta"]["reference_blocked"]
        == "selection_unavailable"
    )
    assert len(db.plans) == 0
    assert len(db.revisions) == 1


@pytest.mark.asyncio
async def test_reference_to_deleted_layer_asks_without_edit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A prior edit whose layer left the canvas asks for a new target."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="deleted@example.com", password_hash="hash")
    session, rev0 = _make_doc_session_fixture(
        user_id, _reference_doc(include_person=False)
    )
    db = _FakeAgentDB([session], [rev0])
    _seed_react_edit(db, session, layer_id="person")

    body, planner_contexts = await _post_reference_turn(
        monkeypatch,
        user=user,
        session=session,
        db=db,
        prompt="再把它调亮一点",
    )

    assert planner_contexts == []
    assert body["plan"] is None
    assert body["assistant_message"]["meta"]["reference_blocked"] == "missing_layer"
    assert "已不存在" in body["assistant_message"]["content"]
    assert len(db.plans) == 0
    assert len(db.revisions) == 1


@pytest.mark.asyncio
async def test_same_name_layer_reference_asks_without_edit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two layers with the same name produce a targeted question, not an edit."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="dupe@example.com", password_hash="hash")
    session, rev0 = _make_doc_session_fixture(
        user_id, _reference_doc(duplicate_person=True)
    )
    db = _FakeAgentDB([session], [rev0])

    body, planner_contexts = await _post_reference_turn(
        monkeypatch,
        user=user,
        session=session,
        db=db,
        prompt="把人物调亮一点",
    )

    assert planner_contexts == []
    assert body["plan"] is None
    assert body["assistant_message"]["meta"]["reference_blocked"] == "ambiguous"
    assert body["assistant_message"]["meta"]["options"]
    assert len(db.plans) == 0
    assert len(db.revisions) == 1


@pytest.mark.asyncio
async def test_locked_reference_target_refuses_edit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deleting a locked referenced layer is refused without a plan or revision."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="locked@example.com", password_hash="hash")
    session, rev0 = _make_doc_session_fixture(
        user_id, _reference_doc(person_locked=True)
    )
    db = _FakeAgentDB([session], [rev0])
    _seed_react_edit(db, session, layer_id="person")

    body, planner_contexts = await _post_reference_turn(
        monkeypatch,
        user=user,
        session=session,
        db=db,
        prompt="删除它",
    )

    assert planner_contexts == []
    assert body["plan"] is None
    assert body["assistant_message"]["meta"]["reference_blocked"] == "locked"
    assert "锁定" in body["assistant_message"]["content"]
    assert len(db.plans) == 0
    assert len(db.revisions) == 1
