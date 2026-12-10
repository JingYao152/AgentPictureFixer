"""计划失败与重试的回归测试."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock
import uuid

import pytest

from app.models.plan import ExecutionPlan
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.services.plan_svc import PlanService


@pytest.fixture(autouse=True)
def _admit_plan_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep failure-path tests independent of the live admission gate.

    Args:
        monkeypatch: Pytest patching helper.
    """
    monkeypatch.setattr(
        "app.services.plan_svc.ensure_session_execution_slot", AsyncMock()
    )


@pytest.mark.asyncio
async def test_failed_worker_blocks_downstream_and_retry_requeues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """失败步骤阻止后续步骤; 重试保留已完成步骤并重新入队."""
    session_id, plan_id, run_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    run = ToolRun(
        id=run_id,
        session_id=session_id,
        plan_id=plan_id,
        tool_name="generate_image",
        input_params={"prompt": "x"},
        status="failed",
    )
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        user_prompt="test",
        status="running",
        dag_steps=[
            {
                "step_id": "a",
                "tool_name": "crop_canvas",
                "input_params": {},
                "depends_on": [],
                "status": "succeeded",
            },
            {
                "step_id": "b",
                "tool_name": "generate_image",
                "input_params": {"prompt": "x"},
                "depends_on": ["a"],
                "status": "queued",
                "run_id": str(run_id),
            },
            {
                "step_id": "c",
                "tool_name": "crop_canvas",
                "input_params": {},
                "depends_on": ["b"],
                "status": "pending",
            },
        ],
    )
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = plan
    db.execute.return_value = result
    db.get.return_value = EditSession(id=session_id, user_id=uuid.uuid4(), title="test")
    db.add = MagicMock()
    db.scalar.return_value = 0
    enqueue = AsyncMock()
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.plan_svc.QueueService.enqueue_tool_job", enqueue)

    await PlanService.advance_after_tool_run(db, run)
    assert plan.status == "failed"
    assert plan.error_message == "generate_image: Task execution failed"
    assert plan.dag_steps[1]["error_message"] == "Task execution failed"
    assert [step["status"] for step in plan.dag_steps] == [
        "succeeded",
        "failed",
        "pending",
    ]
    enqueue.assert_not_awaited()

    await PlanService.retry_plan(plan, db)
    assert plan.status == "running"
    assert plan.error_message is None
    assert plan.dag_steps[1].get("error_message") is None
    assert [step["status"] for step in plan.dag_steps] == [
        "succeeded",
        "queued",
        "pending",
    ]
    assert plan.dag_steps[1]["run_id"] != str(run_id)
    enqueue.assert_awaited_once()


@pytest.mark.asyncio
async def test_uncertain_enqueue_stays_queued(monkeypatch: pytest.MonkeyPatch) -> None:
    """入队结果不确定时保留持久化任务以便对账重试."""
    session_id, plan_id = uuid.uuid4(), uuid.uuid4()
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        user_prompt="test",
        status="running",
        dag_steps=[
            {
                "step_id": "a",
                "tool_name": "generate_image",
                "input_params": {"prompt": "x"},
                "depends_on": [],
                "status": "pending",
            },
        ],
    )
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = plan
    db.execute.return_value = result
    db.get.return_value = EditSession(id=session_id, user_id=uuid.uuid4(), title="test")
    db.add = MagicMock()
    db.scalar.return_value = 0
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr(
        "app.services.plan_svc.QueueService.enqueue_tool_job",
        AsyncMock(side_effect=ConnectionError("reply lost")),
    )

    await PlanService.advance_plan(plan, db)
    assert plan.status == "running"
    assert plan.dag_steps[0]["status"] == "queued"
    assert plan.dag_steps[0]["run_id"]


@pytest.mark.asyncio
async def test_publish_failure_does_not_block_plan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """通知不可用时仍继续执行已持久化计划."""
    session_id = uuid.uuid4()
    plan = ExecutionPlan(
        id=uuid.uuid4(),
        session_id=session_id,
        user_prompt="test",
        status="running",
        dag_steps=[
            {
                "step_id": "a",
                "tool_name": "generate_image",
                "input_params": {"prompt": "x"},
                "depends_on": [],
                "status": "pending",
            }
        ],
    )
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = plan
    db.execute.return_value = result
    db.get.return_value = EditSession(id=session_id, user_id=uuid.uuid4(), title="test")
    db.add = MagicMock()
    db.scalar.return_value = 0
    redis = AsyncMock()
    redis.publish.side_effect = ConnectionError("redis unavailable")
    enqueue = AsyncMock()
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: redis)
    monkeypatch.setattr("app.services.plan_svc.QueueService.enqueue_tool_job", enqueue)
    await PlanService.advance_plan(plan, db)
    assert plan.status == "running"
    assert plan.dag_steps[0]["status"] == "queued"
    enqueue.assert_awaited_once()
