"""Tests for 4-category VLM QA self-check, bounded auto-retry, and ToolRun billing."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock
import uuid

import pytest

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
from app.schemas.plan import PlanResponse
from app.schemas.verify import QADefect, QAReport, VerifyVerdict
from app.services import usage_svc, verify_svc


class _FakeQADB:
    """In-memory AsyncSession stand-in capturing revisions, messages, and ToolRuns."""

    def __init__(
        self,
        session: EditSession,
        plan: ExecutionPlan,
        revisions: list[Revision] | None = None,
    ) -> None:
        self.session = session
        self.plan = plan
        self.revisions: dict[uuid.UUID, Revision] = {
            rev.id: rev for rev in (revisions or [])
        }
        self.messages: dict[uuid.UUID, AgentMessage] = {}
        self.tool_runs: dict[uuid.UUID, ToolRun] = {}
        self.locked = False

    def __call__(self) -> _FakeQADB:
        return self

    async def __aenter__(self) -> _FakeQADB:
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
        if entity is ToolRun and isinstance(pk, uuid.UUID):
            return self.tool_runs.get(pk)
        return None

    def add(self, obj: object) -> None:
        if isinstance(obj, Revision):
            self.revisions[obj.id] = obj
        elif isinstance(obj, AgentMessage):
            self.messages[obj.id] = obj
        elif isinstance(obj, ToolRun):
            self.tool_runs[obj.id] = obj

    async def flush(self) -> None:
        await asyncio.sleep(0)

    async def commit(self) -> None:
        await asyncio.sleep(0)
        self.locked = False

    async def rollback(self) -> None:
        await asyncio.sleep(0)
        self.locked = False

    async def refresh(self, _obj: object) -> None:
        await asyncio.sleep(0)

    async def execute(self, stmt: object) -> MagicMock:
        await asyncio.sleep(0)
        sql = str(stmt)
        result = MagicMock()
        if "FROM execution_plans" in sql:
            params = cast("Any", stmt).compile().params
            target_id = params.get("id_1")
            matched = self.plan if target_id in (None, self.plan.id) else None
            result.scalar_one_or_none.return_value = matched
            return result
        if "FROM agent_messages" in sql:
            if "agent_messages.id" in sql and "agent_messages.role" in sql:
                params = cast("Any", stmt).compile().params
                target_plan_id = params.get("plan_id_1")
                target_role = params.get("role_1")
                matched_msg = next(
                    (
                        msg
                        for msg in self.messages.values()
                        if (target_plan_id is None or msg.plan_id == target_plan_id)
                        and (target_role is None or msg.role == target_role)
                    ),
                    None,
                )
                result.scalar_one_or_none.return_value = (
                    matched_msg.id if matched_msg is not None else None
                )
                result.scalars.return_value.all.return_value = (
                    [matched_msg.id] if matched_msg is not None else []
                )
                return result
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


def _make_qa_fixture(
    *,
    user_prompt: str = "Remove background cleanly",
    qa_enabled: bool = True,
    qa_retry_count: int = 0,
    dag_steps: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    now = datetime.now(UTC)
    session_id = uuid.uuid4()
    user_id = uuid.uuid4()
    doc = LayerDocument(
        canvas_width=800,
        canvas_height=600,
        active_layer_id="layer_fg",
        layers=[
            LayerNode(
                id="layer_fg",
                name="Subject",
                kind="raster",
                role="subject",
                transform=Transform2D(x=0.0, y=0.0),
                adjustments=ColorAdjustments(),
                opacity=1.0,
                z_index=0,
            ),
        ],
    )
    rev0 = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=0,
        parent_revision_id=None,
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
        action_summary="Cutout",
        created_at=now + timedelta(seconds=1),
    )
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="QA Session",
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
        status="completed",
        verify_status="pending",
        verify_round=0,
        qa_enabled=qa_enabled,
        qa_retry_count=qa_retry_count,
        qa_report=None,
        dag_steps=dag_steps
        or [
            {
                "step_id": "step_1",
                "tool_name": "remove_background",
                "input_params": {"layer_id": "layer_fg"},
                "depends_on": [],
                "status": "succeeded",
            }
        ],
        created_at=now,
    )
    db = _FakeQADB(session=session, plan=plan, revisions=[rev0, rev1])
    redis_mock = MagicMock()
    redis_mock.publish = AsyncMock(return_value=1)
    return {
        "session": session,
        "plan": plan,
        "rev0": rev0,
        "rev1": rev1,
        "db": db,
        "redis": redis_mock,
    }


def _patch_common(monkeypatch: pytest.MonkeyPatch, db: _FakeQADB) -> None:
    async def fake_observe(*_args: object, **_kwargs: object) -> None:
        await asyncio.sleep(0)

    async def fake_commit_revision(
        _db: object,
        *,
        session_id: uuid.UUID,
        base_revision_id: uuid.UUID | None,
        document: LayerDocument,
        action_summary: str,
    ) -> Revision:
        await asyncio.sleep(0)
        rev = Revision(
            id=uuid.uuid4(),
            session_id=session_id,
            revision_number=len(db.revisions),
            parent_revision_id=base_revision_id,
            document=document.model_dump(mode="json"),
            action_summary=action_summary,
            created_at=datetime.now(UTC),
        )
        db.add(rev)
        db.session.current_revision_id = rev.id
        return rev

    monkeypatch.setattr(verify_svc, "observe_canvas", fake_observe)
    monkeypatch.setattr(verify_svc, "commit_revision", fake_commit_revision)
    monkeypatch.setattr(
        verify_svc, "publish_revision_updated", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        verify_svc, "publish_session_event", AsyncMock(return_value=None)
    )


@pytest.mark.asyncio
async def test_qa_pass_persists_structured_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Clean four-category QA pass persists qa_report and sets verify_status=passed."""
    fx = _make_qa_fixture()
    _patch_common(monkeypatch, fx["db"])
    monkeypatch.setattr(settings, "vision_provider_mode", "hybrid")
    monkeypatch.setattr(settings, "agent_qa_enabled", True)

    async def fake_vlm(**_kwargs: object) -> VerifyVerdict:
        await asyncio.sleep(0)
        return VerifyVerdict(
            verdict="pass",
            summary="Visual check passed.",
            issues=[],
            defects=[],
        )

    monkeypatch.setattr(verify_svc, "evaluate_with_vlm", fake_vlm)

    result = await verify_svc.run_plan_verification(
        cast("Any", fx["db"]),
        fx["redis"],
        session_id=fx["session"].id,
        plan_id=fx["plan"].id,
    )

    assert result["status"] == "passed"
    assert fx["plan"].verify_status == "passed"
    assert fx["plan"].qa_retry_count == 0
    assert len(fx["db"].tool_runs) == 0

    report = QAReport.model_validate(fx["plan"].qa_report)
    assert report.verdict == "pass"
    assert report.defects == []
    assert report.retry_count == 0
    assert report.mode == "vlm"


@pytest.mark.asyncio
async def test_qa_disabled_skips_without_vlm_or_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Disabling QA on settings or plan skips evaluation cleanly."""
    fx = _make_qa_fixture(qa_enabled=False)
    _patch_common(monkeypatch, fx["db"])
    vlm_spy = AsyncMock()
    monkeypatch.setattr(verify_svc, "evaluate_with_vlm", vlm_spy)

    result = await verify_svc.run_plan_verification(
        cast("Any", fx["db"]),
        fx["redis"],
        session_id=fx["session"].id,
        plan_id=fx["plan"].id,
    )

    assert result["status"] == "skipped"
    assert fx["plan"].verify_status == "skipped"
    assert fx["plan"].status == "completed"
    assert vlm_spy.await_count == 0
    assert len(fx["db"].revisions) == 2


@pytest.mark.asyncio
async def test_sync_fixable_defect_triggers_lock_free_retry_reobserve_and_billing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sync-fixable defect retries once, releases lock, re-observes, and bills."""
    fx = _make_qa_fixture(
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "move_layer",
                "input_params": {"layer_id": "layer_fg", "x": -40.0, "y": -20.0},
                "depends_on": [],
                "status": "succeeded",
            }
        ]
    )
    # Place layer out of bounds so crop_out_of_bounds retry mutates the document.
    fx["rev1"].document["layers"][0]["transform"]["x"] = -40.0
    fx["rev1"].document["layers"][0]["transform"]["y"] = -20.0
    _patch_common(monkeypatch, fx["db"])
    monkeypatch.setattr(settings, "vision_provider_mode", "hybrid")
    monkeypatch.setattr(settings, "agent_qa_enabled", True)
    monkeypatch.setattr(settings, "agent_qa_max_retries", 1)

    observed_rev_ids: list[uuid.UUID] = []

    async def spy_observe(
        _db: object,
        *,
        revision_id: uuid.UUID,
        **_kwargs: object,
    ) -> MagicMock:
        await asyncio.sleep(0)
        observed_rev_ids.append(revision_id)
        obs = MagicMock()
        obs.revision_id = revision_id
        obs.diagnostics = None
        return obs

    monkeypatch.setattr(verify_svc, "observe_canvas", spy_observe)

    calls = 0
    reeval_after_obs_ids: list[uuid.UUID | None] = []

    async def fake_vlm(**kwargs: object) -> VerifyVerdict:
        nonlocal calls
        await asyncio.sleep(0)
        calls += 1
        # Row locks MUST never be held while waiting on remote VLM calls.
        assert fx["db"].locked is False
        after_obs = kwargs.get("after_obs")
        reeval_after_obs_ids.append(getattr(after_obs, "revision_id", None))
        if calls == 1:
            return VerifyVerdict(
                verdict="auto_retry",
                summary="Detected out-of-bounds layer.",
                issues=["Layer shifted outside canvas"],
                defects=[
                    QADefect(
                        category="crop_out_of_bounds",
                        severity="high",
                        detail="Subject positioned at negative offset",
                    )
                ],
            )
        return VerifyVerdict(
            verdict="pass",
            summary="Clean after retry.",
            issues=[],
            defects=[],
        )

    monkeypatch.setattr(verify_svc, "evaluate_with_vlm", fake_vlm)

    result = await verify_svc.run_plan_verification(
        cast("Any", fx["db"]),
        fx["redis"],
        session_id=fx["session"].id,
        plan_id=fx["plan"].id,
    )

    assert calls == 2
    assert result["status"] == "retried_passed"
    assert fx["plan"].verify_status == "retried_passed"
    assert fx["plan"].qa_retry_count == 1
    assert len(fx["db"].tool_runs) == 1

    retry_run = next(iter(fx["db"].tool_runs.values()))
    assert retry_run.plan_id == fx["plan"].id
    assert retry_run.session_id == fx["session"].id
    assert retry_run.tool_name == "move_layer"
    assert retry_run.status == "succeeded"
    assert retry_run.output_revision_id is not None

    # Re-evaluation MUST observe the newly committed retried revision.
    assert retry_run.output_revision_id in observed_rev_ids
    assert reeval_after_obs_ids[1] == retry_run.output_revision_id

    cost, duration_ms, source = usage_svc._extract_run_metrics(retry_run)
    assert cost == pytest.approx(0.0)
    assert duration_ms is not None and duration_ms >= 1
    assert source == "qa-retry:move_layer"

    report = QAReport.model_validate(fx["plan"].qa_report)
    assert report.verdict == "pass"
    assert report.retry_count == 1
    assert len(report.provenance) == 1
    prov = report.provenance[0]
    assert prov.attempt == 1
    assert prov.tool_run_id == retry_run.id
    assert prov.retried_revision_id == retry_run.output_revision_id
    assert prov.trigger_defects == ["crop_out_of_bounds"]
    assert prov.outcome == "retried_passed"

    plan_resp = PlanResponse.model_validate(fx["plan"])
    assert plan_resp.verify_status == "retried_passed"
    assert plan_resp.qa_retry_count == 1
    assert plan_resp.qa_report is not None


@pytest.mark.asyncio
async def test_async_visual_defects_downgrade_without_empty_revision_or_billing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Async defects downgrade directly without empty revision or billing."""
    fx = _make_qa_fixture()
    _patch_common(monkeypatch, fx["db"])
    monkeypatch.setattr(settings, "vision_provider_mode", "hybrid")
    monkeypatch.setattr(settings, "agent_qa_enabled", True)
    monkeypatch.setattr(settings, "agent_qa_max_retries", 1)

    calls = 0

    async def halo_vlm(**_kwargs: object) -> VerifyVerdict:
        nonlocal calls
        await asyncio.sleep(0)
        calls += 1
        return VerifyVerdict(
            verdict="auto_retry",
            summary="Detected cutout halo.",
            issues=["Cutout halo along hair edge"],
            defects=[
                QADefect(
                    category="cutout_halo",
                    severity="high",
                    detail="White halo around subject outline",
                    suggested_param_patch={"feather_px": 1},
                )
            ],
        )

    monkeypatch.setattr(verify_svc, "evaluate_with_vlm", halo_vlm)

    result = await verify_svc.run_plan_verification(
        cast("Any", fx["db"]),
        fx["redis"],
        session_id=fx["session"].id,
        plan_id=fx["plan"].id,
    )

    assert calls == 1
    assert result["status"] == "needs_user_action"
    assert fx["plan"].verify_status == "needs_user_action"
    assert fx["plan"].qa_retry_count == 0
    assert len(fx["db"].tool_runs) == 0
    assert len(fx["db"].revisions) == 2


@pytest.mark.asyncio
async def test_persistent_defect_stops_after_one_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A second retry MUST never execute even if re-evaluation returns auto_retry."""
    fx = _make_qa_fixture(
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "move_layer",
                "input_params": {"layer_id": "layer_fg", "x": -30.0, "y": -15.0},
                "depends_on": [],
                "status": "succeeded",
            }
        ]
    )
    fx["rev1"].document["layers"][0]["transform"]["x"] = -30.0
    fx["rev1"].document["layers"][0]["transform"]["y"] = -15.0
    _patch_common(monkeypatch, fx["db"])
    monkeypatch.setattr(settings, "vision_provider_mode", "hybrid")
    monkeypatch.setattr(settings, "agent_qa_enabled", True)
    monkeypatch.setattr(settings, "agent_qa_max_retries", 1)

    calls = 0

    async def always_retry_vlm(**_kwargs: object) -> VerifyVerdict:
        nonlocal calls
        await asyncio.sleep(0)
        calls += 1
        assert fx["db"].locked is False
        return VerifyVerdict(
            verdict="auto_retry",
            summary="Crop still out of bounds.",
            issues=["Subject out of bounds"],
            defects=[
                QADefect(
                    category="crop_out_of_bounds",
                    severity="high",
                    detail="Layer extends outside canvas",
                )
            ],
        )

    monkeypatch.setattr(verify_svc, "evaluate_with_vlm", always_retry_vlm)

    result = await verify_svc.run_plan_verification(
        cast("Any", fx["db"]),
        fx["redis"],
        session_id=fx["session"].id,
        plan_id=fx["plan"].id,
    )

    assert calls == 2
    assert result["status"] == "needs_user_action"
    assert fx["plan"].verify_status == "needs_user_action"
    assert fx["plan"].qa_retry_count == 1
    assert len(fx["db"].tool_runs) == 1
    report = QAReport.model_validate(fx["plan"].qa_report)
    assert report.provenance[0].outcome == "retried_failed"


@pytest.mark.asyncio
async def test_redis_publish_failure_does_not_overwrite_committed_verify_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Transient Redis error in publish_revision_updated preserves committed status."""
    fx = _make_qa_fixture(user_prompt="Remove background [qa-retry]")
    _patch_common(monkeypatch, fx["db"])
    monkeypatch.setattr(settings, "vision_provider_mode", "mock")
    monkeypatch.setattr(settings, "agent_qa_enabled", True)
    monkeypatch.setattr(settings, "agent_qa_max_retries", 1)
    monkeypatch.setattr(
        verify_svc,
        "publish_revision_updated",
        AsyncMock(side_effect=RuntimeError("redis down")),
    )

    result = await verify_svc.run_plan_verification(
        cast("Any", fx["db"]),
        fx["redis"],
        session_id=fx["session"].id,
        plan_id=fx["plan"].id,
    )

    assert result["status"] == "retried_passed"
    assert fx["plan"].verify_status == "retried_passed"


@pytest.mark.asyncio
async def test_concurrent_user_edit_aborts_automatic_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Optimistic lock mismatch aborts automatic retry with aborted_conflict."""
    fx = _make_qa_fixture()
    _patch_common(monkeypatch, fx["db"])
    monkeypatch.setattr(settings, "vision_provider_mode", "hybrid")
    monkeypatch.setattr(settings, "agent_qa_enabled", True)

    async def conflict_vlm(**_kwargs: object) -> VerifyVerdict:
        await asyncio.sleep(0)
        # Simulate user committing a manual edit while VLM is running
        fx["session"].current_revision_id = uuid.uuid4()
        return VerifyVerdict(
            verdict="auto_retry",
            summary="Crop out of bounds.",
            issues=["Crop exceeds canvas"],
            defects=[
                QADefect(
                    category="crop_out_of_bounds",
                    severity="medium",
                    detail="Subject cropped at top edge",
                )
            ],
        )

    monkeypatch.setattr(verify_svc, "evaluate_with_vlm", conflict_vlm)

    result = await verify_svc.run_plan_verification(
        cast("Any", fx["db"]),
        fx["redis"],
        session_id=fx["session"].id,
        plan_id=fx["plan"].id,
    )

    assert result["status"] == "needs_user_action"
    assert fx["plan"].verify_status == "needs_user_action"
    assert fx["plan"].qa_retry_count == 0
    assert len(fx["db"].tool_runs) == 0
    assert len(fx["db"].revisions) == 2
    report = QAReport.model_validate(fx["plan"].qa_report)
    assert len(report.provenance) == 1
    assert report.provenance[0].outcome == "aborted_conflict"
    assert report.provenance[0].retried_revision_id is None


@pytest.mark.asyncio
async def test_mock_mode_qa_retry_and_fail_triggers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """VISION_PROVIDER_MODE=mock runs deterministic [qa-retry] and [qa-fail] loops."""
    monkeypatch.setattr(settings, "vision_provider_mode", "mock")
    monkeypatch.setattr(settings, "agent_qa_enabled", True)
    monkeypatch.setattr(settings, "agent_qa_max_retries", 1)

    vlm_spy = AsyncMock()
    monkeypatch.setattr(verify_svc, "evaluate_with_vlm", vlm_spy)

    # 1. [qa-retry] -> retried_passed
    fx_retry = _make_qa_fixture(user_prompt="Remove background [qa-retry]")
    _patch_common(monkeypatch, fx_retry["db"])
    res_retry = await verify_svc.run_plan_verification(
        cast("Any", fx_retry["db"]),
        fx_retry["redis"],
        session_id=fx_retry["session"].id,
        plan_id=fx_retry["plan"].id,
    )
    assert res_retry["status"] == "retried_passed"
    assert fx_retry["plan"].verify_status == "retried_passed"
    assert fx_retry["plan"].qa_retry_count == 1
    assert len(fx_retry["db"].tool_runs) == 1
    report_retry = QAReport.model_validate(fx_retry["plan"].qa_report)
    assert report_retry.mode == "mock"
    assert report_retry.provenance[0].outcome == "retried_passed"
    assert report_retry.provenance[0].tool_run_id is not None

    # 2. [qa-fail] -> needs_user_action after 1 retry
    fx_fail = _make_qa_fixture(user_prompt="Retouch portrait [qa-fail]")
    _patch_common(monkeypatch, fx_fail["db"])
    res_fail = await verify_svc.run_plan_verification(
        cast("Any", fx_fail["db"]),
        fx_fail["redis"],
        session_id=fx_fail["session"].id,
        plan_id=fx_fail["plan"].id,
    )
    assert res_fail["status"] == "needs_user_action"
    assert fx_fail["plan"].verify_status == "needs_user_action"
    assert fx_fail["plan"].qa_retry_count == 1
    report_fail = QAReport.model_validate(fx_fail["plan"].qa_report)
    assert report_fail.mode == "mock"
    assert report_fail.provenance[0].outcome == "retried_failed"

    # Zero live VLM calls in mock mode
    assert vlm_spy.await_count == 0


@pytest.mark.asyncio
async def test_reeval_timeout_marks_plan_skipped_and_publishes_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Post-retry VLM timeout sets skipped and still publishes tx1 revision."""
    fx = _make_qa_fixture(
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "move_layer",
                "input_params": {"layer_id": "layer_fg", "x": -40.0, "y": -20.0},
                "depends_on": [],
                "status": "succeeded",
            }
        ]
    )
    fx["rev1"].document["layers"][0]["transform"]["x"] = -40.0
    fx["rev1"].document["layers"][0]["transform"]["y"] = -20.0
    _patch_common(monkeypatch, fx["db"])
    publish_rev_spy = AsyncMock(return_value=None)
    monkeypatch.setattr(verify_svc, "publish_revision_updated", publish_rev_spy)
    monkeypatch.setattr(settings, "vision_provider_mode", "hybrid")
    monkeypatch.setattr(settings, "agent_qa_enabled", True)
    monkeypatch.setattr(settings, "agent_qa_max_retries", 1)

    calls = 0

    async def timeout_on_reeval(**_kwargs: object) -> VerifyVerdict:
        nonlocal calls
        await asyncio.sleep(0)
        calls += 1
        if calls == 1:
            return VerifyVerdict(
                verdict="auto_retry",
                summary="Out of bounds.",
                issues=["Layer out of bounds"],
                defects=[
                    QADefect(
                        category="crop_out_of_bounds",
                        severity="high",
                        detail="Layer outside canvas",
                    )
                ],
            )
        raise TimeoutError("VLM re-evaluation timed out")

    monkeypatch.setattr(verify_svc, "evaluate_with_vlm", timeout_on_reeval)

    result = await verify_svc.run_plan_verification(
        cast("Any", fx["db"]),
        fx["redis"],
        session_id=fx["session"].id,
        plan_id=fx["plan"].id,
    )

    assert calls == 2
    assert result["status"] == "skipped"
    assert fx["plan"].verify_status == "skipped"
    assert fx["plan"].verify_round == 1
    assert fx["plan"].status == "completed"
    assert fx["plan"].qa_retry_count == 1
    assert publish_rev_spy.await_count == 1
    report = QAReport.model_validate(fx["plan"].qa_report)
    assert report.retry_count == 1
    assert len(report.provenance) == 1
    assert report.provenance[0].retried_revision_id is not None
    assert report.provenance[0].outcome == "retried_failed"


@pytest.mark.asyncio
async def test_reeval_error_marks_plan_skipped_instead_of_retried_passed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Post-retry VLM runtime error NEVER falls back to Level 1 pass/retried_passed."""
    fx = _make_qa_fixture(
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "move_layer",
                "input_params": {"layer_id": "layer_fg", "x": -15.0, "y": -10.0},
                "depends_on": [],
                "status": "succeeded",
            }
        ]
    )
    fx["rev1"].document["layers"][0]["transform"]["x"] = -15.0
    fx["rev1"].document["layers"][0]["transform"]["y"] = -10.0
    _patch_common(monkeypatch, fx["db"])
    monkeypatch.setattr(settings, "vision_provider_mode", "hybrid")
    monkeypatch.setattr(settings, "agent_qa_enabled", True)
    monkeypatch.setattr(settings, "agent_qa_max_retries", 1)

    calls = 0

    async def error_on_reeval(**_kwargs: object) -> VerifyVerdict:
        nonlocal calls
        await asyncio.sleep(0)
        calls += 1
        if calls == 1:
            return VerifyVerdict(
                verdict="auto_retry",
                summary="Out of bounds.",
                issues=["Layer out of bounds"],
                defects=[
                    QADefect(
                        category="crop_out_of_bounds",
                        severity="high",
                        detail="Layer outside canvas",
                    )
                ],
            )
        raise RuntimeError("Upstream VLM 502 error")

    monkeypatch.setattr(verify_svc, "evaluate_with_vlm", error_on_reeval)

    result = await verify_svc.run_plan_verification(
        cast("Any", fx["db"]),
        fx["redis"],
        session_id=fx["session"].id,
        plan_id=fx["plan"].id,
    )

    assert result["status"] == "skipped"
    assert fx["plan"].verify_status == "skipped"
    assert fx["plan"].verify_status != "retried_passed"
    assert fx["plan"].verify_round == 1
    assert fx["plan"].status == "completed"


@pytest.mark.asyncio
async def test_concurrent_redelivered_verify_job_is_noop_during_reeval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Advancing verify_round=1 in tx1 blocks redelivered jobs during VLM re-eval."""
    fx = _make_qa_fixture(
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "move_layer",
                "input_params": {"layer_id": "layer_fg", "x": -25.0, "y": -25.0},
                "depends_on": [],
                "status": "succeeded",
            }
        ]
    )
    fx["rev1"].document["layers"][0]["transform"]["x"] = -25.0
    fx["rev1"].document["layers"][0]["transform"]["y"] = -25.0
    _patch_common(monkeypatch, fx["db"])
    publish_rev_spy = AsyncMock(return_value=None)
    monkeypatch.setattr(verify_svc, "publish_revision_updated", publish_rev_spy)
    monkeypatch.setattr(settings, "vision_provider_mode", "hybrid")
    monkeypatch.setattr(settings, "agent_qa_enabled", True)
    monkeypatch.setattr(settings, "agent_qa_max_retries", 1)

    vlm_calls = 0
    redelivered_result: dict[str, Any] = {}

    async def vlm_with_redelivery(**_kwargs: object) -> VerifyVerdict:
        nonlocal vlm_calls, redelivered_result
        await asyncio.sleep(0)
        vlm_calls += 1
        if vlm_calls == 1:
            return VerifyVerdict(
                verdict="auto_retry",
                summary="Out of bounds.",
                issues=["Layer outside canvas"],
                defects=[
                    QADefect(
                        category="crop_out_of_bounds",
                        severity="high",
                        detail="Layer outside canvas",
                    )
                ],
            )
        # During post-retry VLM re-eval, tx1 must already have set verify_round=1
        # and published revision_updated.
        assert fx["plan"].verify_round == 1
        assert publish_rev_spy.await_count == 1
        redelivered_result = await verify_svc.run_plan_verification(
            cast("Any", fx["db"]),
            fx["redis"],
            session_id=fx["session"].id,
            plan_id=fx["plan"].id,
        )
        return VerifyVerdict(
            verdict="pass",
            summary="Clean after retry.",
            issues=[],
            defects=[],
        )

    monkeypatch.setattr(verify_svc, "evaluate_with_vlm", vlm_with_redelivery)

    first_result = await verify_svc.run_plan_verification(
        cast("Any", fx["db"]),
        fx["redis"],
        session_id=fx["session"].id,
        plan_id=fx["plan"].id,
    )

    assert vlm_calls == 2
    assert redelivered_result == {"status": "skipped", "reason": "ineligible"}
    assert first_result["status"] == "retried_passed"
    assert fx["plan"].verify_status == "retried_passed"
    assert publish_rev_spy.await_count == 1
    verify_messages = [
        msg for msg in fx["db"].messages.values() if msg.role == "verify"
    ]
    assert len(verify_messages) == 1


@pytest.mark.asyncio
async def test_tx2_concurrent_existing_verify_message_prevents_duplicate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """tx2 idempotency guard exits cleanly when a verify message already exists."""
    fx = _make_qa_fixture(
        dag_steps=[
            {
                "step_id": "step_1",
                "tool_name": "move_layer",
                "input_params": {"layer_id": "layer_fg", "x": -10.0, "y": -10.0},
                "depends_on": [],
                "status": "succeeded",
            }
        ]
    )
    fx["rev1"].document["layers"][0]["transform"]["x"] = -10.0
    fx["rev1"].document["layers"][0]["transform"]["y"] = -10.0
    _patch_common(monkeypatch, fx["db"])
    monkeypatch.setattr(settings, "vision_provider_mode", "hybrid")
    monkeypatch.setattr(settings, "agent_qa_enabled", True)
    monkeypatch.setattr(settings, "agent_qa_max_retries", 1)

    calls = 0

    async def vlm_inserts_preexisting_msg(**_kwargs: object) -> VerifyVerdict:
        nonlocal calls
        await asyncio.sleep(0)
        calls += 1
        if calls == 1:
            return VerifyVerdict(
                verdict="auto_retry",
                summary="Out of bounds.",
                issues=["Layer outside canvas"],
                defects=[
                    QADefect(
                        category="crop_out_of_bounds",
                        severity="high",
                        detail="Layer outside canvas",
                    )
                ],
            )
        # Simulate another worker having already persisted a verify message before tx2.
        fx["plan"].verify_status = "retried_passed"
        existing = AgentMessage(
            id=uuid.uuid4(),
            session_id=fx["session"].id,
            role="verify",
            content="Already persisted",
            plan_id=fx["plan"].id,
            revision_id=fx["session"].current_revision_id,
            meta={},
            created_at=datetime.now(UTC),
        )
        fx["db"].add(existing)
        return VerifyVerdict(verdict="pass", summary="Duplicate", issues=[], defects=[])

    monkeypatch.setattr(verify_svc, "evaluate_with_vlm", vlm_inserts_preexisting_msg)

    result = await verify_svc.run_plan_verification(
        cast("Any", fx["db"]),
        fx["redis"],
        session_id=fx["session"].id,
        plan_id=fx["plan"].id,
    )

    assert result["reason"] == "already_verified"
    verify_messages = [
        msg for msg in fx["db"].messages.values() if msg.role == "verify"
    ]
    assert len(verify_messages) == 1


def test_sync_qa_retry_cost_is_zero_in_billing() -> None:
    """In-process synchronous QA retry ToolRun records zero external cost."""
    doc = LayerDocument(
        canvas_width=800,
        canvas_height=600,
        active_layer_id="layer_text_1",
        layers=[
            LayerNode(
                id="layer_text_1",
                name="Title",
                kind="text",
                role="text",
                text_content="Sale",
                font_size=64,
                font_color="#FFFFFF",
                transform=Transform2D(x=900.0, y=700.0),
                adjustments=ColorAdjustments(),
                opacity=1.0,
                z_index=1,
            )
        ],
    )
    defect = QADefect(
        category="text_anomaly",
        severity="high",
        detail="Text layer 'Title' out_of_bounds",
        layer_id="layer_text_1",
    )
    tool_name, merged_params, _adjusted = verify_svc._build_retry_adjustment(
        [
            {
                "tool_name": "update_text_layer",
                "input_params": {"layer_id": "layer_text_1", "font_size": 64},
            }
        ],
        [defect],
    )
    updated, changed = verify_svc._apply_qa_retry_to_document(
        doc, tool_name, merged_params, [defect]
    )
    assert changed is True
    assert updated.layers[0].font_size == 48
    assert updated.layers[0].transform.x <= 680.0
    assert updated.layers[0].transform.y <= 536.0

    # Verify cost accounting helper returns 0.0 when trace cost is 0.0.
    run = ToolRun(
        id=uuid.uuid4(),
        plan_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        tool_name=tool_name,
        input_params=merged_params,
        status="succeeded",
        progress=100,
        result_data={
            "trace": {
                "source": f"qa-retry:{tool_name}",
                "cost": 0.0,
                "duration_ms": 5,
                "qa_retry": True,
            }
        },
    )
    cost, _duration_ms, _source = usage_svc._extract_run_metrics(run)
    assert cost == pytest.approx(0.0)


def test_defect_layer_id_scopes_text_clamping_only_to_targeted_layer() -> None:
    """Propagating defect.layer_id restricts text clamping to the targeted layer."""
    doc = LayerDocument(
        canvas_width=800,
        canvas_height=600,
        active_layer_id="text_target",
        layers=[
            LayerNode(
                id="text_target",
                name="Target Title",
                kind="text",
                role="text",
                text_content="Target",
                font_size=60,
                font_color="#FFFFFF",
                transform=Transform2D(x=950.0, y=720.0),
                adjustments=ColorAdjustments(),
                opacity=1.0,
                z_index=1,
            ),
            LayerNode(
                id="text_other",
                name="Unrelated Text",
                kind="text",
                role="text",
                text_content="Other",
                font_size=72,
                font_color="#FFFFFF",
                transform=Transform2D(x=920.0, y=680.0),
                adjustments=ColorAdjustments(),
                opacity=1.0,
                z_index=2,
            ),
        ],
    )
    defect = QADefect(
        category="text_anomaly",
        severity="high",
        detail="Text layer 'Target Title' out_of_bounds",
        layer_id="text_target",
    )
    tool_name, merged_params, adjusted_params = verify_svc._build_retry_adjustment(
        [{"tool_name": "add_text_layer", "input_params": {"text": "Target"}}],
        [defect],
    )
    assert merged_params["target_layer_id"] == "text_target"
    assert merged_params["layer_id"] == "text_target"
    assert adjusted_params["target_layer_id"] == "text_target"

    updated, changed = verify_svc._apply_qa_retry_to_document(
        doc, tool_name, merged_params, [defect]
    )
    assert changed is True
    target_layer = next(layer for layer in updated.layers if layer.id == "text_target")
    other_layer = next(layer for layer in updated.layers if layer.id == "text_other")

    assert target_layer.transform.x == pytest.approx(680.0)
    assert target_layer.transform.y == pytest.approx(536.0)
    assert target_layer.font_size == 48
    # Non-targeted text layer MUST remain untouched.
    assert other_layer.transform.x == pytest.approx(920.0)
    assert other_layer.transform.y == pytest.approx(680.0)
    assert other_layer.font_size == 72


def test_low_contrast_text_defect_mutates_target_font_color() -> None:
    """low_contrast defect applies contrasting font_color on targeted layer."""
    doc = LayerDocument(
        canvas_width=800,
        canvas_height=600,
        active_layer_id="text_light",
        layers=[
            LayerNode(
                id="text_light",
                name="Light Headline",
                kind="text",
                role="text",
                text_content="Bright Banner",
                font_size=36,
                font_color="#FFFFFF",
                transform=Transform2D(x=100.0, y=100.0),
                adjustments=ColorAdjustments(),
                opacity=1.0,
                z_index=1,
            ),
            LayerNode(
                id="text_dark",
                name="Dark Subtitle",
                kind="text",
                role="text",
                text_content="Dark Banner",
                font_size=28,
                font_color="#222222",
                transform=Transform2D(x=100.0, y=200.0),
                adjustments=ColorAdjustments(),
                opacity=1.0,
                z_index=2,
            ),
        ],
    )

    # 1. Light text (#FFFFFF) with low_contrast flips to dark fallback (#111111)
    light_defect = QADefect(
        category="text_anomaly",
        severity="medium",
        detail="Text layer 'Light Headline' low_contrast against white background",
        layer_id="text_light",
        suggested_param_patch={"font_color": "#FFFFFF"},
    )
    tool_name, merged_params, _ = verify_svc._build_retry_adjustment(
        [
            {
                "tool_name": "update_text_layer",
                "input_params": {"layer_id": "text_light"},
            }
        ],
        [light_defect],
    )
    updated_light, changed_light = verify_svc._apply_qa_retry_to_document(
        doc, tool_name, merged_params, [light_defect]
    )
    assert changed_light is True
    assert updated_light.layers[0].font_color == "#111111"
    assert updated_light.layers[1].font_color == "#222222"

    # 2. Dark text (#222222) with low_contrast flips to white fallback (#FFFFFF)
    dark_defect = QADefect(
        category="text_anomaly",
        severity="medium",
        detail="Text layer 'Dark Subtitle' low_contrast against dark background",
        layer_id="text_dark",
    )
    tool_name_2, merged_params_2, _ = verify_svc._build_retry_adjustment(
        [{"tool_name": "update_text_layer", "input_params": {"layer_id": "text_dark"}}],
        [dark_defect],
    )
    updated_dark, changed_dark = verify_svc._apply_qa_retry_to_document(
        doc, tool_name_2, merged_params_2, [dark_defect]
    )
    assert changed_dark is True
    assert updated_dark.layers[0].font_color == "#FFFFFF"
    assert updated_dark.layers[1].font_color == "#FFFFFF"
