"""Regression tests for periodic plan recovery."""

# ruff: file-ignore[any-type, unused-async]

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
import subprocess
from typing import Any
from unittest.mock import AsyncMock
import uuid

from arq.jobs import JobStatus
import pytest

from app.models.plan import ExecutionPlan
from app.models.tool_run import ToolRun
from app.services.plan_recovery import recover_plans
from app.services.plan_svc import PlanService
from app.services.queue_svc import QueueService


class _Result:
    def __init__(self, value: Any) -> None:
        self.value = value

    def scalars(self) -> _Result:
        return self

    def all(self) -> list[Any]:
        return self.value

    def scalar_one_or_none(self) -> Any:
        return self.value


class _Database:
    def __init__(self, plans: list[ExecutionPlan], runs: list[ToolRun]) -> None:
        self.plans = {plan.id: plan for plan in plans}
        self.runs = {run.id: run for run in runs}
        self.locked = False

    def __call__(self) -> _Database:
        return self

    async def __aenter__(self) -> _Database:
        return self

    async def __aexit__(self, *args: Any) -> None:
        self.locked = False

    async def execute(self, statement: Any) -> _Result:
        if getattr(statement, "is_update", False):
            params = statement.compile().params
            run = self.runs.get(params.get("id_1"))
            expected = params.get("status_1")
            if run is None or run.status != expected:
                return _Result(None)
            for column, bind in statement._values.items():
                setattr(run, column.key, bind.value)
            return _Result(run)
        if statement.column_descriptions[0]["expr"] is ExecutionPlan.id:
            return _Result(
                [
                    plan.id
                    for plan in self.plans.values()
                    if plan.status in {"running", "queued"}
                ]
            )
        if statement.column_descriptions[0]["expr"] is ToolRun:
            return _Result(
                [
                    run
                    for run in self.runs.values()
                    if run.status in {"queued", "running"}
                ]
            )
        self.locked = statement._for_update_arg is not None
        plan_id = statement.compile().params["id_1"]
        return _Result(self.plans.get(plan_id))

    async def get(self, model: Any, key: uuid.UUID, **kwargs: Any) -> Any:
        if kwargs.get("with_for_update"):
            self.locked = True
        return (self.plans if model is ExecutionPlan else self.runs).get(key)

    async def commit(self) -> None:
        self.locked = False

    async def refresh(self, value: Any) -> None:
        pass


def _plan(
    status: str = "running", step_status: str = "queued"
) -> tuple[ExecutionPlan, ToolRun]:
    plan_id, session_id, run_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        status=status,
        user_prompt="test",
        dag_steps=[
            {
                "step_id": "a",
                "tool_name": "generate_image",
                "input_params": {},
                "depends_on": [],
                "status": step_status,
                "run_id": str(run_id),
            }
        ],
    )
    run = ToolRun(
        id=run_id,
        plan_id=plan_id,
        session_id=session_id,
        tool_name="generate_image",
        input_params={},
        status="queued",
    )
    return plan, run


@pytest.mark.asyncio
async def test_retry_enqueue_outside_lock_and_continue_after_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retry jobs without locks, isolating failures between plans."""
    first, first_run = _plan()
    second, second_run = _plan()
    db = _Database([first, second], [first_run, second_run])
    calls: list[uuid.UUID] = []

    async def enqueue(
        session_id: uuid.UUID, run_id: uuid.UUID, name: str, params: dict[str, Any]
    ) -> str:
        assert not db.locked
        calls.append(run_id)
        if run_id == first_run.id:
            raise ConnectionError("redis unavailable")
        return str(run_id)

    advance = AsyncMock()
    monkeypatch.setattr(QueueService, "enqueue_tool_job", enqueue)
    monkeypatch.setattr(PlanService, "advance_plan", advance)
    monkeypatch.setattr("app.services.plan_recovery.get_arq_pool", AsyncMock())
    monkeypatch.setattr(
        "app.services.plan_recovery.Job.status",
        AsyncMock(return_value=JobStatus.queued),
    )
    await recover_plans({"db_session_factory": db})
    assert calls == [first_run.id, second_run.id]
    assert first_run.status == "queued"
    assert advance.await_count == 2
    retry = AsyncMock(return_value=str(first_run.id))
    monkeypatch.setattr(QueueService, "enqueue_tool_job", retry)
    await recover_plans({"db_session_factory": db})
    assert retry.await_count == 2
    assert retry.await_args_list[0].args[1] == first_run.id


@pytest.mark.asyncio
async def test_terminal_run_is_merged_and_duplicate_pass_is_harmless(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Merge a missed completion exactly once across recovery passes."""
    plan, run = _plan()
    run.status = "succeeded"
    db = _Database([plan], [run])
    publish = AsyncMock()
    enqueue = AsyncMock()
    monkeypatch.setattr("app.services.plan_svc._publish_plan_updated", publish)
    monkeypatch.setattr(QueueService, "enqueue_tool_job", enqueue)
    await recover_plans({"db_session_factory": db})
    await recover_plans({"db_session_factory": db})
    assert plan.status == "completed"
    assert plan.dag_steps[0]["status"] == "succeeded"
    enqueue.assert_not_awaited()
    assert publish.await_count == 1


@pytest.mark.asyncio
async def test_stale_run_and_waiting_plan_do_not_advance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ignore stale receipts and avoid advancing plans awaiting confirmation."""
    plan, run = _plan(status="queued", step_status="cancelled")
    run.status = "succeeded"
    db = _Database([plan], [run])
    advance = AsyncMock()
    merge = AsyncMock()
    monkeypatch.setattr(PlanService, "advance_plan", advance)
    monkeypatch.setattr(PlanService, "advance_after_tool_run", merge)
    await recover_plans({"db_session_factory": db})
    assert plan.dag_steps[0]["status"] == "cancelled"
    advance.assert_not_awaited()
    merge.assert_not_awaited()


@pytest.mark.asyncio
async def test_running_plan_with_pending_steps_is_advanced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resume a running plan even when no runs have been dispatched."""
    plan, run = _plan(step_status="pending")
    plan.dag_steps[0]["run_id"] = None
    db = _Database([plan], [run])
    advance = AsyncMock()
    monkeypatch.setattr(PlanService, "advance_plan", advance)
    await recover_plans({"db_session_factory": db})
    advance.assert_awaited_once_with(plan, db)


def test_started_at_migration_offline() -> None:
    """Backfill only existing running rows using the migration execution time."""
    backend = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [
            "alembic",
            "upgrade",
            "0005_plan_nullable_base_revision:0006_tool_run_started_at",
            "--sql",
        ],
        cwd=backend,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "ADD COLUMN started_at TIMESTAMP WITH TIME ZONE" in result.stdout
    assert (
        "UPDATE tool_runs SET started_at = statement_timestamp() "
        "WHERE status = 'running' AND started_at IS NULL"
    ) in result.stdout


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("started_ago", "expired"),
    [
        (timedelta(seconds=301), True),
        (timedelta(seconds=299), False),
        (timedelta(0), False),
        (None, False),
    ],
)
async def test_running_expiry(
    monkeypatch: pytest.MonkeyPatch, started_ago: timedelta | None, expired: bool
) -> None:
    """Expire executions past their tool deadline without touching fresh runs."""
    plan, run = _plan(step_status="running")
    run.status = "running"
    run.started_at = (
        datetime.now(UTC) - started_ago if started_ago is not None else None
    )
    db = _Database([plan], [run])

    async def merge(db_session: Any, expired_run: ToolRun) -> None:
        plan.dag_steps[0]["status"] = "failed"
        plan.status = "failed"

    merge_mock = AsyncMock(side_effect=merge)
    enqueue = AsyncMock()
    monkeypatch.setattr(PlanService, "advance_after_tool_run", merge_mock)
    monkeypatch.setattr(PlanService, "advance_plan", AsyncMock())
    monkeypatch.setattr(QueueService, "enqueue_tool_job", enqueue)
    await recover_plans({"db_session_factory": db})
    assert run.status == ("failed" if expired else "running")
    assert (run.finished_at is not None) == expired
    assert merge_mock.await_count == int(expired)
    if expired:
        assert run.error_message == "Task execution expired; please retry"
        assert run.error_code == "job.timeout"
        assert run.error_params == {
            "task": "generate_image",
            "deadline_seconds": 300,
        }
    enqueue.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("job_status", "run_after_status", "failed"),
    [
        (JobStatus.complete, "queued", True),
        (JobStatus.complete, "running", False),
        (JobStatus.queued, "queued", False),
        (JobStatus.in_progress, "queued", False),
        (JobStatus.not_found, "queued", False),
    ],
)
async def test_completed_queued_job_recovery(
    monkeypatch: pytest.MonkeyPatch,
    job_status: JobStatus,
    run_after_status: str,
    failed: bool,
) -> None:
    """Only fail a queued run if ARQ completed and its locked state is unchanged."""
    plan, run = _plan()
    db = _Database([plan], [run])
    merge = AsyncMock()

    async def status(*args: Any) -> JobStatus:
        assert not db.locked
        run.status = run_after_status
        return job_status

    monkeypatch.setattr(QueueService, "enqueue_tool_job", AsyncMock())
    monkeypatch.setattr("app.services.plan_recovery.get_arq_pool", AsyncMock())
    monkeypatch.setattr("app.services.plan_recovery.Job.status", status)
    monkeypatch.setattr(PlanService, "advance_after_tool_run", merge)
    monkeypatch.setattr(PlanService, "advance_plan", AsyncMock())
    await recover_plans({"db_session_factory": db})
    assert run.status == ("failed" if failed else run_after_status)
    assert merge.await_count == int(failed)
    if failed:
        assert run.error_message == "Task expired before execution; please retry"


@pytest.mark.asyncio
async def test_replaced_run_is_not_replayed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ignore a stale run after a retry replaces its binding."""
    plan, run = _plan()
    run.status = "succeeded"
    db = _Database([plan], [run])
    original_execute = db.execute

    async def execute(statement: Any) -> _Result:
        if statement.column_descriptions[0]["expr"] is ExecutionPlan:
            plan.dag_steps[0]["run_id"] = str(uuid.uuid4())
        return await original_execute(statement)

    db.execute = execute  # type: ignore[method-assign]
    merge = AsyncMock()
    monkeypatch.setattr(PlanService, "advance_after_tool_run", merge)
    monkeypatch.setattr(PlanService, "advance_plan", AsyncMock())
    await recover_plans({"db_session_factory": db})
    merge.assert_not_awaited()
    assert plan.dag_steps[0]["status"] == "queued"


@pytest.mark.asyncio
async def test_cancellation_between_snapshot_and_recheck(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Honor cancellation occurring after the snapshot was taken."""
    plan, run = _plan()
    db = _Database([plan], [run])
    original_execute = db.execute

    async def execute(statement: Any) -> _Result:
        if statement.column_descriptions[0]["expr"] is ExecutionPlan:
            plan.status = "cancelled"
            run.status = "cancelled"
            plan.dag_steps[0]["status"] = "cancelled"
        return await original_execute(statement)

    db.execute = execute  # type: ignore[method-assign]
    enqueue = AsyncMock()
    advance = AsyncMock()
    monkeypatch.setattr(QueueService, "enqueue_tool_job", enqueue)
    monkeypatch.setattr(PlanService, "advance_plan", advance)
    monkeypatch.setattr("app.services.plan_recovery.get_arq_pool", AsyncMock())
    monkeypatch.setattr(
        "app.services.plan_recovery.Job.status",
        AsyncMock(return_value=JobStatus.queued),
    )
    await recover_plans({"db_session_factory": db})
    enqueue.assert_not_awaited()
    advance.assert_not_awaited()
    assert plan.status == "cancelled"
