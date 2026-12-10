"""Regression tests for the `revision_updated` announcement of every writer."""

# ruff: file-ignore[any-type]

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock
import uuid

from fastapi import status
import httpx
import pytest

from app.api.auth import get_current_user
from app.core.database import get_db_session
from app.main import app
from app.models.plan import ExecutionPlan
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.models.user import User
from app.schemas.layer_doc import LayerDocument, LayerNode
from app.services.agent_svc import _DbReactRuntime
from app.services.plan_svc import PlanService
from app.worker.worker import ASYNC_TOOL_HANDLERS, _commit_new_revision


def _user(user_id: uuid.UUID) -> User:
    """Build an authenticated user.

    Args:
        user_id: User UUID.

    Returns:
        User row.
    """
    return User(
        id=user_id,
        email="{{EMAIL_revision_announce}}",
        password_hash="hash",
        created_at=datetime.now(UTC),
    )


def _document() -> LayerDocument:
    """Build a single-layer document.

    Returns:
        LayerDocument with one raster layer.
    """
    return LayerDocument(
        canvas_width=64,
        canvas_height=64,
        active_layer_id="l1",
        layers=[LayerNode(id="l1", name="Base", role="base")],
    )


def _state() -> tuple[EditSession, Revision, User]:
    """Build a session, its revision, and the owning user.

    Returns:
        Session, revision, and user rows.
    """
    now = datetime.now(UTC)
    user_id, session_id, revision_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Announce",
        current_revision_id=revision_id,
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )
    revision = Revision(
        id=revision_id,
        session_id=session_id,
        revision_number=0,
        document=_document().model_dump(mode="json"),
        action_summary="Init",
        created_at=now,
    )
    return session, revision, _user(user_id)


def _db_for(session: EditSession, revision: Revision) -> AsyncMock:
    """Build a session double resolving the test rows.

    Args:
        session: Session to return from `get`.
        revision: Revision to return from `get`.

    Returns:
        Async session double.
    """

    async def _get(entity: type[object], _pk: object, **_kwargs: object) -> object:
        await asyncio.sleep(0)
        if entity is EditSession:
            return session
        if entity is Revision:
            return revision
        return None

    db = AsyncMock()
    db.get.side_effect = _get
    result = MagicMock()
    result.scalar_one_or_none.return_value = revision
    result.scalars.return_value.all.return_value = [revision]
    db.execute.return_value = result
    db.scalar.return_value = 0
    return db


@pytest.mark.asyncio
async def test_session_patch_announces_one_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A PATCH that commits a document announces exactly one revision."""
    session, revision, user = _state()
    db = _db_for(session, revision)
    spy = AsyncMock()
    monkeypatch.setattr("app.api.sessions.publish_revision_updated", spy)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.patch(
                f"/api/sessions/{session.id}",
                json={
                    "document": _document().model_dump(mode="json"),
                    "base_revision_id": str(revision.id),
                    "action_summary": "Edit",
                },
            )
        assert response.status_code == status.HTTP_200_OK
        assert spy.await_count == 1
        assert spy.await_args is not None
        assert (
            str(spy.await_args.args[2].id) == response.json()["current_revision"]["id"]
        )
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_session_revert_announces_one_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A revert that commits a forward revision announces exactly one revision."""
    session, revision, user = _state()
    db = _db_for(session, revision)
    spy = AsyncMock()
    monkeypatch.setattr("app.api.sessions.publish_revision_updated", spy)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.post(
                f"/api/sessions/{session.id}/revisions/{revision.id}/revert"
            )
        assert response.status_code == status.HTTP_200_OK
        assert spy.await_count == 1
        assert spy.await_args is not None
        assert (
            str(spy.await_args.args[2].id) == response.json()["current_revision"]["id"]
        )
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_worker_completion_announces_one_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A worker run that commits a revision announces exactly one revision."""
    now = datetime.now(UTC)
    run_id, session_id = uuid.uuid4(), uuid.uuid4()
    run = ToolRun(
        id=run_id,
        session_id=session_id,
        tool_name="remove_background",
        input_params={},
        status="queued",
        progress=0,
    )
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="worker",
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )
    new_rev = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=1,
        document=_document().model_dump(mode="json"),
        action_summary="Done",
        created_at=now,
    )
    db = AsyncMock()
    query_result = MagicMock()
    query_result.scalar_one_or_none.return_value = run
    db.execute.return_value = query_result

    async def _get(entity: type[object], _pk: object, **_kwargs: object) -> object:
        await asyncio.sleep(0)
        return session if entity is EditSession else new_rev

    db.get.side_effect = _get
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = db
    spy = AsyncMock()
    monkeypatch.setattr("app.worker.worker.publish_revision_updated", spy)
    monkeypatch.setattr(
        "app.worker.worker.commit_revision", AsyncMock(return_value=new_rev)
    )

    async def handler(ctx: Any) -> None:
        await _commit_new_revision(ctx, "Done")

    monkeypatch.setitem(ASYNC_TOOL_HANDLERS, "remove_background", handler)

    result = await execute_worker(factory, session_id, run_id, run)

    assert result["status"] == "succeeded"
    assert spy.await_count == 1
    assert spy.await_args is not None
    assert spy.await_args.args[2].id == new_rev.id


async def execute_worker(
    factory: MagicMock,
    session_id: uuid.UUID,
    run_id: uuid.UUID,
    run: ToolRun,
) -> dict[str, Any]:
    """Run the worker job with the supplied session factory.

    Args:
        factory: Session factory double.
        session_id: Session UUID.
        run_id: Run UUID.
        run: Run row.

    Returns:
        Job result.
    """
    from app.worker.worker import execute_tool_job

    return await execute_tool_job(
        {
            "redis": AsyncMock(),
            "db_session_factory": factory,
            "vision_provider": AsyncMock(),
        },
        str(session_id),
        str(run_id),
        run.tool_name,
        {},
    )


@pytest.mark.asyncio
async def test_react_commit_announces_one_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A ReAct document commit announces exactly one revision."""
    now = datetime.now(UTC)
    session_id = uuid.uuid4()
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="react",
        created_at=now,
        updated_at=now,
    )
    new_rev = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=1,
        document=_document().model_dump(mode="json"),
        action_summary="Tool",
        created_at=now,
    )
    db = AsyncMock()
    db.get.return_value = session

    async def _context(*_args: Any, **_kwargs: Any) -> tuple[str, None]:
        await asyncio.sleep(0)
        return "canvas", None

    monkeypatch.setattr(
        "app.services.agent_svc.commit_revision", AsyncMock(return_value=new_rev)
    )
    monkeypatch.setattr(
        "app.services.agent_svc.load_canvas_observation_context", _context
    )
    spy = AsyncMock()
    monkeypatch.setattr("app.services.agent_svc.publish_revision_updated", spy)
    runtime = _DbReactRuntime(
        db,
        session_id=session_id,
        message_id=uuid.uuid4(),
        include_selection=False,
    )

    await runtime.commit_document(
        document=_document(),
        base_revision_id=None,
        action_summary="Tool",
    )

    assert spy.await_count == 1
    assert spy.await_args is not None
    assert spy.await_args.args[2].id == new_rev.id
    # One commit for the revision, one to release the context-read connection.
    assert db.commit.await_count == 2


@pytest.mark.asyncio
async def test_plan_sync_step_announces_one_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A synchronous plan step announces exactly one revision."""
    now = datetime.now(UTC)
    session_id, revision_id = uuid.uuid4(), uuid.uuid4()
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="plan",
        current_revision_id=revision_id,
        created_at=now,
        updated_at=now,
    )
    revision = Revision(
        id=revision_id,
        session_id=session_id,
        revision_number=0,
        document=_document().model_dump(mode="json"),
        created_at=now,
    )
    plan = ExecutionPlan(
        id=uuid.uuid4(),
        session_id=session_id,
        user_prompt="flip",
        status="running",
        base_revision_id=revision_id,
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "flip_horizontal",
                "input_params": {},
                "depends_on": [],
                "status": "pending",
            }
        ],
    )
    db = _db_for(session, revision)
    db.execute.return_value.scalar_one_or_none.return_value = plan
    committed = MagicMock(id=uuid.uuid4())
    spy = AsyncMock()
    monkeypatch.setattr(
        "app.services.plan_svc.ensure_session_execution_slot", AsyncMock()
    )
    monkeypatch.setattr(
        "app.services.plan_svc.commit_revision", AsyncMock(return_value=committed)
    )
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.plan_svc.publish_revision_updated", spy)

    await PlanService.advance_plan(plan, db)

    assert spy.await_count == 1
    assert spy.await_args is not None
    assert spy.await_args.args[2] is committed
