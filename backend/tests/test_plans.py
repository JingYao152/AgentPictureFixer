"""Integration tests for multi-step DAG planning and HITL confirmation endpoints."""

from __future__ import annotations

from datetime import UTC, datetime
import json
from typing import TYPE_CHECKING, Any, cast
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
from app.models.user import User
import app.services.plan_svc as plan_svc_module

if TYPE_CHECKING:
    from collections.abc import Generator


@pytest.fixture(autouse=True)
def mock_session_admission(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep plan API tests independent of the live session admission gate.

    Args:
        monkeypatch: Pytest patching helper.
    """
    monkeypatch.setattr(plan_svc_module, "ensure_session_execution_slot", AsyncMock())


@pytest.fixture(autouse=True)
def mock_redis_in_plans() -> Generator[None]:
    """Mock Redis client in plan service to prevent connection errors during tests.

    Yields:
        Control to test execution with mocked redis client.
    """
    mock_redis = AsyncMock()
    orig = plan_svc_module.get_redis_client
    plan_svc_module.get_redis_client = lambda: mock_redis
    yield
    plan_svc_module.get_redis_client = orig


@pytest.mark.asyncio
async def test_create_multi_step_plan_pending_confirm() -> None:
    """Verify multi-step prompt enters pending_confirm status waiting for HITL."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="{{EMAIL_s61euk0a}}",
        password_hash="mock_hash",
        created_at=now,
    )
    sess_id = uuid.uuid4()
    session = EditSession(
        id=sess_id,
        user_id=user_id,
        title="Plan Session",
        created_at=now,
        updated_at=now,
    )

    mock_db = AsyncMock()
    mock_db.get.return_value = session

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/sessions/{sess_id}/plans",
                json={"prompt": "去背景然后水平翻转再调亮"},
            )
            assert resp.status_code == status.HTTP_201_CREATED
            data = resp.json()
            assert data["status"] == "pending_confirm"
            assert len(data["dag_steps"]) == 3
            assert data["session_id"] == str(sess_id)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_confirm_and_execute_multi_step_plan() -> None:
    """Verify confirming a pending_confirm plan executes all steps to completion."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="{{EMAIL_5vvd03g9}}",
        password_hash="mock_hash",
        created_at=now,
    )
    sess_id = uuid.uuid4()
    plan_id = uuid.uuid4()
    session = EditSession(
        id=sess_id,
        user_id=user_id,
        title="Plan Session",
        created_at=now,
        updated_at=now,
    )
    plan = ExecutionPlan(
        id=plan_id,
        session_id=sess_id,
        user_prompt="水平翻转并且调亮",
        status="pending_confirm",
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "flip_horizontal",
                "input_params": {},
                "depends_on": [],
                "status": "pending",
            },
            {
                "step_id": "step_2",
                "tool_name": "adjust_color",
                "input_params": {"layer_id": "l1", "exposure": 0.2},
                "depends_on": ["step_1"],
                "status": "pending",
            },
        ],
        created_at=now,
    )

    mock_db = AsyncMock()

    plan_result = MagicMock()
    plan_result.scalar_one_or_none.return_value = plan
    mock_db.execute.return_value = plan_result
    session.current_revision_id = uuid.uuid4()
    revision = Revision(
        id=session.current_revision_id,
        session_id=sess_id,
        revision_number=0,
        document={
            "schema_version": "1.0",
            "canvas_width": 512,
            "canvas_height": 512,
            "active_layer_id": "l1",
            "layers": [
                {
                    "id": "l1",
                    "name": "Base",
                    "kind": "raster",
                    "role": "base",
                    "asset_id": str(uuid.uuid4()),
                    "z_index": 0,
                }
            ],
        },
        created_at=now,
    )
    mock_db.get.side_effect = lambda model, *_args, **_kwargs: (
        session if model is EditSession else revision
    )

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/sessions/{sess_id}/plans/{plan_id}/confirm",
                json={"confirmed": True},
            )
            assert resp.status_code == status.HTTP_200_OK
            data = resp.json()
            assert data["status"] == "completed"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_cancel_plan() -> None:
    """Verify cancelling a plan updates status to cancelled."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="{{EMAIL_s48l3q0k}}",
        password_hash="mock_hash",
        created_at=now,
    )
    sess_id = uuid.uuid4()
    plan_id = uuid.uuid4()
    plan = ExecutionPlan(
        id=plan_id,
        session_id=sess_id,
        user_prompt="Test",
        status="pending_confirm",
        dag_steps=[],
        created_at=now,
    )

    mock_db = AsyncMock()
    plan_result = MagicMock()
    plan_result.scalar_one_or_none.return_value = plan
    mock_db.execute.return_value = plan_result

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/sessions/{sess_id}/plans/{plan_id}/cancel",
            )
            assert resp.status_code == status.HTTP_200_OK
            data = resp.json()
            assert data["status"] == "cancelled"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_executed_plan_persists_json_safe_document() -> None:
    """A plan step must persist a JSON-serializable document carrying asset UUIDs."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    sess_id = uuid.uuid4()
    plan_id = uuid.uuid4()
    rev0_id = uuid.uuid4()

    test_user = User(
        id=user_id,
        email="{{EMAIL_2m0eqvdx}}",
        password_hash="mock_hash",
        created_at=now,
    )
    session = EditSession(
        id=sess_id,
        user_id=user_id,
        title="Plan Session",
        current_revision_id=rev0_id,
        created_at=now,
        updated_at=now,
    )
    rev0 = Revision(
        id=rev0_id,
        session_id=sess_id,
        revision_number=0,
        document={
            "schema_version": "1.0",
            "canvas_width": 512,
            "canvas_height": 512,
            "active_layer_id": "l1",
            "layers": [
                {
                    "id": "l1",
                    "name": "Base",
                    "kind": "raster",
                    "role": "base",
                    "asset_id": str(asset_id),
                    "z_index": 0,
                }
            ],
        },
        created_at=now,
    )
    plan = ExecutionPlan(
        id=plan_id,
        session_id=sess_id,
        user_prompt="水平翻转",
        status="pending_confirm",
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "flip_horizontal",
                "input_params": {},
                "depends_on": [],
                "status": "pending",
            }
        ],
        created_at=now,
    )

    mock_db = AsyncMock()

    def result_for(value: object) -> MagicMock:
        result = MagicMock()
        result.scalar_one_or_none.return_value = value
        return result

    mock_db.execute.return_value = result_for(plan)
    mock_db.get.side_effect = lambda model, *_args, **_kwargs: (
        session if model is EditSession else rev0
    )

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/sessions/{sess_id}/plans/{plan_id}/confirm",
                json={"confirmed": True},
            )
            assert resp.status_code == status.HTTP_200_OK
            assert resp.json()["status"] == "completed"

        created_rev = next(
            call.args[0]
            for call in mock_db.add.call_args_list
            if isinstance(call.args[0], Revision)
        )
        # A raw UUID here would break the JSONB encoder on commit.
        assert json.loads(json.dumps(created_rev.document))
        assert created_rev.document["layers"][0]["asset_id"] == str(asset_id)
        assert created_rev.document["layers"][0]["transform"]["flip_x"] is True
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_list_plans_checks_ownership_and_orders_newest_first() -> None:
    """Only an owned session can list its plans, ordered by creation time."""
    now = datetime.now(UTC)
    user_id, session_id = uuid.uuid4(), uuid.uuid4()
    user = User(id=user_id, email="list@example.com", password_hash="hash")
    session = EditSession(id=session_id, user_id=user_id, title="Session")
    plans = [
        ExecutionPlan(
            id=uuid.uuid4(),
            session_id=session_id,
            user_prompt="test",
            status="pending_confirm",
            dag_steps=[],
            created_at=now,
        )
    ]
    db = AsyncMock()
    db.get.return_value = session
    db.execute.return_value = MagicMock()
    db.execute.return_value.scalars.return_value.all.return_value = plans
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.get(f"/api/sessions/{session_id}/plans")
            assert response.status_code == 200
            assert response.json()[0]["id"] == str(plans[0].id)
            query = str(db.execute.await_args.args[0])
            assert "execution_plans.session_id =" in query
            assert "execution_plans.created_at DESC" in query
            db.execute.reset_mock()
            session.user_id = uuid.uuid4()
            response = await client.get(f"/api/sessions/{session_id}/plans")
            assert response.status_code == 404
            db.execute.assert_not_awaited()
            db.get.return_value = None
            assert (
                await client.get(f"/api/sessions/{session_id}/plans")
            ).status_code == 404
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action", "initial_status", "payload", "method", "result_status"),
    [
        ("confirm", "pending_confirm", {"confirmed": True}, "confirm_plan", "running"),
        (
            "confirm",
            "pending_confirm",
            {"confirmed": False},
            "cancel_plan",
            "cancelled",
        ),
        ("cancel", "queued", None, "cancel_plan", "cancelled"),
        ("retry", "failed", None, "retry_plan", "running"),
    ],
)
async def test_plan_actions_delegate_to_service(
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    initial_status: str,
    payload: dict[str, bool] | None,
    method: str,
    result_status: str,
) -> None:
    """Each action dispatches the owned plan to the matching lifecycle method."""
    user_id, session_id, plan_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    user = User(id=user_id, email="actions@example.com", password_hash="hash")
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        user_prompt="test",
        status=initial_status,
        dag_steps=[],
        created_at=datetime.now(UTC),
    )
    db = AsyncMock()
    db.execute.return_value = MagicMock()
    db.execute.return_value.scalar_one_or_none.return_value = plan

    def update_plan(plan_arg: ExecutionPlan, _db: object) -> ExecutionPlan:
        plan_arg.status = result_status
        return plan_arg

    service = AsyncMock(side_effect=update_plan)
    monkeypatch.setattr(plan_svc_module.PlanService, method, service, raising=False)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.post(
                f"/api/sessions/{session_id}/plans/{plan_id}/{action}", json=payload
            )
            assert response.status_code == 200
            assert response.json()["status"] == result_status
            service.assert_awaited_once_with(plan, db)
            query = db.execute.await_args.args[0]
            compiled = query.compile()
            assert user_id in compiled.params.values()
            assert session_id in compiled.params.values()
            assert plan_id in compiled.params.values()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["confirm", "cancel", "retry"])
async def test_plan_actions_reject_missing_or_inaccessible_plan(action: str) -> None:
    """An inaccessible plan is indistinguishable from a missing plan."""
    user = User(id=uuid.uuid4(), email="owner@example.com", password_hash="hash")
    db = AsyncMock()
    db.execute.return_value = MagicMock()
    db.execute.return_value.scalar_one_or_none.return_value = None
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.post(
                f"/api/sessions/{uuid.uuid4()}/plans/{uuid.uuid4()}/{action}",
                json={"confirmed": True} if action == "confirm" else None,
            )
            assert response.status_code == 404
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action", "plan_status"),
    [("confirm", "running"), ("cancel", "completed"), ("retry", "running")],
)
async def test_plan_actions_reject_invalid_status(
    action: str, plan_status: str
) -> None:
    """Lifecycle requests cannot operate on incompatible plan statuses."""
    user = User(id=uuid.uuid4(), email="status@example.com", password_hash="hash")
    plan = ExecutionPlan(status=plan_status)
    db = AsyncMock()
    db.execute.return_value = MagicMock()
    db.execute.return_value.scalar_one_or_none.return_value = plan
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.post(
                f"/api/sessions/{uuid.uuid4()}/plans/{uuid.uuid4()}/{action}",
                json={"confirmed": True} if action == "confirm" else None,
            )
            assert response.status_code == 400
            assert response.json()["error_code"] == "plan.invalid_status"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_retry_without_failed_step_returns_invalid_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed plan without a retryable step produces a stable client error."""
    user = User(id=uuid.uuid4(), email="retry@example.com", password_hash="hash")
    plan = ExecutionPlan(status="failed")
    db = AsyncMock()
    db.execute.return_value = MagicMock()
    db.execute.return_value.scalar_one_or_none.return_value = plan
    monkeypatch.setattr(
        plan_svc_module.PlanService,
        "retry_plan",
        AsyncMock(side_effect=plan_svc_module.PlanNotRetryableError("No failed step")),
    )
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.post(
                f"/api/sessions/{uuid.uuid4()}/plans/{uuid.uuid4()}/retry"
            )
            assert response.status_code == 400
            assert response.json()["error_code"] == "plan.invalid_status"
    finally:
        app.dependency_overrides.clear()
