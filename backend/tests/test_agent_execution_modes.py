"""Schema, service, API, and SSE tests for agent execution modes."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import json
from typing import Any, Literal, cast
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

from fastapi import status
import httpx
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from pydantic import ValidationError
import pytest

from app.agent.planner import PlannerOutcome
from app.api.auth import get_current_user
from app.api.events import session_event_generator
from app.core.database import get_db_session
from app.main import app
from app.models.agent_message import AgentMessage
from app.models.plan import ExecutionPlan
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.models.user import User
from app.schemas.agent import (
    MAX_OBSERVATION_CHARS,
    MAX_REACT_ITERATIONS,
    AgentMessageResponse,
    AgentTurnResponse,
    CreateAgentTurnRequest,
    ReactTraceEntry,
    ReactTurnTrace,
)
from app.schemas.layer_doc import LayerDocument, LayerNode
from app.schemas.style_preset import STYLE_PRESETS, preset_patch
from app.services.agent_svc import publish_agent_step
from app.tools.defs import register_all_tools


@pytest.fixture(autouse=True)
def _admit_plan_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep execution-mode tests independent of the live admission gate.

    Args:
        monkeypatch: Pytest patching helper.
    """
    monkeypatch.setattr(
        "app.services.plan_svc.ensure_session_execution_slot", AsyncMock()
    )


def setup_function() -> None:
    """Ensure all 26 tools are registered before each test."""
    register_all_tools()


class _FakeModeDB:
    """In-memory AsyncSession stand-in supporting revisions, plans, runs, messages."""

    def __init__(
        self,
        sessions: list[EditSession],
        revisions: list[Revision] | None = None,
    ) -> None:
        self.sessions = {s.id: s for s in sessions}
        self.revisions = {r.id: r for r in (revisions or [])}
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


def _make_session_fixture(user_id: uuid.UUID) -> tuple[EditSession, Revision]:
    """Create an EditSession with initial Revision 0.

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
        title="Mode Session",
        current_revision_id=rev0.id,
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )
    return session, rev0


def test_create_agent_turn_request_mode_defaults_and_validation() -> None:
    """CreateAgentTurnRequest defaults mode to auto and rejects invalid modes."""
    default_req = CreateAgentTurnRequest(prompt="调亮一点")
    assert default_req.mode == "auto"
    assert default_req.include_selection is True

    react_req = CreateAgentTurnRequest(prompt="先提亮看看", mode="react")
    assert react_req.mode == "react"

    plan_req = CreateAgentTurnRequest(prompt="去背景并翻转", mode="plan")
    assert plan_req.mode == "plan"

    with pytest.raises(ValidationError):
        CreateAgentTurnRequest.model_validate({"prompt": "test", "mode": "unsupported"})


def test_agent_turn_response_backward_compatible_defaults() -> None:
    """AgentTurnResponse provides backward-compatible defaults for mode fields."""
    now = datetime.now(UTC)
    session_id = uuid.uuid4()
    user_msg = AgentMessageResponse(
        id=uuid.uuid4(),
        session_id=session_id,
        role="user",
        content="水平翻转",
        created_at=now,
    )
    assistant_msg = AgentMessageResponse(
        id=uuid.uuid4(),
        session_id=session_id,
        role="assistant",
        content="Applied edit.",
        created_at=now,
    )
    resp = AgentTurnResponse(
        user_message=user_msg,
        assistant_message=assistant_msg,
        plan=None,
    )
    assert resp.resolved_mode == "plan"
    assert resp.iterations == 0
    assert resp.stop_reason is None


def test_react_trace_schemas_bound_payloads() -> None:
    """ReactTraceEntry and ReactTurnTrace bound observations, params, and length."""
    long_obs = "x" * (MAX_OBSERVATION_CHARS + 100)
    entry = ReactTraceEntry(
        iteration=1,
        tool="adjust_color",
        params_summary={
            "layer_id": "l1",
            "exposure": 0.25,
            "document": {"layers": ["should_be_stripped"]},
            "image_bytes": b"raw-bytes",
            "long_note": "a" * 200,
        },
        status="succeeded",
        revision_id=uuid.uuid4(),
        revision_number=2,
        observation=long_obs,
    )
    assert len(entry.observation) == MAX_OBSERVATION_CHARS
    assert entry.observation.endswith("...")
    assert "document" not in entry.params_summary
    assert "image_bytes" not in entry.params_summary
    assert entry.params_summary["exposure"] == pytest.approx(0.25)
    assert len(entry.params_summary["long_note"]) == 120

    trace = ReactTurnTrace(
        agent_mode="auto",
        resolved_mode="react",
        iterations=1,
        stop_reason="completed",
        react_trace=[entry],
    )
    assert trace.iterations == 1
    assert len(trace.react_trace) == 1

    with pytest.raises(ValidationError):
        ReactTraceEntry(
            iteration=MAX_REACT_ITERATIONS + 1,
            tool="adjust_color",
            status="succeeded",
        )

    with pytest.raises(ValidationError):
        ReactTurnTrace(
            agent_mode="react",
            resolved_mode="react",
            iterations=MAX_REACT_ITERATIONS,
            react_trace=[entry] * (MAX_REACT_ITERATIONS + 1),
        )


@pytest.mark.asyncio
async def test_api_rejects_invalid_mode_before_persistence() -> None:
    """Invalid mode fails with 422 before persisting messages, plans, or revisions."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="invalid@example.com", password_hash="hash")
    session, rev0 = _make_session_fixture(user_id)
    db = _FakeModeDB([session], [rev0])

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "调亮一点", "mode": "unsupported"},
            )
            assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
            assert resp.json()["error_code"] == "request.validation_failed"
            assert len(db.messages) == 0
            assert len(db.plans) == 0
            assert len(db.revisions) == 1
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_api_dispatches_clarify_react_and_plan_and_persists_trace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """API dispatches clarify, react, and plan branches and reloads persisted trace."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="modes@example.com", password_hash="hash")
    session, rev0 = _make_session_fixture(user_id)
    db = _FakeModeDB([session], [rev0])

    published_events: list[dict[str, Any]] = []

    async def _capture_event(
        _redis: object, _sid: str, payload: dict[str, Any]
    ) -> None:
        await asyncio.sleep(0)
        published_events.append(payload)

    monkeypatch.setattr("app.services.agent_svc.publish_session_event", _capture_event)
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.agent.mode_router.get_clarification_model", lambda: None)

    react_responses = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "id": "c1",
                    "name": "adjust_color",
                    "args": {"layer_id": "l1", "exposure": 0.25},
                }
            ],
        ),
        AIMessage(content="已提亮曝光至 +0.25。"),
    ]
    react_idx = 0

    def _react_invoke(_msgs: object) -> AIMessage:
        nonlocal react_idx
        msg = react_responses[react_idx]
        react_idx += 1
        return msg

    monkeypatch.setattr(
        "app.agent.react.get_planner", lambda: RunnableLambda(_react_invoke)
    )
    monkeypatch.setattr(
        "app.agent.graph.plan_with_llm",
        lambda _g, _c, history=None: PlannerOutcome(
            mode="plan",
            steps=[{"tool": "flip_horizontal", "params": {}}],
        ),
    )

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            # 1. Clarify branch under auto
            clarify_resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "帮我把它弄得好看一点"},
            )
            assert clarify_resp.status_code == status.HTTP_201_CREATED
            clarify_body = clarify_resp.json()
            assert clarify_body["resolved_mode"] == "clarify"
            assert clarify_body["iterations"] == 0
            assert clarify_body["stop_reason"] == "clarification"
            assert clarify_body["plan"] is None
            assert len(db.revisions) == 1

            # 2. ReAct branch with explicit mode="react"
            react_resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "提亮一点", "mode": "react"},
            )
            assert react_resp.status_code == status.HTTP_201_CREATED
            react_body = react_resp.json()
            assert react_body["resolved_mode"] == "react"
            assert react_body["iterations"] == 1
            assert react_body["stop_reason"] == "completed"
            assert react_body["plan"] is None
            assert react_body["user_message"]["meta"]["agent_mode_requested"] == "react"
            assistant_meta = react_body["assistant_message"]["meta"]
            assert assistant_meta["resolved_mode"] == "react"
            assert assistant_meta["iterations"] == 1
            assert assistant_meta["stop_reason"] == "completed"
            assert len(assistant_meta["react_trace"]) == 1
            assert assistant_meta["react_trace"][0]["tool"] == "adjust_color"
            assert assistant_meta["react_trace"][0]["revision_number"] == 1
            assert any(evt["event_type"] == "agent_step" for evt in published_events)

            # 3. Follow-up without mode re-routes under auto to plan (per-turn mode)
            plan_resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "水平翻转"},
            )
            assert plan_resp.status_code == status.HTTP_201_CREATED
            plan_body = plan_resp.json()
            assert plan_body["resolved_mode"] == "plan"
            assert plan_body["iterations"] == 0
            assert plan_body["plan"]["status"] == "completed"

            # 4. Reload messages and verify persisted mode and trace survive refresh
            list_resp = await client.get(f"/api/sessions/{session.id}/agent/messages")
            assert list_resp.status_code == status.HTTP_200_OK
            msgs = list_resp.json()
            assert len(msgs) == 6
            assert msgs[2]["meta"]["agent_mode_requested"] == "react"
            assert msgs[3]["meta"]["resolved_mode"] == "react"
            assert msgs[3]["meta"]["react_trace"][0]["tool"] == "adjust_color"
            assert msgs[5]["meta"]["resolved_mode"] == "plan"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_react_followup_history_exposes_exposure_and_scale_without_docs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Follow-up turn sees compact ReAct history plus current exposure and scale."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="followup@example.com", password_hash="hash")
    session, rev0 = _make_session_fixture(user_id)
    db = _FakeModeDB([session], [rev0])

    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.publish_session_event", AsyncMock())

    turn1_msgs = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "id": "s1",
                    "name": "scale_layer",
                    "args": {"layer_id": "l1", "scale_x": 1.5, "scale_y": 1.5},
                }
            ],
        ),
        AIMessage(
            content="",
            tool_calls=[
                {
                    "id": "s2",
                    "name": "adjust_color",
                    "args": {"layer_id": "l1", "exposure": 0.2},
                }
            ],
        ),
        AIMessage(content="已放大 1.5 倍并提亮曝光至 +0.20。"),
    ]
    seen_turn2_messages: list[Any] = []
    call_counter = 0

    def _model_invoke(messages: object) -> AIMessage:
        nonlocal call_counter
        if call_counter < len(turn1_msgs):
            reply = turn1_msgs[call_counter]
            call_counter += 1
            return reply
        if isinstance(messages, list):
            seen_turn2_messages.extend(messages)
        return AIMessage(content="已保持大小并继续提亮。")

    monkeypatch.setattr(
        "app.agent.react.get_planner", lambda: RunnableLambda(_model_invoke)
    )

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            r1 = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "放大1.5倍并提亮一点", "mode": "react"},
            )
            assert r1.status_code == status.HTTP_201_CREATED

            r2 = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "再亮一点，大小保持", "mode": "react"},  # ruff: ignore[ambiguous-unicode-character-string]
            )
            assert r2.status_code == status.HTTP_201_CREATED
    finally:
        app.dependency_overrides.clear()

    serialized = "\n".join(str(getattr(m, "content", "")) for m in seen_turn2_messages)
    assert "exposure:+0.20" in serialized
    assert "scale=(1.50,1.50)" in serialized
    assert "[ReAct execution:" in serialized
    assert "scale_layer" in serialized
    assert "adjust_color" in serialized
    assert "schema_version" not in serialized


@pytest.mark.asyncio
async def test_react_async_handoff_creates_one_step_plan_without_second_iteration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ReAct selecting remove_background hands off to a 1-step ExecutionPlan."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="handoff@example.com", password_hash="hash")
    session, rev0 = _make_session_fixture(user_id)
    db = _FakeModeDB([session], [rev0])

    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.publish_session_event", AsyncMock())
    monkeypatch.setattr(
        "app.services.plan_svc.QueueService.enqueue_tool_job", AsyncMock()
    )
    monkeypatch.setattr("app.services.plan_svc.ensure_queue_slot", AsyncMock())

    model_calls = 0

    def _invoke(_msgs: object) -> AIMessage:
        nonlocal model_calls
        model_calls += 1
        return AIMessage(
            content="",
            tool_calls=[{"id": "a1", "name": "remove_background", "args": {}}],
        )

    monkeypatch.setattr("app.agent.react.get_planner", lambda: RunnableLambda(_invoke))

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "去掉背景", "mode": "react"},
            )
            assert resp.status_code == status.HTTP_201_CREATED
            body = resp.json()
            assert model_calls == 1
            assert body["resolved_mode"] == "react"
            assert body["iterations"] == 1
            assert body["stop_reason"] == "async_handoff"
            assert body["plan"] is not None
            assert body["plan"]["status"] == "running"
            assert len(body["plan"]["dag_steps"]) == 1
            assert body["plan"]["dag_steps"][0]["tool_name"] == "remove_background"
            assert body["assistant_message"]["plan_id"] == body["plan"]["id"]
            assert len(db.tool_runs) == 1
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_react_second_iteration_failure_preserves_first_revision_and_no_orphan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Second-iteration failure keeps first revision and persists paired messages."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="fail2@example.com", password_hash="hash")
    session, rev0 = _make_session_fixture(user_id)
    db = _FakeModeDB([session], [rev0])

    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.publish_session_event", AsyncMock())

    responses = [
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
                    "args": {"x": 9999, "y": 0, "width": 100, "height": 100},
                }
            ],
        ),
    ]
    idx = 0

    def _invoke(_msgs: object) -> AIMessage:
        nonlocal idx
        msg = responses[idx]
        idx += 1
        return msg

    monkeypatch.setattr("app.agent.react.get_planner", lambda: RunnableLambda(_invoke))

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "先提亮再裁剪", "mode": "react"},
            )
            assert resp.status_code == status.HTTP_201_CREATED
            body = resp.json()
            assert body["resolved_mode"] == "react"
            assert body["iterations"] == 2
            assert body["stop_reason"] == "tool_failed"
            assert body["plan"] is None
            assert len(db.messages) == 2
            assert len(db.revisions) == 2
            assert session.current_revision_id != rev0.id
            assert body["assistant_message"]["revision_id"] == str(
                session.current_revision_id
            )
            meta = body["assistant_message"]["meta"]
            assert meta["stop_reason"] == "tool_failed"
            assert "error" in meta
            assert [item["status"] for item in meta["react_trace"]] == [
                "succeeded",
                "failed",
            ]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_agent_step_sse_publisher_and_stream_payload() -> None:
    """publish_agent_step emits agent_step payload streamed via SSE."""
    session_id = uuid.uuid4()
    message_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    entry = ReactTraceEntry(
        iteration=1,
        tool="adjust_color",
        params_summary={"exposure": 0.2},
        status="succeeded",
        revision_id=revision_id,
        revision_number=1,
        observation="adjust_color: rev #1; exposure=+0.20",
    )

    published: list[tuple[str, str]] = []

    class _FakeRedis:
        async def publish(self, channel: str, message: str) -> int:
            await asyncio.sleep(0)
            published.append((channel, message))
            return 1

    await publish_agent_step(
        cast("Any", _FakeRedis()),
        session_id=session_id,
        message_id=message_id,
        entry=entry,
    )
    assert len(published) == 1
    channel, raw_json = published[0]
    assert channel == f"session:{session_id}:events"
    payload = json.loads(raw_json)
    assert payload == {
        "event_type": "agent_step",
        "session_id": str(session_id),
        "turn_id": str(message_id),
        "message_id": str(message_id),
        "iteration": 1,
        "tool": "adjust_color",
        "status": "succeeded",
        "revision_id": str(revision_id),
        "revision_number": 1,
        "observation": "adjust_color: rev #1; exposure=+0.20",
    }

    mock_db = AsyncMock()
    runs_result = MagicMock()
    runs_result.scalars.return_value.all.return_value = []
    mock_db.execute.return_value = runs_result

    mock_pubsub = AsyncMock()
    mock_pubsub.get_message.side_effect = [
        {"type": "message", "data": raw_json},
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
        chunk = await gen.asend(None)
        assert chunk.startswith("event: agent_step\n")
        assert f'"message_id": "{message_id}"' in chunk
        assert '"tool": "adjust_color"' in chunk
        await gen.aclose()


@pytest.mark.asyncio
async def test_plan_reference_target_conflict_blocks_without_plan_or_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A plan that targets a different layer than the reference applies nothing."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="conflict@example.com", password_hash="hash")
    session, rev0 = _make_session_fixture(user_id)
    rev0.document = LayerDocument(
        canvas_width=1080,
        canvas_height=1080,
        active_layer_id="bg",
        layers=[
            LayerNode(id="l1", name="Base", role="base", z_index=0),
            LayerNode(id="person", name="人物", role="subject", z_index=1),
            LayerNode(id="bg", name="背景", role="background", z_index=2),
        ],
    ).model_dump(mode="json")
    seed = AgentMessage(
        id=uuid.uuid4(),
        session_id=session.id,
        role="assistant",
        content="Applied edit.",
        revision_id=rev0.id,
        meta={
            "mode": "react",
            "react_trace": [
                {
                    "iteration": 1,
                    "tool": "adjust_color",
                    "params_summary": {"layer_id": "person", "exposure": 0.2},
                    "status": "succeeded",
                    "revision_number": 1,
                }
            ],
        },
        created_at=datetime.now(UTC),
    )
    db = _FakeModeDB([session], [rev0])
    db.messages[seed.id] = seed
    planner_contexts: list[str] = []

    def wrong_target_planner(
        _goal: str, context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        planner_contexts.append(context)
        return PlannerOutcome(
            mode="plan",
            steps=[
                {
                    "tool": "adjust_color",
                    "params": {"layer_id": "bg", "exposure": 0.2},
                }
            ],
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", wrong_target_planner)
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
                json={"prompt": "再把它调亮一点"},
            )
            assert resp.status_code == status.HTTP_201_CREATED
            body = resp.json()
    finally:
        app.dependency_overrides.clear()

    assert body["plan"] is None
    assert body["resolved_mode"] == "plan"
    assert body["stop_reason"] == "validation_failed"
    assert body["assistant_message"]["meta"]["reference_blocked"] == "target_conflict"
    assert "没有应用任何修改" in body["assistant_message"]["content"]
    assert (
        planner_contexts[0].endswith(
            "reference target: person=人物(subject) adj={exposure:+0.20}; "
            "use layer_id=person for the referenced edit"
        )
        or "reference target: person=人物(subject)" in planner_contexts[0]
    )
    assert len(db.plans) == 0
    assert len(db.revisions) == 1
    assert len(db.messages) == 3
    assert session.current_revision_id == rev0.id


def _make_preset_session_fixture(
    user_id: uuid.UUID,
    *,
    active_layer_id: str | None = "l1",
    kind: Literal["raster", "text"] = "raster",
    locked: bool = False,
    contrast: float = 0.0,
) -> tuple[EditSession, Revision]:
    """Create a session whose active layer can be made ineligible for presets.

    Returns:
        Session and initial revision pair.
    """
    now = datetime.now(UTC)
    session_id = uuid.uuid4()
    layer = LayerNode(
        id="l1",
        name="Base",
        kind=kind,
        role="base",
        locked=locked,
    )
    layer.adjustments.contrast = contrast
    doc = LayerDocument(
        canvas_width=1080,
        canvas_height=1080,
        active_layer_id=active_layer_id,
        layers=[layer],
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
        title="Preset Session",
        current_revision_id=rev0.id,
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )
    return session, rev0


@pytest.mark.asyncio
async def test_style_preset_catalog_exposes_partial_recipes() -> None:
    """Catalog returns only the fields each recipe lists, with bounded values."""
    user = User(id=uuid.uuid4(), email="catalog@example.com", password_hash="hash")
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.get("/api/style-presets")
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == status.HTTP_200_OK
    presets = resp.json()["presets"]
    assert [preset["id"] for preset in presets] == [
        "japanese-fresh",
        "cinematic",
        "retro-film",
    ]
    japanese = presets[0]
    assert japanese["name_en"] == "Japanese Fresh"
    assert japanese["name_zh"] == "日系清新"
    assert japanese["adjustments"] == {
        "exposure": 0.1,
        "highlights": 0.2,
        "shadows": 0.15,
        "temperature": -0.15,
        "saturation": -0.1,
    }


@pytest.mark.asyncio
async def test_auto_preset_skips_planner_and_preserves_unlisted_adjustments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A standalone preset turn plans deterministically and keeps other fields."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="preset@example.com", password_hash="hash")
    session, rev0 = _make_preset_session_fixture(user_id, contrast=0.42)
    db = _FakeModeDB([session], [rev0])

    planner_goals: list[str] = []

    def _unexpected_planner(
        goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        planner_goals.append(goal)
        return PlannerOutcome(mode="unavailable")

    monkeypatch.setattr("app.agent.graph.plan_with_llm", _unexpected_planner)
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.publish_session_event", AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "调成日系清新"},
            )
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == status.HTTP_201_CREATED
    body = resp.json()
    assert planner_goals == []
    assert body["resolved_mode"] == "plan"
    assert body["plan"]["status"] == "completed"
    assert len(body["plan"]["dag_steps"]) == 1
    step = body["plan"]["dag_steps"][0]
    assert step["tool_name"] == "adjust_color"
    expected_patch = preset_patch(STYLE_PRESETS[0])
    assert step["input_params"] == {"layer_id": "active_layer", **expected_patch}

    latest = max(db.revisions.values(), key=lambda rev: rev.revision_number)
    saved = LayerDocument.model_validate(latest.document)
    adjustments = saved.layers[0].adjustments
    for name, value in expected_patch.items():
        assert getattr(adjustments, name) == pytest.approx(value)
    assert adjustments.contrast == pytest.approx(0.42)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("active_layer_id", "kind", "locked"),
    [
        (None, "raster", False),
        ("l1", "raster", True),
        ("l1", "text", False),
    ],
)
async def test_auto_preset_without_editable_raster_target_replies_without_plan(
    monkeypatch: pytest.MonkeyPatch,
    active_layer_id: str | None,
    kind: Literal["raster", "text"],
    locked: bool,
) -> None:
    """Ineligible active layers report the reason without a plan or revision."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="blocked@example.com", password_hash="hash")
    session, rev0 = _make_preset_session_fixture(
        user_id, active_layer_id=active_layer_id, kind=kind, locked=locked
    )
    db = _FakeModeDB([session], [rev0])

    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.publish_session_event", AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "调成日系清新"},
            )
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == status.HTTP_201_CREATED
    body = resp.json()
    assert body["resolved_mode"] == "clarify"
    assert body["plan"] is None
    assert body["stop_reason"] == "clarification"
    assert "栅格图层" in body["assistant_message"]["content"]
    assert len(db.plans) == 0
    assert len(db.revisions) == 1


@pytest.mark.asyncio
async def test_auto_compound_preset_prompt_keeps_full_text_for_planner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A compound request is not reduced to the preset's single step."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="compound@example.com", password_hash="hash")
    session, rev0 = _make_preset_session_fixture(user_id)
    db = _FakeModeDB([session], [rev0])

    planner_goals: list[str] = []

    def _capturing_planner(
        goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        planner_goals.append(goal)
        return PlannerOutcome(
            mode="plan",
            steps=[
                {
                    "tool": "adjust_color",
                    "params": {"layer_id": "active_layer", "temperature": -0.15},
                }
            ],
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", _capturing_planner)
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.publish_session_event", AsyncMock())

    prompt = "调成日系清新，然后去背景"  # ruff: ignore[ambiguous-unicode-character-string]
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": prompt},
            )
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == status.HTTP_201_CREATED
    assert planner_goals == [prompt]
    assert resp.json()["user_message"]["content"] == prompt


@pytest.mark.asyncio
async def test_explicit_plan_mode_keeps_planner_for_preset_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit plan selection bypasses the deterministic preset shortcut."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="explicit@example.com", password_hash="hash")
    session, rev0 = _make_preset_session_fixture(user_id)
    db = _FakeModeDB([session], [rev0])

    planner_goals: list[str] = []

    def _capturing_planner(
        goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        planner_goals.append(goal)
        return PlannerOutcome(
            mode="plan",
            steps=[
                {
                    "tool": "adjust_color",
                    "params": {"layer_id": "active_layer", "exposure": 0.1},
                }
            ],
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", _capturing_planner)
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.publish_session_event", AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "调成日系清新", "mode": "plan"},
            )
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == status.HTTP_201_CREATED
    assert planner_goals == ["调成日系清新"]


class _InMemoryLockRedis:
    """Minimal async Redis stand-in supporting SET NX/EX, GET, DEL, and Lua eval."""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.eval_calls: list[tuple[str, int, tuple[object, ...]]] = []

    async def set(
        self,
        key: str,
        value: str,
        *,
        nx: bool = False,
        ex: int | None = None,
    ) -> bool:
        _ = ex
        await asyncio.sleep(0)
        if nx and key in self.store:
            return False
        self.store[key] = value
        return True

    async def get(self, key: str) -> bytes | None:
        await asyncio.sleep(0)
        val = self.store.get(key)
        return val.encode("utf-8") if val is not None else None

    async def delete(self, key: str) -> int:
        await asyncio.sleep(0)
        return 1 if self.store.pop(key, None) is not None else 0

    async def eval(self, script: str, numkeys: int, *keys_and_args: object) -> int:
        await asyncio.sleep(0)
        self.eval_calls.append((script, numkeys, keys_and_args))
        key = str(keys_and_args[0])
        owner = str(keys_and_args[1])
        if self.store.get(key) != owner:
            return 0
        if "DEL" in script:
            self.store.pop(key, None)
            return 1
        if "EXPIRE" in script:
            return 1
        return 0


@pytest.mark.asyncio
async def test_session_turn_lock_renews_and_releases_with_owner_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Session turn lock renews via Lua, rejects contention, and deletes on exit."""
    from app.services.agent_svc import AgentTurnConflictError, session_turn_lock

    fake_redis = _InMemoryLockRedis()
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: fake_redis)
    session_id = uuid.uuid4()
    lock_key = f"lock:agent_turn:{session_id}"

    async with session_turn_lock(
        session_id, ttl_seconds=60, renew_interval_seconds=0.02
    ):
        assert lock_key in fake_redis.store
        await asyncio.sleep(0.05)
        with pytest.raises(AgentTurnConflictError):
            async with session_turn_lock(session_id):
                pass

    assert lock_key not in fake_redis.store
    assert any("EXPIRE" in call[0] for call in fake_redis.eval_calls)
    assert any("DEL" in call[0] for call in fake_redis.eval_calls)


@pytest.mark.asyncio
async def test_api_concurrent_turn_returns_409_conflict_without_db_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent turn on the same session returns HTTP 409 agent.turn_in_progress."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="lock@example.com", password_hash="hash")
    session, rev0 = _make_preset_session_fixture(user_id)
    db = _FakeModeDB([session], [rev0])
    fake_redis = _InMemoryLockRedis()

    entered = asyncio.Event()
    release = asyncio.Event()

    async def _slow_planner(
        goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        _ = goal, history
        entered.set()
        await release.wait()
        return PlannerOutcome(
            mode="plan",
            steps=[
                {
                    "tool": "adjust_color",
                    "params": {"layer_id": "active_layer", "exposure": 0.1},
                }
            ],
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", _slow_planner)
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: fake_redis)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.publish_session_event", AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            first_task = asyncio.create_task(
                client.post(
                    f"/api/sessions/{session.id}/agent/turns",
                    json={"prompt": "提高曝光", "mode": "plan"},
                )
            )
            await entered.wait()
            second_resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "再次提高曝光", "mode": "plan"},
            )
            release.set()
            first_resp = await first_task
    finally:
        app.dependency_overrides.clear()

    assert first_resp.status_code == status.HTTP_201_CREATED
    assert second_resp.status_code == status.HTTP_409_CONFLICT
    assert second_resp.json()["error_code"] == "agent.turn_in_progress"
    assert len(db.messages) == 2
    assert len(db.plans) == 1


@pytest.mark.asyncio
async def test_api_idempotency_key_replays_completed_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reusing an Idempotency-Key replays the cached AgentTurnResponse."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="idemp@example.com", password_hash="hash")
    session, rev0 = _make_preset_session_fixture(user_id)
    db = _FakeModeDB([session], [rev0])
    fake_redis = _InMemoryLockRedis()

    call_count = 0

    async def _counting_planner(
        goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        nonlocal call_count
        _ = goal, history
        await asyncio.sleep(0)
        call_count += 1
        return PlannerOutcome(
            mode="plan",
            steps=[
                {
                    "tool": "adjust_color",
                    "params": {"layer_id": "active_layer", "exposure": 0.2},
                }
            ],
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", _counting_planner)
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(
        "app.services.agent_svc._get_cache_redis_client", lambda: fake_redis
    )
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.publish_session_event", AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            headers = {"Idempotency-Key": "turn-req-001"}
            resp1 = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "提高亮度", "mode": "plan"},
                headers=headers,
            )
            resp2 = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "提高亮度", "mode": "plan"},
                headers=headers,
            )
    finally:
        app.dependency_overrides.clear()

    assert resp1.status_code == status.HTTP_201_CREATED
    assert resp2.status_code == status.HTTP_201_CREATED
    assert resp1.json() == resp2.json()
    assert call_count == 1
    assert len(db.messages) == 2


@pytest.mark.asyncio
async def test_api_idempotency_key_in_progress_returns_409_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Duplicate Idempotency-Key while first turn is in progress returns HTTP 409."""
    from app.services.agent_svc import _idempotency_redis_key

    user_id = uuid.uuid4()
    user = User(id=user_id, email="idemp-409@example.com", password_hash="hash")
    session, rev0 = _make_preset_session_fixture(user_id)
    db = _FakeModeDB([session], [rev0])
    fake_redis = _InMemoryLockRedis()

    redis_key = _idempotency_redis_key(session.id, "dup-in-progress")
    fake_redis.store[redis_key] = json.dumps({"state": "in_progress"})

    monkeypatch.setattr(
        "app.services.agent_svc._get_cache_redis_client", lambda: fake_redis
    )
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "提高亮度", "mode": "plan"},
                headers={"Idempotency-Key": "dup-in-progress"},
            )
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == status.HTTP_409_CONFLICT
    assert resp.json()["error_code"] == "agent.turn_in_progress"
    assert len(db.messages) == 0


@pytest.mark.asyncio
async def test_api_idempotency_key_released_on_error_allows_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 422 failure deletes the in_progress idempotency marker so retry succeeds."""
    from app.agent.graph import PlanInstructionUnrecognizedError

    user_id = uuid.uuid4()
    user = User(id=user_id, email="idemp-retry@example.com", password_hash="hash")
    session, rev0 = _make_preset_session_fixture(user_id)
    db = _FakeModeDB([session], [rev0])
    fake_redis = _InMemoryLockRedis()

    attempts = 0

    async def _flaky_planner(
        goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        nonlocal attempts
        _ = history
        await asyncio.sleep(0)
        attempts += 1
        if attempts == 1:
            raise PlanInstructionUnrecognizedError(goal)
        return PlannerOutcome(
            mode="plan",
            steps=[
                {
                    "tool": "adjust_color",
                    "params": {"layer_id": "active_layer", "exposure": 0.15},
                }
            ],
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", _flaky_planner)
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(
        "app.services.agent_svc._get_cache_redis_client", lambda: fake_redis
    )
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.publish_session_event", AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            headers = {"Idempotency-Key": "retry-key-001"}
            resp1 = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "提高亮度", "mode": "plan"},
                headers=headers,
            )
            resp2 = await client.post(
                f"/api/sessions/{session.id}/agent/turns",
                json={"prompt": "提高亮度", "mode": "plan"},
                headers=headers,
            )
    finally:
        app.dependency_overrides.clear()

    assert resp1.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
    assert resp2.status_code == status.HTTP_201_CREATED
    assert attempts == 2


@pytest.mark.asyncio
async def test_api_idempotency_key_released_on_cancellation_allows_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancelling create_agent_turn releases the in_progress key via asyncio.shield."""
    from app.api.agent import create_agent_turn
    from app.schemas.agent import CreateAgentTurnRequest
    from app.services.agent_svc import _idempotency_redis_key

    user_id = uuid.uuid4()
    user = User(id=user_id, email="idemp-cancel@example.com", password_hash="hash")
    session, rev0 = _make_preset_session_fixture(user_id)
    db = _FakeModeDB([session], [rev0])
    fake_redis = _InMemoryLockRedis()

    started = asyncio.Event()

    async def _cancellable_create_turn(*_args: object, **_kwargs: object) -> object:
        started.set()
        await asyncio.sleep(60)
        raise AssertionError("should have been cancelled")

    monkeypatch.setattr("app.api.agent.create_turn", _cancellable_create_turn)
    monkeypatch.setattr(
        "app.services.agent_svc._get_cache_redis_client", lambda: fake_redis
    )

    task = asyncio.create_task(
        create_agent_turn(
            session_id=session.id,
            payload=CreateAgentTurnRequest(prompt="提高亮度", mode="plan"),
            idempotency_key="cancel-key-001",
            session=session,
            current_user=user,
            db=cast("Any", db),
        )
    )
    await started.wait()
    redis_key = _idempotency_redis_key(session.id, "cancel-key-001")
    assert redis_key in fake_redis.store

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert redis_key not in fake_redis.store


@pytest.mark.asyncio
async def test_clarify_turn_skips_observe_canvas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Clarify mode skips load_planner_canvas_context / observe_canvas completely."""
    from app.agent.mode_router import ClarificationResult

    user_id = uuid.uuid4()
    user = User(id=user_id, email="clarify-skip@example.com", password_hash="hash")
    session, rev0 = _make_preset_session_fixture(user_id)
    db = _FakeModeDB([session], [rev0])

    async def _forbid_observe(*_args: object, **_kwargs: object) -> object:
        await asyncio.sleep(0)
        raise AssertionError("clarify turn must not call load_planner_canvas_context")

    captured_contexts: list[str] = []

    async def _fake_clarify(
        _prompt: str,
        canvas_context: str = "",
        *,
        history: object = None,
    ) -> ClarificationResult:
        _ = history
        await asyncio.sleep(0)
        captured_contexts.append(canvas_context)
        return ClarificationResult(
            reply_text="Which style do you prefer?",
            suggestions=["Warm film", "Cool clean"],
            used_fallback=False,
        )

    monkeypatch.setattr(
        "app.services.agent_svc.load_planner_canvas_context", _forbid_observe
    )
    monkeypatch.setattr("app.services.agent_svc.clarify_instruction", _fake_clarify)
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
                json={"prompt": "帮我修一下"},
            )
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["resolved_mode"] == "clarify"
    assert len(captured_contexts) == 1
    assert "canvas " in captured_contexts[0]
