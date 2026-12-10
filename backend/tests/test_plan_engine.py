"""计划执行与 Worker 接力的回归测试."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import json
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock
import uuid

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
import pytest

from app.agent import planner as planner_module
from app.agent.graph import (
    PlanGraphState,
    PlanInstructionUnrecognizedError,
    plan_graph,
)
from app.agent.plan import assemble_steps
from app.agent.planner import PlannerOutcome
from app.agent.validator import PlanValidationError, validate_dag_plan
from app.core.config import settings
from app.models.agent_message import AgentMessage
from app.models.plan import ExecutionPlan
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.schemas.layer_doc import (
    ColorAdjustments,
    LayerDocument,
    LayerNode,
    Transform2D,
)
from app.schemas.plan import DAGStep
from app.schemas.vision_observe import (
    CanvasObservation,
    ImageDiagnostics,
    TextLayoutIssue,
)
from app.services import agent_svc
from app.services.plan_svc import PlanService, resume_session_plans
from app.services.quota_svc import SessionBusyError
from app.services.selection_svc import SelectionState
from app.tools import tool_registry


@pytest.fixture(autouse=True)
def _admit_plan_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep dispatch unit tests independent of the live admission gate.

    Tests that exercise admission re-install the real helper explicitly.

    Args:
        monkeypatch: Pytest patching helper.
    """
    monkeypatch.setattr(
        "app.services.plan_svc.ensure_session_execution_slot", AsyncMock()
    )


def _plan_dispatch_db(
    session: EditSession,
    revision: Revision,
    plan: ExecutionPlan,
) -> AsyncMock:
    """Build a session stand-in for dispatch and admission scenarios.

    Args:
        session: Session owning the plan.
        revision: Current revision used as the sync-step base.
        plan: Plan returned by the row lock.

    Returns:
        Async session double wired for locking, reads, and commits.
    """
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = plan
    result.scalars.return_value.all.return_value = [plan.id]

    async def _get(entity: type[object], pk: object, **_kwargs: object) -> object:
        await asyncio.sleep(0)
        if entity is EditSession:
            return session
        if entity is Revision and pk == revision.id:
            return revision
        if entity is Revision and pk == session.current_revision_id:
            return revision
        return None

    db.get.side_effect = _get
    db.execute.return_value = result
    db.scalar.return_value = 0
    db.add = MagicMock()
    return db


def _sync_plan(
    session_id: uuid.UUID,
    revision_id: uuid.UUID,
    steps: list[dict[str, Any]],
) -> ExecutionPlan:
    """Build a running plan with the supplied step definitions.

    Args:
        session_id: Owning session UUID.
        revision_id: Base revision UUID.
        steps: Raw DAG step dictionaries.

    Returns:
        Execution plan row.
    """
    return ExecutionPlan(
        id=uuid.uuid4(),
        session_id=session_id,
        user_prompt="flip",
        status="running",
        base_revision_id=revision_id,
        dag_steps=steps,
    )


@pytest.mark.asyncio
async def test_plan_waits_for_session_slot_and_resumes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A ready step defers while a manual run holds the session, then resumes."""
    now = datetime.now(UTC)
    session_id, revision_id = uuid.uuid4(), uuid.uuid4()
    doc = LayerDocument(
        canvas_width=100,
        canvas_height=100,
        active_layer_id="l1",
        layers=[LayerNode(id="l1", name="Base", role="base")],
    )
    revision = Revision(
        id=revision_id,
        session_id=session_id,
        revision_number=0,
        document=doc.model_dump(mode="json"),
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="busy",
        current_revision_id=revision_id,
        created_at=now,
        updated_at=now,
    )
    plan = _sync_plan(
        session_id,
        revision_id,
        [
            {
                "step_id": "step_1",
                "tool_name": "flip_horizontal",
                "input_params": {},
                "depends_on": [],
                "status": "pending",
            }
        ],
    )
    db = _plan_dispatch_db(session, revision, plan)
    busy = [True]
    active_run_id = uuid.uuid4()

    async def gate(_db: object, _session_id: uuid.UUID) -> None:
        await asyncio.sleep(0)
        if busy[0]:
            raise SessionBusyError(active_run_id, "remove_background")

    monkeypatch.setattr("app.services.plan_svc.ensure_session_execution_slot", gate)
    commit = AsyncMock(return_value=MagicMock(id=uuid.uuid4()))
    monkeypatch.setattr("app.services.plan_svc.commit_revision", commit)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())

    await PlanService.advance_plan(plan, db)

    commit.assert_not_awaited()
    assert plan.status == "running"
    assert plan.dag_steps[0]["status"] == "pending"

    busy[0] = False
    await resume_session_plans(cast("Any", db), session_id)

    commit.assert_awaited_once()
    assert plan.dag_steps[0]["status"] == "succeeded"
    assert plan.status == "completed"


@pytest.mark.asyncio
async def test_ready_async_steps_dispatch_one_at_a_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two independent asynchronous steps never hold the session simultaneously."""
    now = datetime.now(UTC)
    session_id, revision_id = uuid.uuid4(), uuid.uuid4()
    revision = Revision(
        id=revision_id,
        session_id=session_id,
        revision_number=0,
        document=LayerDocument().model_dump(mode="json"),
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="async",
        current_revision_id=revision_id,
        created_at=now,
        updated_at=now,
    )
    plan = _sync_plan(
        session_id,
        revision_id,
        [
            {
                "step_id": "a",
                "tool_name": "remove_background",
                "input_params": {},
                "depends_on": [],
                "status": "pending",
            },
            {
                "step_id": "b",
                "tool_name": "generate_image",
                "input_params": {"prompt": "scene"},
                "depends_on": [],
                "status": "pending",
            },
        ],
    )
    db = _plan_dispatch_db(session, revision, plan)
    enqueue = AsyncMock(return_value="job")
    monkeypatch.setattr("app.services.plan_svc.QueueService.enqueue_tool_job", enqueue)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())

    await PlanService.advance_plan(plan, db)

    assert enqueue.await_count == 1
    assert [step["status"] for step in plan.dag_steps] == ["queued", "pending"]

    plan.dag_steps[0]["status"] = "succeeded"
    await PlanService.advance_plan(plan, db)

    assert enqueue.await_count == 2
    assert [step["status"] for step in plan.dag_steps] == ["succeeded", "queued"]


@pytest.mark.asyncio
async def test_sync_step_waits_for_inflight_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A ready synchronous step stays undispatched while another step is in flight."""
    now = datetime.now(UTC)
    session_id, revision_id = uuid.uuid4(), uuid.uuid4()
    doc = LayerDocument(
        canvas_width=100,
        canvas_height=100,
        active_layer_id="l1",
        layers=[LayerNode(id="l1", name="Base", role="base")],
    )
    revision = Revision(
        id=revision_id,
        session_id=session_id,
        revision_number=0,
        document=doc.model_dump(mode="json"),
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="mixed",
        current_revision_id=revision_id,
        created_at=now,
        updated_at=now,
    )
    plan = _sync_plan(
        session_id,
        revision_id,
        [
            {
                "step_id": "a",
                "tool_name": "remove_background",
                "input_params": {},
                "depends_on": [],
                "status": "running",
                "run_id": str(uuid.uuid4()),
            },
            {
                "step_id": "b",
                "tool_name": "flip_horizontal",
                "input_params": {},
                "depends_on": [],
                "status": "pending",
            },
        ],
    )
    db = _plan_dispatch_db(session, revision, plan)
    commit = AsyncMock(return_value=MagicMock(id=uuid.uuid4()))
    monkeypatch.setattr("app.services.plan_svc.commit_revision", commit)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())

    await PlanService.advance_plan(plan, db)

    commit.assert_not_awaited()
    assert plan.dag_steps[1]["status"] == "pending"

    plan.dag_steps[0]["status"] = "succeeded"
    await PlanService.advance_plan(plan, db)

    commit.assert_awaited_once()
    assert plan.dag_steps[1]["status"] == "succeeded"
    assert plan.status == "completed"


@pytest.mark.asyncio
async def test_async_step_waits_and_worker_advances_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """异步任务完成之前不执行下游; 重复通知不重复执行."""
    session_id, plan_id = uuid.uuid4(), uuid.uuid4()
    session = EditSession(id=session_id, user_id=uuid.uuid4(), title="test")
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
            {
                "step_id": "b",
                "tool_name": "crop_canvas",
                "input_params": {"x": 0, "y": 0, "width": 200, "height": 200},
                "depends_on": ["a"],
                "status": "pending",
            },
        ],
    )
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = plan
    db.execute.return_value = result
    db.get.return_value = session
    db.scalar.return_value = 0
    added: list[Any] = []
    db.add = MagicMock(side_effect=added.append)
    redis = AsyncMock()
    enqueue = AsyncMock()
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: redis)
    monkeypatch.setattr("app.services.plan_svc.QueueService.enqueue_tool_job", enqueue)

    await PlanService.advance_plan(plan, db)
    assert plan.status == "running"
    assert [s["status"] for s in plan.dag_steps] == ["queued", "pending"]
    events = [json.loads(call.args[1]) for call in redis.publish.await_args_list]
    assert any(
        event["event_type"] == "plan_updated"
        and event["plan_id"] == str(plan_id)
        and event["status"] == "running"
        and event["steps"][0]["status"] == "queued"
        for event in events
    )
    run = next(item for item in added if isinstance(item, ToolRun))
    assert enqueue.await_count == 1

    run.result_data = {"source": "mock"}
    run.status = "succeeded"
    await PlanService.advance_after_tool_run(db, run)
    assert plan.status == "completed"
    assert [s["status"] for s in plan.dag_steps] == ["succeeded", "succeeded"]
    assert plan.dag_steps[0]["simulated"] is True
    assert plan.dag_steps[1].get("simulated") is None
    await PlanService.advance_after_tool_run(db, run)
    assert enqueue.await_count == 1
    assert len(added) == 2


@pytest.mark.asyncio
async def test_cancel_does_not_cancel_running_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """取消计划时同时取消已开始的任务并阻止晚到结果改写状态."""
    plan_id, session_id, run_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    run = ToolRun(
        id=run_id,
        plan_id=plan_id,
        session_id=session_id,
        tool_name="generate_image",
        input_params={},
        status="running",
    )
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        user_prompt="test",
        status="running",
        dag_steps=[
            {
                "step_id": "a",
                "tool_name": "generate_image",
                "input_params": {},
                "depends_on": [],
                "status": "queued",
                "run_id": str(run_id),
            },
            {
                "step_id": "b",
                "tool_name": "crop_canvas",
                "input_params": {},
                "depends_on": ["a"],
                "status": "pending",
            },
        ],
    )
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = plan
    db.execute.return_value = result
    db.get.return_value = run
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    await PlanService.cancel_plan(plan, db)
    assert [s["status"] for s in plan.dag_steps] == ["cancelled", "cancelled"]
    assert plan.status == "cancelled"
    run.status = "succeeded"
    await PlanService.advance_after_tool_run(db, run)
    assert plan.status == "cancelled"


@pytest.mark.asyncio
async def test_cancel_queued_job_and_pending_steps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """取消排队任务并终止未执行步骤."""
    plan_id, session_id, run_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    run = ToolRun(
        id=run_id,
        plan_id=plan_id,
        session_id=session_id,
        tool_name="generate_image",
        input_params={},
        status="queued",
    )
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        user_prompt="test",
        status="running",
        dag_steps=[
            {
                "step_id": "a",
                "tool_name": "generate_image",
                "input_params": {},
                "depends_on": [],
                "status": "queued",
                "run_id": str(run_id),
            },
            {
                "step_id": "b",
                "tool_name": "crop_canvas",
                "input_params": {},
                "depends_on": ["a"],
                "status": "pending",
            },
        ],
    )
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = plan
    db.execute.return_value = result
    db.get.return_value = run
    abort = AsyncMock(return_value=False)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.plan_svc.QueueService.abort_tool_job", abort)
    await PlanService.cancel_plan(plan, db)
    assert plan.status == "cancelled"
    assert run.status == "cancelled"
    assert [step["status"] for step in plan.dag_steps] == ["cancelled", "cancelled"]
    abort.assert_awaited_once_with(run_id)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool_name",
    ["select_region_by_prompt", "replace_background", "outpaint_and_upscale"],
)
async def test_new_async_tools_complete_their_plan_step(
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
) -> None:
    """新异步工具完成后推进父计划的对应步骤."""
    plan_id, session_id, run_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    run = ToolRun(
        id=run_id,
        plan_id=plan_id,
        session_id=session_id,
        tool_name=tool_name,
        input_params={},
        status="running",
    )
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        user_prompt="test",
        status="running",
        dag_steps=[
            {
                "step_id": "step",
                "tool_name": tool_name,
                "input_params": {},
                "depends_on": [],
                "status": "running",
                "run_id": str(run_id),
            }
        ],
    )
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = plan
    db.execute.return_value = result
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())

    run.status = "succeeded"
    await PlanService.advance_after_tool_run(db, run)

    assert plan.status == "completed"
    assert plan.dag_steps[0]["status"] == "succeeded"


@pytest.mark.asyncio
async def test_sync_step_records_duration(monkeypatch: pytest.MonkeyPatch) -> None:
    """同步步骤记录起止时间与耗时, 供执行详情展示."""
    session_id, plan_id = uuid.uuid4(), uuid.uuid4()
    session = EditSession(id=session_id, user_id=uuid.uuid4(), title="test")
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        user_prompt="crop",
        status="running",
        dag_steps=[
            {
                "step_id": "a",
                "tool_name": "crop_canvas",
                "input_params": {"x": 0, "y": 0, "width": 200, "height": 200},
                "depends_on": [],
                "status": "pending",
            }
        ],
    )
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = plan
    db.execute.return_value = result
    db.get.return_value = session
    db.scalar.return_value = 0
    monkeypatch.setattr(
        "app.services.plan_svc.commit_revision",
        AsyncMock(return_value=MagicMock(id=uuid.uuid4())),
    )
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())

    await PlanService.advance_plan(plan, db)

    step = plan.dag_steps[0]
    assert step["status"] == "succeeded"
    assert step["started_at"] is not None
    assert step["finished_at"] is not None
    assert step["duration_ms"] is not None
    assert step["duration_ms"] >= 0
    assert plan.status == "completed"


class _FakePlanDB:
    """Minimal in-memory AsyncSession stand-in for plan revert execution tests."""

    def __init__(
        self,
        session: EditSession,
        revisions: list[Revision],
        plan: ExecutionPlan,
    ) -> None:
        self.session = session
        self.revisions = {rev.id: rev for rev in revisions}
        self.plan = plan

    async def get(
        self, entity: type[object], pk: object, **_kwargs: object
    ) -> object | None:
        await asyncio.sleep(0)
        if entity is EditSession and pk == self.session.id:
            return self.session
        if entity is Revision and isinstance(pk, uuid.UUID):
            return self.revisions.get(pk)
        return None

    def add(self, obj: object) -> None:
        if isinstance(obj, Revision):
            self.revisions[obj.id] = obj

    async def flush(self) -> None:
        await asyncio.sleep(0)

    async def commit(self) -> None:
        await asyncio.sleep(0)

    async def refresh(self, _obj: object) -> None:
        await asyncio.sleep(0)

    async def execute(self, stmt: object) -> MagicMock:
        await asyncio.sleep(0)
        sql = str(stmt)
        result = MagicMock()
        if "FROM execution_plans" in sql:
            result.scalar_one_or_none.return_value = self.plan
        else:
            revs = sorted(
                self.revisions.values(),
                key=lambda rev: (rev.revision_number, rev.created_at),
                reverse=True,
            )
            if "max(" in sql.lower():
                result.scalar_one.return_value = max(
                    (rev.revision_number for rev in revs), default=-1
                )
            result.scalars.return_value.all.return_value = revs
            result.all.return_value = [
                (rev.id, rev.revision_number, rev.action_summary, rev.created_at)
                for rev in revs[:5]
            ]
        return result


@pytest.mark.asyncio
async def test_advance_plan_executes_revert_revision_and_updates_downstream_doc(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """revert_revision restores target revision and feeds it to downstream steps."""
    now = datetime.now(UTC)
    session_id, plan_id = uuid.uuid4(), uuid.uuid4()
    doc0 = LayerDocument(
        canvas_width=400,
        canvas_height=300,
        active_layer_id="l1",
        layers=[LayerNode(id="l1", name="Base", role="base")],
    )
    doc1 = LayerDocument(
        canvas_width=800,
        canvas_height=600,
        active_layer_id="l1",
        layers=[LayerNode(id="l1", name="Base", role="base")],
    )
    r0 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=0,
        parent_revision_id=None,
        document=doc0.model_dump(mode="json"),
        action_summary="Canvas initialized",
        created_at=now,
    )
    r1 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=1,
        parent_revision_id=r0.id,
        document=doc1.model_dump(mode="json"),
        action_summary="Resize",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="Revert Plan Session",
        current_revision_id=r1.id,
        created_at=now,
        updated_at=now,
    )
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        user_prompt="回到第0版并水平翻转",
        status="running",
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "revert_revision",
                "input_params": {"target_revision_number": 0},
                "depends_on": [],
                "status": "pending",
            },
            {
                "step_id": "step_2",
                "tool_name": "flip_horizontal",
                "input_params": {},
                "depends_on": ["step_1"],
                "status": "pending",
            },
        ],
    )
    db = _FakePlanDB(session, [r0, r1], plan)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())

    await PlanService.advance_plan(plan, cast("Any", db))

    assert plan.status == "completed"
    assert [step["status"] for step in plan.dag_steps] == ["succeeded", "succeeded"]
    assert session.current_revision_id is not None
    final_rev = db.revisions[session.current_revision_id]
    assert final_rev.revision_number == 3
    final_doc = LayerDocument.model_validate(final_rev.document)
    assert final_doc.canvas_width == 400
    assert final_doc.layers[0].transform.flip_x is True


@pytest.mark.asyncio
async def test_advance_plan_revert_revision_omitted_target_undoes_without_ping_pong(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Omitting target_revision_number undoes consecutively without ping-pong."""
    now = datetime.now(UTC)
    session_id = uuid.uuid4()
    r0 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=0,
        parent_revision_id=None,
        document=LayerDocument(canvas_width=100, canvas_height=100).model_dump(
            mode="json"
        ),
        action_summary="Canvas initialized",
        created_at=now,
    )
    r1 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=1,
        parent_revision_id=r0.id,
        document=LayerDocument(canvas_width=200, canvas_height=100).model_dump(
            mode="json"
        ),
        action_summary="Step 1",
        created_at=now,
    )
    r2 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=2,
        parent_revision_id=r1.id,
        document=LayerDocument(canvas_width=300, canvas_height=100).model_dump(
            mode="json"
        ),
        action_summary="Step 2",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="Undo Plan Session",
        current_revision_id=r2.id,
        created_at=now,
        updated_at=now,
    )
    plan1 = ExecutionPlan(
        id=uuid.uuid4(),
        session_id=session_id,
        user_prompt="撤销",
        status="running",
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "revert_revision",
                "input_params": {},
                "depends_on": [],
                "status": "pending",
            }
        ],
    )
    db = _FakePlanDB(session, [r0, r1, r2], plan1)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())

    await PlanService.advance_plan(plan1, cast("Any", db))
    assert plan1.status == "completed"
    assert session.current_revision_id is not None
    r3 = db.revisions[session.current_revision_id]
    assert r3.revision_number == 3
    assert r3.document["canvas_width"] == 200

    plan2 = ExecutionPlan(
        id=uuid.uuid4(),
        session_id=session_id,
        user_prompt="再撤销",
        status="running",
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "revert_revision",
                "input_params": {},
                "depends_on": [],
                "status": "pending",
            }
        ],
    )
    db.plan = plan2
    await PlanService.advance_plan(plan2, cast("Any", db))
    assert plan2.status == "completed"
    r4 = db.revisions[session.current_revision_id]
    assert r4.revision_number == 4
    assert r4.document["canvas_width"] == 100

    # Undoing at effective R0 fails cleanly
    plan3 = ExecutionPlan(
        id=uuid.uuid4(),
        session_id=session_id,
        user_prompt="继续撤销",
        status="running",
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "revert_revision",
                "input_params": {},
                "depends_on": [],
                "status": "pending",
            }
        ],
    )
    db.plan = plan3
    await PlanService.advance_plan(plan3, cast("Any", db))
    assert plan3.status == "failed"
    assert plan3.dag_steps[0]["status"] == "failed"
    assert "initial revision" in (plan3.error_message or "")


@pytest.mark.asyncio
async def test_create_plan_builds_rich_canvas_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PlanService.create_plan injects transforms, adjustments, and revisions."""
    now = datetime.now(UTC)
    session_id = uuid.uuid4()
    doc = LayerDocument(
        canvas_width=1080,
        canvas_height=1080,
        active_layer_id="l1",
        layers=[
            LayerNode(
                id="l1",
                name="Subject",
                role="subject",
                transform=Transform2D(x=10.0, y=20.0),
                adjustments=ColorAdjustments(exposure=0.25),
            )
        ],
    )
    revisions = [
        Revision(
            id=uuid.uuid4(),
            session_id=session_id,
            revision_number=num,
            document=doc.model_dump(mode="json"),
            action_summary=f"Step {num}",
            created_at=now,
        )
        for num in range(6)
    ]
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="Context Session",
        current_revision_id=revisions[-1].id,
        created_at=now,
        updated_at=now,
    )
    dummy_plan = ExecutionPlan(
        id=uuid.uuid4(),
        session_id=session_id,
        user_prompt="test",
        status="pending_confirm",
        dag_steps=[],
    )
    db = _FakePlanDB(session, revisions, dummy_plan)
    captured_states: list[dict[str, Any]] = []

    async def fake_ainvoke(state: dict[str, Any]) -> dict[str, Any]:
        await asyncio.sleep(0)
        captured_states.append(state)
        return {
            "status": "pending_confirm",
            "outcome_mode": "plan",
            "steps": [
                {
                    "step_id": "step_1",
                    "tool_name": "flip_horizontal",
                    "input_params": {},
                    "depends_on": [],
                    "status": "waiting",
                },
                {
                    "step_id": "step_2",
                    "tool_name": "flip_vertical",
                    "input_params": {},
                    "depends_on": ["step_1"],
                    "status": "waiting",
                },
            ],
        }

    async def fake_selection_get(
        _self: object, _sid: uuid.UUID, _rid: uuid.UUID
    ) -> SelectionState:
        await asyncio.sleep(0)
        return SelectionState(mask_asset_id=uuid.uuid4())

    monkeypatch.setattr("app.services.plan_svc.plan_graph.ainvoke", fake_ainvoke)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr(
        "app.services.plan_svc.SelectionService.get", fake_selection_get
    )

    await PlanService.create_plan(
        session_id=session_id,
        user_prompt="翻转",
        base_revision_id=revisions[-1].id,
        db=cast("Any", db),
    )

    assert len(captured_states) == 1
    context = str(captured_states[0]["canvas_context"])
    assert "pos=(10,20)" in context
    assert "adj={exposure:+0.25}" in context
    assert "selection=active" in context
    assert "recent revisions: #5: Step 5" in context
    assert "#1: Step 1" in context
    assert "#0: Step 0" not in context


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["reply", "unsupported"])
async def test_create_plan_rejects_non_plan_context_outcomes(
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    """POST /plans preserves PlanInstructionUnrecognizedError for reply/unsupported."""
    session_id = uuid.uuid4()
    session = EditSession(id=session_id, user_id=uuid.uuid4(), title="s")
    db = AsyncMock()
    db.get.return_value = session

    async def fake_ainvoke(_state: dict[str, Any]) -> dict[str, Any]:
        await asyncio.sleep(0)
        return {
            "status": mode,
            "outcome_mode": mode,
            "steps": [],
            "reply_text": "Not a plan",
        }

    monkeypatch.setattr("app.services.plan_svc.plan_graph.ainvoke", fake_ainvoke)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())

    with pytest.raises(PlanInstructionUnrecognizedError):
        await PlanService.create_plan(
            session_id=session_id,
            user_prompt="帮我写一首诗",
            base_revision_id=None,
            db=db,
        )


@pytest.mark.asyncio
async def test_advance_plan_locks_session_with_populate_existing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """advance_plan refreshes EditSession from DB when acquiring FOR UPDATE lock."""
    session_id, plan_id = uuid.uuid4(), uuid.uuid4()
    session = EditSession(id=session_id, user_id=uuid.uuid4(), title="test")
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        user_prompt="flip",
        status="running",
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
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = plan
    db.execute.return_value = result
    db.get.return_value = session
    monkeypatch.setattr(
        "app.services.plan_svc.commit_revision",
        AsyncMock(return_value=MagicMock(id=uuid.uuid4())),
    )
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())

    await PlanService.advance_plan(plan, db)

    assert any(
        call.args == (EditSession, session_id)
        and call.kwargs.get("with_for_update") is True
        and call.kwargs.get("populate_existing") is True
        for call in db.get.await_args_list
    )


@pytest.mark.asyncio
async def test_langgraph_injects_active_mask_id_for_erase_selection_before_validate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """plan_node injects active_mask_id before validate_node when selection is on."""
    mask_id = uuid.uuid4()

    def erase_planner(
        _goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        return PlannerOutcome(
            mode="plan",
            steps=[{"tool": "erase_selection", "params": {"layer_id": "l1"}}],
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", erase_planner)

    enabled_state: PlanGraphState = {
        "session_id": "sess",
        "user_prompt": "擦除选中区域",
        "base_revision_id": None,
        "plan_id": None,
        "steps": [],
        "status": "initial",
        "error": None,
        "use_llm": True,
        "canvas_context": f"selection=active (mask_asset_id={mask_id})",
        "active_mask_id": str(mask_id),
        "include_selection": True,
    }
    final_enabled = await plan_graph.ainvoke(enabled_state)
    assert final_enabled["status"] == "running"
    assert final_enabled["error"] is None
    assert final_enabled["steps"][0]["input_params"]["mask_asset_id"] == str(mask_id)

    disabled_state: PlanGraphState = {
        **enabled_state,
        "include_selection": False,
    }
    final_disabled = await plan_graph.ainvoke(disabled_state)
    assert final_disabled["status"] == "failed"
    assert "mask_asset_id" in str(final_disabled["error"])


@pytest.mark.asyncio
async def test_advance_plan_suppresses_selection_injection_when_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """advance_plan skips _inject_active_selection when message disabled selection."""
    session_id, plan_id, rev_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="test",
        current_revision_id=rev_id,
    )
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        user_prompt="erase",
        status="running",
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "erase_selection",
                "input_params": {"layer_id": "l1"},
                "depends_on": [],
                "status": "pending",
            }
        ],
    )

    async def fake_execute(stmt: object) -> MagicMock:
        await asyncio.sleep(0)
        sql = str(stmt)
        res = MagicMock()
        if "FROM agent_messages" in sql:
            res.scalars.return_value.all.return_value = [
                {"mode": "plan", "include_selection": False}
            ]
        else:
            res.scalar_one_or_none.return_value = plan
        return res

    db = AsyncMock()
    db.execute.side_effect = fake_execute
    db.get.return_value = session
    db.scalar.return_value = 0
    added: list[Any] = []
    db.add = MagicMock(side_effect=added.append)

    inject_spy = AsyncMock()
    monkeypatch.setattr("app.services.plan_svc._inject_active_selection", inject_spy)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr(
        "app.services.plan_svc.QueueService.enqueue_tool_job", AsyncMock()
    )

    await PlanService.advance_plan(plan, db)

    inject_spy.assert_not_awaited()
    run = next(item for item in added if isinstance(item, ToolRun))
    assert "mask_asset_id" not in run.input_params


def test_assemble_steps_populates_description_from_tool_spec() -> None:
    """assemble_steps fills missing or blank descriptions from ToolSpec."""
    steps = assemble_steps(
        [
            {"tool": "flip_horizontal", "params": {}},
            {
                "tool": "adjust_color",
                "params": {"layer_id": "l1"},
                "description": "   ",
            },
            DAGStep(step_id="s3", tool_name="remove_background"),
            DAGStep(
                step_id="s4",
                tool_name="crop_canvas",
                description="Custom crop description",
            ),
        ]
    )

    assert (
        steps[0].description
        == tool_registry.get_required("flip_horizontal").description
    )
    assert (
        steps[1].description == tool_registry.get_required("adjust_color").description
    )
    assert (
        steps[2].description
        == tool_registry.get_required("remove_background").description
    )
    assert steps[3].description == "Custom crop description"


def test_validate_dag_plan_selection_chained_after_select_region() -> None:
    """select_region_by_prompt satisfies downstream selection-editing steps."""
    direct_steps = [
        DAGStep(
            step_id="step_1",
            tool_name="select_region_by_prompt",
            input_params={"prompt": "passerby"},
            depends_on=[],
        ),
        DAGStep(
            step_id="step_2",
            tool_name="erase_selection",
            input_params={"layer_id": "l1"},
            depends_on=["step_1"],
        ),
    ]
    sorted_direct = validate_dag_plan(direct_steps, has_active_selection=False)
    assert [step.step_id for step in sorted_direct] == ["step_1", "step_2"]

    transitive_steps = [
        DAGStep(
            step_id="step_1",
            tool_name="select_region_by_prompt",
            input_params={"prompt": "sky"},
            depends_on=[],
        ),
        DAGStep(
            step_id="step_2",
            tool_name="adjust_color",
            input_params={"layer_id": "l1", "exposure": 0.1},
            depends_on=["step_1"],
        ),
        DAGStep(
            step_id="step_3",
            tool_name="replace_selection",
            input_params={"layer_id": "l1", "prompt": "sunset sky"},
            depends_on=["step_2"],
        ),
    ]
    sorted_transitive = validate_dag_plan(transitive_steps, has_active_selection=False)
    assert [step.step_id for step in sorted_transitive] == [
        "step_1",
        "step_2",
        "step_3",
    ]


@pytest.mark.parametrize(
    ("tool_name", "extra_params"),
    [
        ("erase_selection", {"mask_asset_id": None}),
        ("replace_selection", {"mask_asset_id": None, "prompt": "blue sky"}),
        ("erase_selection", {}),
        ("replace_selection", {"prompt": "blue sky"}),
    ],
)
def test_validate_dag_plan_selection_rejects_missing_selection_context(
    tool_name: str,
    extra_params: dict[str, Any],
) -> None:
    """Selection-editing steps fail without mask, active selection, or upstream."""
    step = DAGStep(
        step_id="step_1",
        tool_name=tool_name,
        input_params={"layer_id": "l1", **extra_params},
        depends_on=[],
    )
    with pytest.raises(PlanValidationError, match="mask_asset_id"):
        validate_dag_plan([step], has_active_selection=False)


def test_validate_dag_plan_selection_rejects_unlinked_select_region() -> None:
    """An independent select_region_by_prompt without depends_on does not satisfy."""
    steps = [
        DAGStep(
            step_id="step_1",
            tool_name="select_region_by_prompt",
            input_params={"prompt": "dog"},
            depends_on=[],
        ),
        DAGStep(
            step_id="step_2",
            tool_name="erase_selection",
            input_params={"layer_id": "l1"},
            depends_on=[],
        ),
    ]
    with pytest.raises(PlanValidationError, match="select_region_by_prompt"):
        validate_dag_plan(steps, has_active_selection=False)


def test_validate_dag_plan_selection_accepts_active_selection_or_explicit_mask() -> (
    None
):
    """Active selection or explicit mask_asset_id satisfies selection validation."""
    erase_step = DAGStep(
        step_id="step_1",
        tool_name="erase_selection",
        input_params={"layer_id": "l1", "mask_asset_id": None},
        depends_on=[],
    )
    replace_step = DAGStep(
        step_id="step_1",
        tool_name="replace_selection",
        input_params={"layer_id": "l1", "prompt": "flowers"},
        depends_on=[],
    )
    assert len(validate_dag_plan([erase_step], has_active_selection=True)) == 1
    assert len(validate_dag_plan([replace_step], has_active_selection=True)) == 1

    explicit_step = DAGStep(
        step_id="step_1",
        tool_name="erase_selection",
        input_params={"layer_id": "l1", "mask_asset_id": str(uuid.uuid4())},
        depends_on=[],
    )
    assert len(validate_dag_plan([explicit_step], has_active_selection=False)) == 1


def _sample_observation() -> CanvasObservation:
    """Build a deterministic CanvasObservation fixture for multimodal tests.

    Returns:
        Populated CanvasObservation with thumbnail and diagnostics.
    """
    return CanvasObservation(
        thumbnail_b64="ZmFrZS1qcGVn",
        mime_type="image/jpeg",
        width=768,
        height=512,
        diagnostics=ImageDiagnostics(
            mean_luma=0.32,
            luma_std=0.18,
            highlight_clip_pct=1.5,
            shadow_clip_pct=4.2,
            channel_means=(0.35, 0.31, 0.28),
            sharpness_score=0.125,
            text_layout_issues=[
                TextLayoutIssue(
                    layer_id="layer_t",
                    layer_name="Title",
                    issue_type="low_contrast",
                    contrast_ratio=1.8,
                    detail="Contrast ratio 1.80 is below 2.5",
                )
            ],
        ),
    )


@pytest.mark.asyncio
async def test_multimodal_single_stage_attaches_latest_image_and_strips_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Single-stage multimodal attaches image_url only to latest HumanMessage."""
    monkeypatch.setattr(settings, "planner_vision_enabled", True)
    monkeypatch.setattr(settings, "vlm_model", None)
    obs = _sample_observation()
    captured_calls: list[list[Any]] = []

    class CapturingPlanner:
        async def ainvoke(self, messages: list[Any]) -> AIMessage:
            captured_calls.append(list(messages))
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_1",
                        "name": "adjust_color",
                        "args": {"layer_id": "l1", "exposure": 0.25},
                    }
                ],
            )

    monkeypatch.setattr(planner_module, "get_planner", lambda: CapturingPlanner())

    history: list[dict[str, Any]] = [
        {
            "role": "user" if idx % 2 == 0 else "assistant",
            "content": [
                {"type": "text", "text": f"turn-{idx}"},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,OLD_{idx}"},
                },
            ],
            "image_url": f"data:image/jpeg;base64,EXTRA_{idx}",
        }
        for idx in range(5)
    ]

    init_state: PlanGraphState = {
        "session_id": "sess_mm",
        "user_prompt": "把画面调亮一点",
        "base_revision_id": None,
        "plan_id": None,
        "steps": [],
        "status": "initial",
        "error": None,
        "use_llm": True,
        "canvas_context": "canvas 768x512",
        "history": history,
        "observation": obs.model_dump(mode="json"),
    }

    final_state = await plan_graph.ainvoke(init_state)

    assert final_state["status"] == "running"
    assert final_state["steps"][0]["tool_name"] == "adjust_color"
    assert captured_calls
    sent = captured_calls[0]
    assert isinstance(sent[0], SystemMessage)
    assert "magenta" in str(sent[0].content).lower()

    history_msgs = sent[1:-1]
    assert len(history_msgs) == 5
    for idx, msg in enumerate(history_msgs):
        assert isinstance(msg.content, str)
        assert f"turn-{idx}" in msg.content
        assert "OLD_" not in msg.content
        assert "EXTRA_" not in msg.content
        assert "image_url" not in msg.content

    latest = sent[-1]
    assert isinstance(latest, HumanMessage)
    assert isinstance(latest.content, list)
    blocks = cast("list[dict[str, Any]]", latest.content)
    assert blocks[0]["type"] == "text"
    assert "把画面调亮一点" in blocks[0]["text"]
    assert "Image diagnostics:" in blocks[0]["text"]
    assert "Text layout issues:" in blocks[0]["text"]
    assert blocks[1] == {
        "type": "image_url",
        "image_url": {"url": "data:image/jpeg;base64,ZmFrZS1qcGVn"},
    }


@pytest.mark.asyncio
async def test_multimodal_two_stage_vlm_summarizes_and_passes_text_to_planner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Separate vlm_model summarizes thumbnail <=120 chars for text planner."""
    monkeypatch.setattr(settings, "planner_vision_enabled", True)
    monkeypatch.setattr(settings, "planner_model", "text-planner")
    monkeypatch.setattr(settings, "vlm_model", "vision-helper")
    planner_module.get_vlm_model.cache_clear()

    obs = _sample_observation()
    vlm_calls: list[list[Any]] = []
    planner_calls: list[list[Any]] = []
    long_summary = (
        "Portrait subject underexposed indoors with magenta selection around "
        "background passerby and faint low-contrast title text near top edge."
    )
    assert len(long_summary) > 120

    class FakeVLM:
        async def ainvoke(self, messages: list[Any]) -> AIMessage:
            vlm_calls.append(list(messages))
            return AIMessage(content=long_summary)

    mask_id = str(uuid.uuid4())

    class FakeTextPlanner:
        async def ainvoke(self, messages: list[Any]) -> AIMessage:
            planner_calls.append(list(messages))
            if len(planner_calls) > 1:
                return AIMessage(content="")
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_1",
                        "name": "erase_selection",
                        "args": {
                            "layer_id": "l1",
                            "mask_asset_id": mask_id,
                        },
                    }
                ],
            )

    monkeypatch.setattr(planner_module, "get_vlm_model", lambda: FakeVLM())
    monkeypatch.setattr(planner_module, "get_planner", lambda: FakeTextPlanner())

    outcome = await planner_module.plan_with_llm(
        "去掉选区路人",
        "canvas 768x512",
        history=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "先看看图"},
                    {
                        "type": "image_url",
                        "image_url": {"url": "data:image/jpeg;base64,OLD"},
                    },
                ],
            }
        ],
        observation=obs,
    )

    assert outcome.mode == "plan"
    assert outcome.steps[0]["tool"] == "erase_selection"
    assert len(vlm_calls) == 1
    vlm_msg = vlm_calls[0][0]
    assert isinstance(vlm_msg, HumanMessage)
    assert isinstance(vlm_msg.content, list)
    vlm_blocks = cast("list[dict[str, Any]]", vlm_msg.content)
    assert vlm_blocks[1]["image_url"]["url"] == "data:image/jpeg;base64,ZmFrZS1qcGVn"

    assert planner_calls
    sent = planner_calls[0]
    assert isinstance(sent[1], HumanMessage)
    assert sent[1].content == "先看看图"
    latest = sent[-1]
    assert isinstance(latest, HumanMessage)
    assert isinstance(latest.content, str)
    assert "image_url" not in latest.content
    assert "Image diagnostics:" in latest.content
    assert "Visual observation: " in latest.content
    obs_line = next(
        line
        for line in latest.content.splitlines()
        if line.startswith("Visual observation: ")
    )
    desc = obs_line.removeprefix("Visual observation: ")
    assert 0 < len(desc) <= 120
    assert desc == long_summary[:120].rstrip()


@pytest.mark.asyncio
async def test_multimodal_gateway_error_retries_with_text_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Multimodal invoke failure retries once with text-only HumanMessage."""
    monkeypatch.setattr(settings, "planner_vision_enabled", True)
    monkeypatch.setattr(settings, "vlm_model", None)
    obs = _sample_observation()
    attempts: list[list[Any]] = []

    class GatewayRejectingImageWithTools:
        async def ainvoke(self, messages: list[Any]) -> AIMessage:
            attempts.append(list(messages))
            if len(attempts) == 1:
                raise RuntimeError("image_url unsupported with tools")
            if len(attempts) > 2:
                return AIMessage(content="")
            return AIMessage(
                content="",
                tool_calls=[{"id": "call_1", "name": "flip_horizontal", "args": {}}],
            )

    monkeypatch.setattr(
        planner_module, "get_planner", lambda: GatewayRejectingImageWithTools()
    )

    outcome = await planner_module.plan_with_llm(
        "水平翻转", "canvas 768x512", observation=obs
    )

    assert outcome.mode == "plan"
    assert outcome.steps == [{"tool": "flip_horizontal", "params": {}}]
    assert len(attempts) >= 2
    assert isinstance(attempts[0][-1].content, list)
    assert isinstance(attempts[1][-1].content, str)
    assert "水平翻转" in attempts[1][-1].content
    assert "Image diagnostics:" in attempts[1][-1].content

    class AlwaysFailingPlanner:
        async def ainvoke(self, _messages: list[Any]) -> AIMessage:
            raise RuntimeError("offline")

    monkeypatch.setattr(planner_module, "get_planner", lambda: AlwaysFailingPlanner())
    failed = await planner_module.plan_with_llm(
        "水平翻转", "canvas 768x512", observation=obs
    )
    assert failed.mode == "unavailable"


@pytest.mark.asyncio
async def test_multimodal_vision_disabled_skips_image_attachment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """planner_vision_enabled=False skips observe_canvas and image attachments."""
    monkeypatch.setattr(settings, "planner_vision_enabled", False)
    monkeypatch.setattr(settings, "vlm_model", None)
    obs = _sample_observation()
    captured: list[list[Any]] = []

    class CapturingPlanner:
        async def ainvoke(self, messages: list[Any]) -> AIMessage:
            captured.append(list(messages))
            return AIMessage(
                content="",
                tool_calls=[{"id": "call_1", "name": "flip_horizontal", "args": {}}],
            )

    monkeypatch.setattr(planner_module, "get_planner", lambda: CapturingPlanner())
    outcome = await planner_module.plan_with_llm("水平翻转", "canvas", observation=obs)
    assert outcome.mode == "plan"
    assert captured[0][-1].content == "水平翻转"

    now = datetime.now(UTC)
    session_id = uuid.uuid4()
    doc = LayerDocument(
        canvas_width=400,
        canvas_height=300,
        active_layer_id="t1",
        layers=[
            LayerNode(
                id="t1",
                name="Title",
                kind="text",
                role="text",
                text_content="Hello",
            )
        ],
    )
    rev = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=0,
        document=doc.model_dump(mode="json"),
        action_summary="Init",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="Disabled Vision",
        current_revision_id=rev.id,
        created_at=now,
        updated_at=now,
    )
    dummy_plan = ExecutionPlan(
        id=uuid.uuid4(),
        session_id=session_id,
        user_prompt="水平翻转",
        status="running",
        dag_steps=[],
    )
    db = _FakePlanDB(session, [rev], dummy_plan)
    observe_spy = AsyncMock()
    captured_states: list[dict[str, Any]] = []

    async def fake_ainvoke(state: dict[str, Any]) -> dict[str, Any]:
        await asyncio.sleep(0)
        captured_states.append(state)
        return {
            "status": "auto_execute",
            "outcome_mode": "plan",
            "steps": [
                {
                    "step_id": "step_1",
                    "tool_name": "flip_horizontal",
                    "input_params": {},
                    "depends_on": [],
                    "status": "pending",
                }
            ],
        }

    monkeypatch.setattr("app.services.plan_svc.observe_canvas", observe_spy)
    monkeypatch.setattr("app.services.plan_svc.plan_graph.ainvoke", fake_ainvoke)
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr(
        "app.services.plan_svc.commit_revision",
        AsyncMock(return_value=MagicMock(id=uuid.uuid4())),
    )

    await PlanService.create_plan(
        session_id=session_id,
        user_prompt="水平翻转",
        base_revision_id=rev.id,
        db=cast("Any", db),
    )

    observe_spy.assert_not_awaited()
    assert "observation" not in captured_states[0]


@pytest.mark.asyncio
async def test_multimodal_empty_canvas_skips_thumbnail_rendering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Empty canvas skips thumbnail rendering and sends text-only prompt."""
    monkeypatch.setattr(settings, "planner_vision_enabled", True)
    monkeypatch.setattr(settings, "vlm_model", None)
    now = datetime.now(UTC)
    session_id = uuid.uuid4()
    empty_doc = LayerDocument(canvas_width=512, canvas_height=512, layers=[])
    rev = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=0,
        document=empty_doc.model_dump(mode="json"),
        action_summary="Empty",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="Empty Canvas",
        current_revision_id=rev.id,
        created_at=now,
        updated_at=now,
    )
    dummy_plan = ExecutionPlan(
        id=uuid.uuid4(),
        session_id=session_id,
        user_prompt="生成一只猫",
        status="running",
        dag_steps=[],
    )
    db = _FakePlanDB(session, [rev], dummy_plan)
    captured_calls: list[list[Any]] = []

    class CapturingPlanner:
        async def ainvoke(self, messages: list[Any]) -> AIMessage:
            captured_calls.append(list(messages))
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_1",
                        "name": "generate_image",
                        "args": {"prompt": "a cat"},
                    }
                ],
            )

    monkeypatch.setattr(planner_module, "get_planner", lambda: CapturingPlanner())
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.plan_svc.ensure_queue_slot", AsyncMock())
    monkeypatch.setattr(
        "app.services.plan_svc.QueueService.enqueue_tool_job", AsyncMock()
    )

    await PlanService.create_plan(
        session_id=session_id,
        user_prompt="生成一只猫",
        base_revision_id=rev.id,
        db=cast("Any", db),
    )

    assert captured_calls
    latest = captured_calls[0][-1]
    assert isinstance(latest, HumanMessage)
    assert isinstance(latest.content, str)
    assert "image_url" not in latest.content
    assert "Image diagnostics:" in latest.content


@pytest.mark.asyncio
async def test_multimodal_create_turn_wires_rendered_observation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """agent_svc.create_turn renders non-empty canvas and forwards observation."""
    monkeypatch.setattr(settings, "planner_vision_enabled", True)
    monkeypatch.setattr(settings, "vlm_model", None)
    now = datetime.now(UTC)
    session_id = uuid.uuid4()
    doc = LayerDocument(
        canvas_width=400,
        canvas_height=200,
        active_layer_id="t1",
        layers=[
            LayerNode(
                id="t1",
                name="Banner",
                kind="text",
                role="text",
                text_content="Summer Sale",
                font_size=32,
                font_color="#E0E0E0",
                transform=Transform2D(x=20.0, y=20.0),
            )
        ],
    )
    rev = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=0,
        document=doc.model_dump(mode="json"),
        action_summary="Init",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="Turn Vision",
        current_revision_id=rev.id,
        created_at=now,
        updated_at=now,
    )
    captured_calls: list[list[Any]] = []

    class CapturingPlanner:
        async def ainvoke(self, messages: list[Any]) -> AIMessage:
            captured_calls.append(list(messages))
            return AIMessage(content="The title contrast is low against white.")

    class _TurnDB(_FakePlanDB):
        def __init__(self) -> None:
            super().__init__(
                session,
                [rev],
                ExecutionPlan(
                    id=uuid.uuid4(),
                    session_id=session_id,
                    user_prompt="",
                    status="running",
                    dag_steps=[],
                ),
            )
            self.added: list[object] = []

        def add(self, obj: object) -> None:
            super().add(obj)
            self.added.append(obj)

        async def execute(self, stmt: object) -> MagicMock:
            sql = str(stmt)
            if "FROM agent_messages" in sql:
                res = MagicMock()
                res.scalars.return_value.all.return_value = []
                res.scalar_one_or_none.return_value = None
                return res
            return await super().execute(stmt)

    db = _TurnDB()
    monkeypatch.setattr(planner_module, "get_planner", lambda: CapturingPlanner())
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.agent_svc.get_redis_client", lambda: AsyncMock())

    turn = await agent_svc.create_turn(
        cast("Any", db),
        session=session,
        prompt="文字对比度够吗?",
        include_selection=True,
    )

    assert turn.plan is None
    assert "contrast" in turn.assistant_message.content.lower()
    assert len(captured_calls) == 1
    latest = captured_calls[0][-1]
    assert isinstance(latest, HumanMessage)
    assert isinstance(latest.content, list)
    blocks = cast("list[dict[str, Any]]", latest.content)
    assert "low_contrast" in blocks[0]["text"]
    assert blocks[1]["type"] == "image_url"
    assert blocks[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


@pytest.mark.asyncio
async def test_langgraph_does_not_overwrite_upstream_selection_with_stale_active_mask(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """plan_node skips active_mask_id when step depends on select_region_by_prompt."""
    stale_mask_id = uuid.uuid4()

    def chained_planner(
        _goal: str, _context: str, history: object = None
    ) -> PlannerOutcome:
        _ = history
        return PlannerOutcome(
            mode="plan",
            steps=[
                {
                    "tool": "select_region_by_prompt",
                    "params": {"prompt": "passerby", "layer_id": "l1"},
                },
                {"tool": "erase_selection", "params": {"layer_id": "l1"}},
            ],
        )

    monkeypatch.setattr("app.agent.graph.plan_with_llm", chained_planner)

    state: PlanGraphState = {
        "session_id": "sess",
        "user_prompt": "选中路人并消除",
        "base_revision_id": None,
        "plan_id": None,
        "steps": [],
        "status": "initial",
        "error": None,
        "use_llm": True,
        "canvas_context": f"selection=active (mask_asset_id={stale_mask_id})",
        "active_mask_id": str(stale_mask_id),
        "include_selection": True,
    }
    final_state = await plan_graph.ainvoke(state)
    assert final_state["status"] == "pending_confirm"
    assert final_state["error"] is None
    assert final_state["steps"][0]["tool_name"] == "select_region_by_prompt"
    assert final_state["steps"][1]["tool_name"] == "erase_selection"
    assert "mask_asset_id" not in final_state["steps"][1]["input_params"]


@pytest.mark.asyncio
async def test_advance_plan_resolves_upstream_selection_mask_across_revision_advance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Transitive select_region_by_prompt -> sync -> replace_selection keeps mask."""
    now = datetime.now(UTC)
    session_id = uuid.uuid4()
    plan_id = uuid.uuid4()
    select_run_id = uuid.uuid4()
    produced_mask_id = uuid.uuid4()
    doc = LayerDocument(
        canvas_width=400,
        canvas_height=400,
        active_layer_id="l1",
        layers=[LayerNode(id="l1", name="Base", role="base")],
    )
    rev0 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=0,
        document=doc.model_dump(mode="json"),
        action_summary="Init",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="Transitive Selection",
        current_revision_id=rev0.id,
        created_at=now,
        updated_at=now,
    )
    select_run = ToolRun(
        id=select_run_id,
        plan_id=plan_id,
        session_id=session_id,
        tool_name="select_region_by_prompt",
        input_params={"prompt": "sky"},
        status="succeeded",
        progress=100,
        result_data={"mask_asset_id": str(produced_mask_id)},
    )
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        user_prompt="选中天空调亮并替换",
        status="running",
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "select_region_by_prompt",
                "input_params": {"prompt": "sky"},
                "depends_on": [],
                "run_id": str(select_run_id),
                "status": "succeeded",
            },
            {
                "step_id": "step_2",
                "tool_name": "adjust_color",
                "input_params": {"layer_id": "l1", "exposure": 0.1},
                "depends_on": ["step_1"],
                "status": "pending",
            },
            {
                "step_id": "step_3",
                "tool_name": "replace_selection",
                "input_params": {"layer_id": "l1", "prompt": "sunset sky"},
                "depends_on": ["step_2"],
                "status": "pending",
            },
        ],
    )

    class _TransitiveDB(_FakePlanDB):
        def __init__(self) -> None:
            super().__init__(session, [rev0], plan)
            self.added: list[object] = []

        async def get(
            self, entity: type[object], pk: object, **kwargs: object
        ) -> object | None:
            if entity is ToolRun and pk == select_run_id:
                return select_run
            return await super().get(entity, pk, **kwargs)

        def add(self, obj: object) -> None:
            super().add(obj)
            self.added.append(obj)

        async def execute(self, stmt: object) -> MagicMock:
            sql = str(stmt)
            if "FROM agent_messages" in sql:
                res = MagicMock()
                res.scalars.return_value.all.return_value = [
                    {"mode": "plan", "include_selection": False}
                ]
                return res
            return await super().execute(stmt)

    db = _TransitiveDB()
    redis = AsyncMock()
    redis.hgetall.return_value = {}
    enqueue = AsyncMock()
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: redis)
    monkeypatch.setattr("app.services.plan_svc.ensure_queue_slot", AsyncMock())
    monkeypatch.setattr("app.services.plan_svc.QueueService.enqueue_tool_job", enqueue)

    await PlanService.advance_plan(plan, cast("Any", db))

    assert session.current_revision_id != rev0.id
    assert plan.dag_steps[1]["status"] == "succeeded"
    assert plan.dag_steps[2]["status"] == "queued"
    assert plan.dag_steps[2]["input_params"]["mask_asset_id"] == str(produced_mask_id)
    dispatched_run = next(item for item in db.added if isinstance(item, ToolRun))
    assert dispatched_run.tool_name == "replace_selection"
    assert dispatched_run.input_params["mask_asset_id"] == str(produced_mask_id)


class _VerifyTriggerDB(_FakePlanDB):
    """In-memory DB supporting AgentMessage linkage checks for verify triggers."""

    def __init__(
        self,
        session: EditSession,
        revisions: list[Revision],
        plan: ExecutionPlan,
        messages: list[AgentMessage],
    ) -> None:
        super().__init__(session, revisions, plan)
        self.messages = messages

    async def execute(self, stmt: object) -> MagicMock:
        sql = str(stmt)
        if "FROM agent_messages" in sql:
            params = cast("Any", stmt).compile().params
            plan_id = params.get("plan_id_1")
            matching = [
                msg
                for msg in self.messages
                if plan_id is None or msg.plan_id == plan_id
            ]
            res = MagicMock()
            res.scalars.return_value.all.return_value = matching
            res.scalar_one_or_none.return_value = matching[0] if matching else None
            return res
        return await super().execute(stmt)


@pytest.mark.asyncio
async def test_verify_trigger_sync_conversational_plan_records_revisions_and_enqueues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sync conversational plan records revisions, broadcasts, then enqueues verify."""
    now = datetime.now(UTC)
    session_id, plan_id = uuid.uuid4(), uuid.uuid4()
    doc = LayerDocument(
        canvas_width=400,
        canvas_height=400,
        active_layer_id="l1",
        layers=[LayerNode(id="l1", name="Base", role="base")],
    )
    rev0 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=0,
        document=doc.model_dump(mode="json"),
        action_summary="Init",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="Sync Verify Trigger",
        current_revision_id=rev0.id,
        created_at=now,
        updated_at=now,
    )
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        base_revision_id=rev0.id,
        user_prompt="水平翻转",
        status="running",
        verify_status="none",
        verify_round=0,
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
    msg = AgentMessage(
        id=uuid.uuid4(),
        session_id=session_id,
        role="assistant",
        content="Applying edit.",
        plan_id=plan_id,
        revision_id=rev0.id,
        meta={"mode": "plan"},
        created_at=now,
    )
    db = _VerifyTriggerDB(session, [rev0], plan, [msg])
    call_order: list[str] = []
    redis = AsyncMock()

    async def fake_publish(_channel: str, raw: str) -> int:
        await asyncio.sleep(0)
        payload = json.loads(raw)
        if payload.get("event_type") == "plan_updated":
            call_order.append(f"publish:{payload['status']}")
        return 1

    redis.publish.side_effect = fake_publish

    async def fake_enqueue_verify(sid: uuid.UUID, pid: uuid.UUID) -> str:
        await asyncio.sleep(0)
        call_order.append(f"enqueue:{sid}:{pid}")
        return f"verify:{pid}"

    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: redis)
    monkeypatch.setattr(
        "app.services.plan_svc.QueueService.enqueue_verify_job",
        fake_enqueue_verify,
    )

    await PlanService.advance_plan(plan, cast("Any", db))

    assert plan.status == "completed"
    assert plan.started_revision_id == rev0.id
    assert plan.completed_revision_id == session.current_revision_id
    assert plan.completed_revision_id != rev0.id
    assert plan.verify_status == "pending"
    assert call_order[-2:] == [
        "publish:completed",
        f"enqueue:{session_id}:{plan_id}",
    ]


@pytest.mark.asyncio
async def test_verify_trigger_async_conversational_plan_records_revisions_and_enqueues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Async conversational plan records revisions and enqueues verify once."""
    now = datetime.now(UTC)
    session_id, plan_id, run_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    doc = LayerDocument(
        canvas_width=400,
        canvas_height=400,
        active_layer_id="l1",
        layers=[LayerNode(id="l1", name="Base", role="base")],
    )
    rev0 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=0,
        document=doc.model_dump(mode="json"),
        action_summary="Init",
        created_at=now,
    )
    rev1 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=1,
        parent_revision_id=rev0.id,
        document=doc.model_dump(mode="json"),
        action_summary="Manual edit before confirm",
        created_at=now,
    )
    rev2 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=2,
        parent_revision_id=rev1.id,
        document=doc.model_dump(mode="json"),
        action_summary="Decomposed layers",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="Async Verify Trigger",
        current_revision_id=rev1.id,
        created_at=now,
        updated_at=now,
    )
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        base_revision_id=rev0.id,
        user_prompt="拆层",
        status="pending_confirm",
        verify_status="none",
        verify_round=0,
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "decompose_layers",
                "input_params": {},
                "depends_on": [],
                "status": "waiting",
            }
        ],
        created_at=now,
    )
    msg = AgentMessage(
        id=uuid.uuid4(),
        session_id=session_id,
        role="assistant",
        content="Prepared edit plan.",
        plan_id=plan_id,
        revision_id=rev0.id,
        meta={"mode": "plan"},
        created_at=now,
    )
    db = _VerifyTriggerDB(session, [rev0, rev1, rev2], plan, [msg])
    call_order: list[str] = []
    redis = AsyncMock()

    async def fake_publish(_channel: str, raw: str) -> int:
        await asyncio.sleep(0)
        payload = json.loads(raw)
        if payload.get("event_type") == "plan_updated":
            call_order.append(f"publish:{payload['status']}")
        return 1

    redis.publish.side_effect = fake_publish
    enqueue_verify = AsyncMock(
        side_effect=lambda sid, pid: (
            call_order.append(f"enqueue:{sid}:{pid}") or f"verify:{pid}"
        )
    )

    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: redis)
    monkeypatch.setattr("app.services.plan_svc.ensure_queue_slot", AsyncMock())
    monkeypatch.setattr(
        "app.services.plan_svc.QueueService.enqueue_tool_job", AsyncMock()
    )
    monkeypatch.setattr(
        "app.services.plan_svc.QueueService.enqueue_verify_job", enqueue_verify
    )

    await PlanService.confirm_plan(plan, cast("Any", db))
    assert plan.started_revision_id == rev1.id
    assert plan.status == "running"
    enqueue_verify.assert_not_awaited()

    dispatched_run_id = uuid.UUID(str(plan.dag_steps[0]["run_id"]))
    run = ToolRun(
        id=dispatched_run_id or run_id,
        plan_id=plan_id,
        session_id=session_id,
        tool_name="decompose_layers",
        input_params={},
        status="succeeded",
        result_data={"source": "cloud:test", "new_revision_id": str(rev2.id)},
    )
    session.current_revision_id = rev2.id

    await PlanService.advance_after_tool_run(cast("Any", db), run)
    assert call_order[-2:] == [
        "publish:completed",
        f"enqueue:{session_id}:{plan_id}",
    ]
    # Duplicate delivery must not enqueue a second verification job.
    await PlanService.advance_after_tool_run(cast("Any", db), run)

    assert plan.status == "completed"
    assert plan.started_revision_id == rev1.id
    assert plan.completed_revision_id == rev2.id
    assert plan.verify_status == "pending"
    enqueue_verify.assert_awaited_once_with(session_id, plan_id)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool_name", "verify_round"),
    [("revert_revision", 0), ("flip_horizontal", 1)],
)
async def test_verify_trigger_skips_revert_only_and_already_verified_plans(
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    verify_round: int,
) -> None:
    """Pure revert_revision or verify_round >= 1 sets skipped without enqueueing."""
    now = datetime.now(UTC)
    session_id, plan_id = uuid.uuid4(), uuid.uuid4()
    doc = LayerDocument(
        canvas_width=400,
        canvas_height=400,
        active_layer_id="l1",
        layers=[LayerNode(id="l1", name="Base", role="base")],
    )
    rev0 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=0,
        document=doc.model_dump(mode="json"),
        action_summary="Init",
        created_at=now,
    )
    rev1 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=1,
        parent_revision_id=rev0.id,
        document=doc.model_dump(mode="json"),
        action_summary="Edit",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="Skip Verify Trigger",
        current_revision_id=rev1.id,
        created_at=now,
        updated_at=now,
    )
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        base_revision_id=rev1.id,
        user_prompt="撤销" if tool_name == "revert_revision" else "翻转",
        status="running",
        verify_status="none",
        verify_round=verify_round,
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": tool_name,
                "input_params": {},
                "depends_on": [],
                "status": "pending",
            }
        ],
        created_at=now,
    )
    msg = AgentMessage(
        id=uuid.uuid4(),
        session_id=session_id,
        role="assistant",
        content="Applying edit.",
        plan_id=plan_id,
        revision_id=rev1.id,
        meta={"mode": "plan"},
        created_at=now,
    )
    db = _VerifyTriggerDB(session, [rev0, rev1], plan, [msg])
    enqueue_verify = AsyncMock()
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr(
        "app.services.plan_svc.QueueService.enqueue_verify_job", enqueue_verify
    )

    await PlanService.advance_plan(plan, cast("Any", db))

    assert plan.status == "completed"
    assert plan.verify_status == "skipped"
    enqueue_verify.assert_not_awaited()


@pytest.mark.asyncio
async def test_verify_trigger_queue_service_uses_dedup_job_id() -> None:
    """QueueService.enqueue_verify_job uses verify:{plan_id} deduplication key."""
    import app.services.queue_svc as q_module

    mock_pool = AsyncMock()
    mock_job = MagicMock()
    session_id, plan_id = uuid.uuid4(), uuid.uuid4()
    mock_job.job_id = f"verify:{plan_id}"
    mock_pool.enqueue_job.return_value = mock_job

    original_get_pool = q_module.get_arq_pool
    q_module.get_arq_pool = AsyncMock(return_value=mock_pool)
    try:
        job_id = await q_module.QueueService.enqueue_verify_job(session_id, plan_id)
        assert job_id == f"verify:{plan_id}"
        mock_pool.enqueue_job.assert_awaited_once_with(
            "verify_plan_job",
            str(session_id),
            str(plan_id),
            _job_id=f"verify:{plan_id}",
            _queue_name="q:control",
        )
    finally:
        q_module.get_arq_pool = original_get_pool


@pytest.mark.asyncio
async def test_verify_trigger_captures_latest_started_and_explicit_completed_revisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """started_revision_id uses locked session rev; completed uses new_revision_id."""
    now = datetime.now(UTC)
    session_id, plan_id, run_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    doc = LayerDocument(
        canvas_width=400,
        canvas_height=400,
        active_layer_id="l1",
        layers=[LayerNode(id="l1", name="Base", role="base")],
    )
    rev0 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=0,
        document=doc.model_dump(mode="json"),
        action_summary="Init",
        created_at=now,
    )
    rev1 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=1,
        parent_revision_id=rev0.id,
        document=doc.model_dump(mode="json"),
        action_summary="User edit before retry",
        created_at=now,
    )
    rev2 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=2,
        parent_revision_id=rev1.id,
        document=doc.model_dump(mode="json"),
        action_summary="Worker output",
        created_at=now,
    )
    rev3 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=3,
        parent_revision_id=rev2.id,
        document=doc.model_dump(mode="json"),
        action_summary="User edit right after step_completed",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="Race Guard",
        current_revision_id=rev1.id,
        created_at=now,
        updated_at=now,
    )
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        base_revision_id=rev0.id,
        started_revision_id=rev0.id,
        user_prompt="拆层",
        status="failed",
        verify_status="none",
        verify_round=0,
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "decompose_layers",
                "input_params": {},
                "depends_on": [],
                "run_id": str(run_id),
                "status": "failed",
            }
        ],
        created_at=now,
    )
    msg = AgentMessage(
        id=uuid.uuid4(),
        session_id=session_id,
        role="assistant",
        content="Applying edit.",
        plan_id=plan_id,
        revision_id=rev0.id,
        meta={"mode": "plan"},
        created_at=now,
    )
    db = _VerifyTriggerDB(session, [rev0, rev1, rev2, rev3], plan, [msg])
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: AsyncMock())
    monkeypatch.setattr("app.services.plan_svc.ensure_queue_slot", AsyncMock())
    monkeypatch.setattr(
        "app.services.plan_svc.QueueService.enqueue_tool_job", AsyncMock()
    )
    enqueue_verify = AsyncMock()
    monkeypatch.setattr(
        "app.services.plan_svc.QueueService.enqueue_verify_job", enqueue_verify
    )

    # Retrying when no step succeeded yet refreshes started_revision_id to rev1.
    await PlanService.retry_plan(plan, cast("Any", db))
    assert plan.started_revision_id == rev1.id

    dispatched_run_id = uuid.UUID(str(plan.dag_steps[0]["run_id"]))
    run = ToolRun(
        id=dispatched_run_id,
        plan_id=plan_id,
        session_id=session_id,
        tool_name="decompose_layers",
        input_params={},
        status="succeeded",
        result_data={"source": "cloud:test", "new_revision_id": str(rev2.id)},
    )
    # Simulate user advancing session to rev3 before advance_after_tool_run.
    session.current_revision_id = rev3.id

    await PlanService.advance_after_tool_run(cast("Any", db), run)
    assert plan.status == "completed"
    assert plan.completed_revision_id == rev2.id
    enqueue_verify.assert_awaited_once_with(session_id, plan_id)
