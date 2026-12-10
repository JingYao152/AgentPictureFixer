"""Unit tests for ARQ worker execution and queue service."""

from __future__ import annotations

import asyncio
import hashlib
import json
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, MagicMock
import uuid

from fastapi import status
import httpx
import pytest

from app.api.auth import get_current_user
from app.core.config import settings
from app.core.database import get_db_session
from app.core.errors import (
    ErrorCode,
    SelectionEmptyError,
    SelectionGroundingFailedError,
)
from app.main import app
from app.models.asset import Asset
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.models.user import User
from app.providers.adapters import PromptUnsupportedError
from app.providers.base import TaskResult
from app.providers.mock_provider import MockVisionProvider
from app.providers.tasks import VisionTask
from app.schemas.layer_doc import (
    ColorAdjustments,
    CropBox,
    LayerDocument,
    LayerNode,
    Transform2D,
)
from app.services.layer_guard import LayerLockedError
from app.services.queue_svc import QueueService
from app.services.selection_svc import SelectionService
from app.services.storage_svc import StorageService

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

from app.worker.worker import (
    OcrProviderUnavailableError,
    _reject_mock_in_strict,
    _replace_decomposed_layers,
    _resolve_document_layer,
    execute_tool_job,
    publish_session_event,
)


@pytest.fixture(autouse=True)
def _admit_session_execution(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep endpoint tests independent of the live session admission gate.

    Args:
        monkeypatch: Pytest patching helper.
    """
    monkeypatch.setattr("app.api.sessions.ensure_session_execution_slot", AsyncMock())


@pytest.mark.asyncio
async def test_publish_session_event() -> None:
    """Verify session event serialization and Redis Pub/Sub publishing."""
    mock_redis = AsyncMock()
    session_id = str(uuid.uuid4())
    payload = {
        "event_type": "progress",
        "progress": 50,
        "status": "running",
    }

    await publish_session_event(mock_redis, session_id, payload)
    mock_redis.publish.assert_awaited_once()
    args, _ = mock_redis.publish.call_args
    assert args[0] == f"session:{session_id}:events"
    assert '"event_type": "progress"' in args[1]


@pytest.mark.asyncio
async def test_execute_tool_job_success(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify tool execution, DB status update, and progress emission."""
    mock_redis = AsyncMock()
    mock_db = AsyncMock()

    run_id = uuid.uuid4()
    sess_id = uuid.uuid4()

    advance = AsyncMock()
    monkeypatch.setattr(
        "app.services.plan_svc.PlanService.advance_after_tool_run", advance
    )
    tool_run = ToolRun(
        id=run_id,
        plan_id=uuid.uuid4(),
        session_id=sess_id,
        tool_name="generate_image",
        input_params={"prompt": "Sunrise landscape", "count": 1},
        status="queued",
        progress=0,
    )
    edit_session = EditSession(
        id=sess_id,
        user_id=uuid.uuid4(),
        title="Session",
        candidate_asset_ids=[],
    )

    # Mock DB query results
    tool_run_res = MagicMock()
    tool_run_res.scalar_one_or_none.return_value = tool_run
    mock_db.execute.return_value = tool_run_res
    mock_db.get.return_value = edit_session

    # Mock async session factory
    session_factory = MagicMock()
    session_factory.return_value.__aenter__.return_value = mock_db
    session_factory.return_value.__aexit__.return_value = None

    ctx: dict[str, Any] = {
        "redis": mock_redis,
        "db_session_factory": session_factory,
        "vision_provider": MockVisionProvider(step_delay=0.0),
    }

    res = await execute_tool_job(
        ctx,
        session_id=str(sess_id),
        tool_run_id=str(run_id),
        tool_name="generate_image",
        input_params={"prompt": "Sunrise landscape", "count": 1},
    )

    advance.assert_awaited_once_with(mock_db, tool_run)
    assert res["status"] == "succeeded"
    assert res["progress"] == 100
    assert tool_run.status == "succeeded"
    assert tool_run.started_at is not None
    assert tool_run.progress == 100
    assert len(res["data"]["generated_asset_ids"]) == 1
    assert res["data"]["source"] == "mock"
    assert tool_run.result_data == res["data"]
    assert edit_session.candidate_asset_ids == [
        uuid.UUID(res["data"]["generated_asset_ids"][0])
    ]

    events = [json.loads(call.args[1]) for call in mock_redis.publish.call_args_list]
    progress_values = [
        event["progress"] for event in events if event.get("event_type") == "progress"
    ]
    assert progress_values == sorted(progress_values)
    assert progress_values[0] >= 0
    assert progress_values[-1] <= 100


@pytest.mark.asyncio
async def test_generate_job_forwards_dimensions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify generation forwards explicit width and height to the provider."""
    image = (await MockVisionProvider(step_delay=0.0).generate_image("x", 64, 64, 1))[0]
    mock_redis = AsyncMock()
    mock_db = AsyncMock()
    run_id = uuid.uuid4()
    sess_id = uuid.uuid4()

    monkeypatch.setattr(
        "app.services.plan_svc.PlanService.advance_after_tool_run", AsyncMock()
    )
    params = {"prompt": "x", "count": 1, "width": 512, "height": 384}
    tool_run = ToolRun(
        id=run_id,
        session_id=sess_id,
        tool_name="generate_image",
        input_params=params,
        status="queued",
        progress=0,
    )
    edit_session = EditSession(
        id=sess_id, user_id=uuid.uuid4(), title="Session", candidate_asset_ids=[]
    )
    tool_run_res = MagicMock()
    tool_run_res.scalar_one_or_none.return_value = tool_run
    mock_db.execute.return_value = tool_run_res
    mock_db.get.return_value = edit_session

    session_factory = MagicMock()
    session_factory.return_value.__aenter__.return_value = mock_db
    session_factory.return_value.__aexit__.return_value = None

    provider = MagicMock()
    provider.run_task = AsyncMock(
        return_value=TaskResult(output=[image], source="test")
    )
    ctx: dict[str, Any] = {
        "redis": mock_redis,
        "db_session_factory": session_factory,
        "vision_provider": provider,
    }

    await execute_tool_job(
        ctx,
        session_id=str(sess_id),
        tool_run_id=str(run_id),
        tool_name="generate_image",
        input_params=params,
    )

    kwargs = provider.run_task.await_args.kwargs
    assert kwargs["width"] == 512
    assert kwargs["height"] == 384
    assert kwargs["count"] == 1


@pytest.mark.asyncio
async def test_execute_tool_job_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify worker exception handling and failure event emission."""
    mock_redis = AsyncMock()
    mock_db = AsyncMock()

    run_id = uuid.uuid4()
    sess_id = uuid.uuid4()

    tool_run = ToolRun(
        id=run_id,
        session_id=sess_id,
        tool_name="generate_image",
        input_params={},
        plan_id=uuid.uuid4(),
        status="queued",
        progress=0,
    )
    advance = AsyncMock()
    monkeypatch.setattr(
        "app.services.plan_svc.PlanService.advance_after_tool_run", advance
    )

    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = tool_run
    mock_db.execute.return_value = mock_result

    session_factory = MagicMock()
    session_factory.return_value.__aenter__.return_value = mock_db
    session_factory.return_value.__aexit__.return_value = None

    failing_provider = AsyncMock()
    failing_provider.run_task.side_effect = RuntimeError("GPU Out of Memory")

    ctx: dict[str, Any] = {
        "redis": mock_redis,
        "db_session_factory": session_factory,
        "vision_provider": failing_provider,
    }

    with pytest.raises(RuntimeError, match="GPU Out of Memory"):
        await execute_tool_job(
            ctx,
            session_id=str(sess_id),
            tool_run_id=str(run_id),
            tool_name="generate_image",
            input_params={"prompt": "Fail prompt"},
        )

    advance.assert_awaited_once_with(mock_db, tool_run)
    assert tool_run.status == "failed"
    assert tool_run.error_message == "Task execution failed; please retry"
    assert tool_run.error_code == ErrorCode.TASK_EXECUTION_FAILED
    assert tool_run.error_params == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool_name", "output", "raises"),
    [
        ("generate_image", [b"image"], False),
        ("generate_image", [b"image"], True),
        ("remove_background", b"image", False),
        ("decompose_layers", {"background": b"image", "subject": b"image"}, False),
        ("inpaint", b"image", False),
        ("relight", b"image", False),
        ("upscale", b"image", False),
    ],
)
async def test_stopped_run_cannot_commit_results(
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    output: bytes | list[bytes] | dict[str, bytes],
    raises: bool,
) -> None:
    """A terminal status observed after the provider prevents result writes."""
    from app.worker import worker

    run_id, session_id = uuid.uuid4(), uuid.uuid4()
    run = ToolRun(
        id=run_id,
        session_id=session_id,
        tool_name=tool_name,
        input_params={},
        status="queued",
        progress=0,
    )
    src_asset_id = uuid.uuid4()
    rev_id = uuid.uuid4()
    upscale_doc = LayerDocument(
        canvas_width=64,
        canvas_height=64,
        active_layer_id="base",
        layers=[
            LayerNode(
                id="base",
                name="Base",
                kind="raster",
                role="base",
                asset_id=src_asset_id,
            )
        ],
    )
    upscale_rev = Revision(
        id=rev_id,
        session_id=session_id,
        revision_number=0,
        document=upscale_doc.model_dump(mode="json"),
    )
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        current_revision_id=rev_id if tool_name == "upscale" else None,
        candidate_asset_ids=[],
    )
    src_asset = Asset(
        id=src_asset_id,
        user_id=session.user_id,
        storage_key="src.png",
        mime_type="image/png",
        width=64,
        height=64,
        file_size=10,
        has_alpha=False,
    )
    db = AsyncMock()
    query_result = MagicMock()
    query_result.scalar_one_or_none.return_value = run
    db.execute.return_value = query_result
    db.get.return_value = session
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = db
    provider = AsyncMock()

    def stop_run(*args: object, **kwargs: object) -> TaskResult:
        run.status = "failed"
        if raises:
            raise RuntimeError("provider failed")
        return TaskResult(output=output, source="test")

    provider.run_task.side_effect = stop_run
    save_asset = AsyncMock()
    monkeypatch.setattr(worker, "_save_asset", save_asset)
    monkeypatch.setattr(
        worker, "_get_base_image_bytes", AsyncMock(return_value=b"base")
    )
    # Supply a non-empty mask so inpainting reaches the provider.
    input_params = (
        {"mask_asset_id": str(uuid.uuid4())} if tool_name == "inpaint" else {}
    )
    if tool_name == "inpaint":
        import pyvips

        mask_bytes = bytes(
            pyvips.Image.black(8, 8)
            .new_from_image([255])
            .cast("uchar")
            .write_to_buffer(".png")
        )
    else:
        mask_bytes = b"mask"
    monkeypatch.setattr(
        worker.StorageService, "read_file_bytes", AsyncMock(return_value=mask_bytes)
    )
    mask = MagicMock(storage_key="mask", user_id=session.user_id)

    def _get_entity(cls: type[object], pk: object, **_kwargs: object) -> object | None:
        if cls == EditSession:
            return session
        if cls == Revision and pk == rev_id:
            return upscale_rev
        if cls == Asset and pk == src_asset_id:
            return src_asset
        return mask

    db.get.side_effect = _get_entity

    result = await execute_tool_job(
        {
            "redis": AsyncMock(),
            "db_session_factory": factory,
            "vision_provider": provider,
        },
        str(session_id),
        str(run_id),
        tool_name,
        input_params,
    )

    assert result == {"status": "failed"}
    assert run.status == "failed"
    expected_rev_id = rev_id if tool_name == "upscale" else None
    assert session.current_revision_id == expected_rev_id
    assert session.candidate_asset_ids == []
    save_asset.assert_not_awaited()
    db.add.assert_not_called()
    db.rollback.assert_awaited()


@pytest.mark.asyncio
async def test_running_redelivery_does_not_stop_live_run() -> None:
    """Redelivery cannot infer that an existing execution has died."""
    run = ToolRun(id=uuid.uuid4(), status="running", progress=40)
    db = AsyncMock()
    query_result = MagicMock()
    query_result.scalar_one_or_none.return_value = run
    db.execute.return_value = query_result
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = db
    provider = AsyncMock()

    with pytest.raises(RuntimeError):
        await execute_tool_job(
            {
                "redis": AsyncMock(),
                "db_session_factory": factory,
                "vision_provider": provider,
            },
            str(uuid.uuid4()),
            str(run.id),
            "generate_image",
            {},
        )

    assert run.status == "running"
    provider.run_task.assert_not_awaited()


@pytest.mark.asyncio
async def test_recovery_cron_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reconcile at startup and once per minute through the deferred import."""
    from app.services import plan_recovery
    from app.worker.worker import WorkerSettings, recover_plans

    reconcile = AsyncMock()
    monkeypatch.setattr(plan_recovery, "recover_plans", reconcile)
    ctx: dict[str, Any] = {}
    await recover_plans(ctx)
    reconcile.assert_awaited_once_with(ctx)
    assert WorkerSettings.job_timeout == settings.worker_job_timeout_seconds
    job = WorkerSettings.cron_jobs[0]
    assert job.coroutine is recover_plans
    assert job.second == 0
    assert job.run_at_startup is True


@pytest.mark.asyncio
async def test_queue_service_enqueue() -> None:
    """Verify QueueService enqueues job with straight-through job_id."""
    mock_pool = AsyncMock()
    mock_job = MagicMock()
    mock_job.job_id = "test-job-id"
    mock_pool.enqueue_job.return_value = mock_job

    import app.services.queue_svc as q_module

    original_get_pool = q_module.get_arq_pool
    q_module.get_arq_pool = AsyncMock(return_value=mock_pool)

    try:
        sess_id = uuid.uuid4()
        run_id = uuid.uuid4()

        job_id = await QueueService.enqueue_tool_job(
            session_id=sess_id,
            tool_run_id=run_id,
            tool_name="generate_image",
            input_params={"prompt": "Test"},
        )

        assert job_id == "test-job-id"
        mock_pool.enqueue_job.assert_awaited_once_with(
            "execute_tool_job",
            str(sess_id),
            str(run_id),
            "generate_image",
            {"prompt": "Test"},
            _job_id=str(run_id),
            _queue_name="q:io_cloud",
        )
    finally:
        q_module.get_arq_pool = original_get_pool


@pytest.mark.asyncio
async def test_execute_tool_job_remove_background(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify remove_background executes, persists new Asset, and creates Revision."""
    import asyncio

    from app.services.storage_svc import storage_service

    mock_redis = AsyncMock()
    mock_db = AsyncMock()

    run_id = uuid.uuid4()
    sess_id = uuid.uuid4()
    rev0_id = uuid.uuid4()

    tool_run = ToolRun(
        id=run_id,
        session_id=sess_id,
        tool_name="remove_background",
        input_params={},
        status="queued",
        progress=0,
    )
    edit_session = EditSession(
        id=sess_id,
        user_id=uuid.uuid4(),
        title="Session",
        current_revision_id=rev0_id,
        candidate_asset_ids=[],
    )
    doc0 = LayerDocument(canvas_width=800, canvas_height=600)
    rev0 = Revision(
        id=rev0_id,
        session_id=sess_id,
        revision_number=0,
        document=doc0.model_dump(),
    )

    tool_run_res = MagicMock()
    tool_run_res.scalar_one_or_none.return_value = tool_run
    mock_db.execute.return_value = tool_run_res

    def mock_get(
        entity_cls: type[object], pk: object, **kwargs: object
    ) -> object | None:
        if entity_cls == EditSession and pk == sess_id:
            return edit_session
        if entity_cls == Revision and pk == rev0_id:
            return rev0
        return None

    mock_db.get.side_effect = mock_get

    async def mock_save(key: str, data: bytes, content_type: str) -> None:
        del key, data, content_type
        await asyncio.sleep(0)

    monkeypatch.setattr(storage_service, "save_file_bytes", mock_save)

    session_factory = MagicMock()
    session_factory.return_value.__aenter__.return_value = mock_db
    session_factory.return_value.__aexit__.return_value = None

    ctx: dict[str, Any] = {
        "redis": mock_redis,
        "db_session_factory": session_factory,
        "vision_provider": MockVisionProvider(step_delay=0.0),
    }

    res = await execute_tool_job(
        ctx,
        session_id=str(sess_id),
        tool_run_id=str(run_id),
        tool_name="remove_background",
        input_params={},
    )

    assert res["status"] == "succeeded"
    assert tool_run.status == "succeeded"
    assert "new_asset_id" in res["data"]
    assert "new_revision_id" in res["data"]
    assert edit_session.current_revision_id is not None
    assert str(edit_session.current_revision_id) == res["data"]["new_revision_id"]


@pytest.mark.asyncio
async def test_execute_tool_job_decompose_layers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify decompose_layers creates subject and background layers."""
    import asyncio

    from app.services.storage_svc import storage_service

    mock_redis = AsyncMock()
    mock_db = AsyncMock()

    run_id = uuid.uuid4()
    sess_id = uuid.uuid4()

    tool_run = ToolRun(
        id=run_id,
        session_id=sess_id,
        tool_name="decompose_layers",
        input_params={},
        status="queued",
        progress=0,
    )
    edit_session = EditSession(
        id=sess_id,
        user_id=uuid.uuid4(),
        title="Session",
        current_revision_id=None,
        candidate_asset_ids=[],
    )

    tool_run_res = MagicMock()
    tool_run_res.scalar_one_or_none.return_value = tool_run
    mock_db.execute.return_value = tool_run_res
    mock_db.get.return_value = edit_session

    async def mock_save(key: str, data: bytes, content_type: str) -> None:
        del key, data, content_type
        await asyncio.sleep(0)

    monkeypatch.setattr(storage_service, "save_file_bytes", mock_save)

    session_factory = MagicMock()
    session_factory.return_value.__aenter__.return_value = mock_db
    session_factory.return_value.__aexit__.return_value = None

    ctx: dict[str, Any] = {
        "redis": mock_redis,
        "db_session_factory": session_factory,
        "vision_provider": MockVisionProvider(step_delay=0.0),
    }

    res = await execute_tool_job(
        ctx,
        session_id=str(sess_id),
        tool_run_id=str(run_id),
        tool_name="decompose_layers",
        input_params={},
    )

    assert res["status"] == "succeeded"
    assert "subject_asset_id" in res["data"]
    assert "background_asset_id" in res["data"]
    assert "new_revision_id" in res["data"]


@pytest.mark.asyncio
async def test_execute_tool_job_timeout_records_timeout_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A provider timeout fails the run with the stable timeout code."""
    from app.providers.cloud_provider import ProviderTimeoutError
    from app.worker import worker

    mock_redis = AsyncMock()
    mock_db = AsyncMock()
    run_id, sess_id = uuid.uuid4(), uuid.uuid4()
    tool_run = ToolRun(
        id=run_id,
        plan_id=uuid.uuid4(),
        session_id=sess_id,
        tool_name="remove_background",
        input_params={},
        status="queued",
        progress=0,
    )
    edit_session = EditSession(
        id=sess_id, user_id=uuid.uuid4(), title="Session", candidate_asset_ids=[]
    )
    query_result = MagicMock()
    query_result.scalar_one_or_none.return_value = tool_run
    mock_db.execute.return_value = query_result
    mock_db.get.return_value = edit_session
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = mock_db
    factory.return_value.__aexit__.return_value = None

    provider = AsyncMock()
    provider.run_task.side_effect = ProviderTimeoutError("Cloud request timed out")
    monkeypatch.setattr(
        worker, "_get_base_image_bytes", AsyncMock(return_value=b"base")
    )
    advance = AsyncMock()
    monkeypatch.setattr(
        "app.services.plan_svc.PlanService.advance_after_tool_run", advance
    )

    with pytest.raises(ProviderTimeoutError):
        await execute_tool_job(
            {
                "redis": mock_redis,
                "db_session_factory": factory,
                "vision_provider": provider,
            },
            str(sess_id),
            str(run_id),
            "remove_background",
            {},
        )

    assert tool_run.status == "failed"
    assert tool_run.error_code == ErrorCode.TASK_TIMEOUT
    assert tool_run.error_message == "Task timed out; please retry"
    events = [json.loads(call.args[1]) for call in mock_redis.publish.call_args_list]
    error_events = [event for event in events if event.get("event_type") == "error"]
    assert error_events[0]["error_code"] == ErrorCode.TASK_TIMEOUT
    advance.assert_awaited_once_with(mock_db, tool_run)


@pytest.mark.asyncio
async def test_execute_tool_job_records_provider_provenance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Successful runs record the source, fallback reason, and estimated cost."""
    mock_redis = AsyncMock()
    mock_db = AsyncMock()
    run_id, sess_id = uuid.uuid4(), uuid.uuid4()
    tool_run = ToolRun(
        id=run_id,
        session_id=sess_id,
        tool_name="generate_image",
        input_params={"prompt": "cup", "count": 1},
        status="queued",
        progress=0,
    )
    edit_session = EditSession(
        id=sess_id, user_id=uuid.uuid4(), title="Session", candidate_asset_ids=[]
    )
    query_result = MagicMock()
    query_result.scalar_one_or_none.return_value = tool_run
    mock_db.execute.return_value = query_result
    mock_db.get.return_value = edit_session
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = mock_db
    factory.return_value.__aexit__.return_value = None

    images = await MockVisionProvider(step_delay=0.0).generate_image("cup", 32, 32, 1)
    provider = AsyncMock()
    provider.run_task.return_value = TaskResult(
        output=images,
        source="cloud:paid/model",
        fallback_reason=None,
        cost=0.25,
    )
    monkeypatch.setattr(
        "app.services.plan_svc.PlanService.advance_after_tool_run", AsyncMock()
    )

    result = await execute_tool_job(
        {
            "redis": mock_redis,
            "db_session_factory": factory,
            "vision_provider": provider,
        },
        str(sess_id),
        str(run_id),
        "generate_image",
        {"prompt": "cup", "count": 1},
    )

    assert result["status"] == "succeeded"
    assert tool_run.result_data is not None
    assert tool_run.result_data["source"] == "cloud:paid/model"
    assert tool_run.result_data["fallback_reason"] is None
    assert tool_run.result_data["cost"] == pytest.approx(0.25)
    trace = tool_run.result_data["trace"]
    assert trace["tool_name"] == "generate_image"
    assert trace["cost"] == pytest.approx(0.25)
    assert trace["duration_ms"] >= 0
    assert trace["attempts"] == []
    assert trace["attempts_truncated"] is False


@pytest.mark.asyncio
async def test_execute_tool_job_uses_active_selection_when_mask_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An inpaint run without an explicit mask uses the active selection."""
    from app.models.asset import Asset
    from app.worker import worker

    mock_redis = AsyncMock()
    mock_db = AsyncMock()
    run_id, sess_id = uuid.uuid4(), uuid.uuid4()
    mask_id = uuid.uuid4()
    tool_run = ToolRun(
        id=run_id,
        session_id=sess_id,
        tool_name="inpaint",
        input_params={"prompt": "fix"},
        status="queued",
        progress=0,
    )
    edit_session = EditSession(
        id=sess_id, user_id=uuid.uuid4(), title="Session", candidate_asset_ids=[]
    )
    mask_asset = Asset(
        id=mask_id,
        user_id=edit_session.user_id,
        storage_key="mask.png",
        mime_type="image/png",
        width=10,
        height=10,
        file_size=10,
        has_alpha=True,
    )
    new_asset = Asset(
        id=uuid.uuid4(),
        user_id=edit_session.user_id,
        storage_key="out.png",
        mime_type="image/png",
        width=10,
        height=10,
        file_size=10,
        has_alpha=False,
    )
    query_result = MagicMock()
    query_result.scalar_one_or_none.return_value = tool_run
    mock_db.execute.return_value = query_result

    def mock_get(
        entity_cls: type[object], pk: object, **kwargs: object
    ) -> object | None:
        if entity_cls is EditSession:
            return edit_session
        if entity_cls is Asset and pk == mask_id:
            return mask_asset
        return None

    mock_db.get.side_effect = mock_get
    mock_db.add = MagicMock()
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = mock_db
    factory.return_value.__aexit__.return_value = None

    provider = AsyncMock()
    provider.run_task.return_value = TaskResult(
        output=b"inpainted", source="cloud:fill/model"
    )
    monkeypatch.setattr(
        worker, "_get_base_image_bytes", AsyncMock(return_value=b"base")
    )
    monkeypatch.setattr(worker, "_save_asset", AsyncMock(return_value=new_asset))
    monkeypatch.setattr(
        worker, "resolve_mask_asset_id", AsyncMock(return_value=mask_id)
    )
    mask_bytes = _mask_png(10, 10)
    monkeypatch.setattr(
        worker.StorageService,
        "read_file_bytes",
        AsyncMock(return_value=mask_bytes),
    )
    monkeypatch.setattr(
        "app.services.plan_svc.PlanService.advance_after_tool_run", AsyncMock()
    )

    result = await execute_tool_job(
        {
            "redis": mock_redis,
            "db_session_factory": factory,
            "vision_provider": provider,
        },
        str(sess_id),
        str(run_id),
        "inpaint",
        {"prompt": "fix"},
    )

    assert result["status"] == "succeeded"
    assert provider.run_task.call_args.kwargs["mask_data"] == mask_bytes


# ==============================================================================
# New asynchronous branches: selection, extraction, background, outpaint
# ==============================================================================


async def _png(width: int, height: int) -> bytes:
    """Build a deterministic raster image for a test canvas.

    Returns:
        PNG bytes of the requested size.
    """
    images = await MockVisionProvider(step_delay=0.0).generate_image(
        "test", width, height, 1
    )
    return images[0]


def _mask_png(width: int, height: int) -> bytes:
    """Build a white-centre mask matching a source image size.

    Returns:
        Single-band PNG mask bytes.
    """
    import pyvips

    mask = pyvips.Image.black(width, height).new_from_image(0).cast("uchar")
    box = pyvips.Image.black(width // 2, height // 2).new_from_image(255).cast("uchar")
    return bytes(mask.insert(box, width // 4, height // 4).write_to_buffer(".png"))


def _harness(
    tool_name: str,
    input_params: dict[str, Any],
    doc: LayerDocument,
    *,
    plan_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Build an in-memory session, revision, run, and database for one job.

    Returns:
        Mutable environment shared by the worker and the assertion helpers.
    """
    run_id, session_id, revision_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="Worker Session",
        current_revision_id=revision_id,
        candidate_asset_ids=[],
    )
    revision = Revision(
        id=revision_id,
        session_id=session_id,
        revision_number=0,
        document=doc.model_dump(mode="json"),
    )
    revisions: dict[uuid.UUID, Revision] = {revision.id: revision}
    assets: dict[uuid.UUID, Asset] = {}
    run = ToolRun(
        id=run_id,
        plan_id=plan_id,
        session_id=session_id,
        tool_name=tool_name,
        input_params=input_params,
        status="queued",
        progress=0,
    )
    added: list[Any] = []

    def record(instance: object) -> None:
        added.append(instance)
        if isinstance(instance, Revision):
            revisions[instance.id] = instance
        elif isinstance(instance, Asset):
            assets[instance.id] = instance

    db = AsyncMock()
    query_result = MagicMock()
    query_result.scalar_one_or_none.return_value = run
    db.execute.return_value = query_result
    db.add = MagicMock(side_effect=record)

    def get(entity_cls: type[object], pk: object, **kwargs: object) -> object | None:
        if entity_cls is EditSession:
            return session
        if entity_cls is Revision:
            return revisions.get(cast("uuid.UUID", pk))
        if entity_cls is Asset:
            return assets.get(cast("uuid.UUID", pk))
        return None

    db.get.side_effect = get
    redis = AsyncMock()
    redis.hgetall.return_value = {}
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = db
    factory.return_value.__aexit__.return_value = None
    return {
        "redis": redis,
        "db": db,
        "session": session,
        "revision_id": revision_id,
        "run": run,
        "factory": factory,
        "assets": assets,
        "revisions": revisions,
        "added": added,
    }


def _patch_storage(
    monkeypatch: pytest.MonkeyPatch,
    files: dict[str, bytes] | None = None,
) -> None:
    """Replace storage reads and writes with an in-memory mapping."""
    available = files or {}

    async def save_file_bytes(*_args: object, **_kwargs: object) -> None:
        await asyncio.sleep(0)

    async def read_file_bytes(_self: object, key: str) -> bytes:
        await asyncio.sleep(0)
        return available[key]

    monkeypatch.setattr(StorageService, "save_file_bytes", save_file_bytes)
    monkeypatch.setattr(StorageService, "read_file_bytes", read_file_bytes)


async def _run_job(env: dict[str, Any], provider: object) -> dict[str, Any]:
    """Execute the harnessed job against a provider.

    Returns:
        Worker completion payload.
    """
    return await execute_tool_job(
        {
            "redis": env["redis"],
            "db_session_factory": env["factory"],
            "vision_provider": provider,
        },
        str(env["session"].id),
        str(env["run"].id),
        env["run"].tool_name,
        env["run"].input_params,
    )


def _current_doc(env: dict[str, Any]) -> LayerDocument:
    """Load the document of the session's current revision.

    Returns:
        Parsed layer document.
    """
    session: EditSession = env["session"]
    revisions: dict[uuid.UUID, Revision] = env["revisions"]
    revision = revisions[cast("uuid.UUID", session.current_revision_id)]
    return LayerDocument.model_validate(revision.document)


def _events(env: dict[str, Any]) -> list[dict[str, Any]]:
    """Decode every published session event.

    Returns:
        Decoded event envelopes in publish order.
    """
    redis: AsyncMock = env["redis"]
    return [json.loads(call.args[1]) for call in redis.publish.call_args_list]


def _assert_monotonic_progress(env: dict[str, Any]) -> None:
    """Assert progress never decreases and finishes at 100."""
    values = [
        int(event["progress"])
        for event in _events(env)
        if "progress" in event
        and event.get("event_type") in {"progress", "step_completed"}
    ]
    assert values == sorted(values)
    assert values[-1] == 100


def _assert_failed(env: dict[str, Any], error_code: ErrorCode) -> None:
    """Assert the run failed with the expected code and emitted an error event."""
    run: ToolRun = env["run"]
    assert run.status == "failed"
    assert run.error_code == error_code
    assert any(event["event_type"] == "error" for event in _events(env))
    assert not any(event["event_type"] == "step_completed" for event in _events(env))


def _rgba_png(width: int, height: int) -> bytes:
    """Build an opaque RGBA image for text-punch assertions.

    Returns:
        Encoded RGBA PNG bytes.
    """
    import pyvips

    image = pyvips.Image.black(width, height).new_from_image([200, 100, 50, 255])
    return bytes(image.cast("uchar").write_to_buffer(".png"))


class _OcrStubProvider:
    """Deterministic provider stub for decomposition text extraction."""

    strict = False
    mode = "hybrid"

    def __init__(
        self,
        subject: bytes,
        background: bytes,
        boxes: list[dict[str, Any]],
        *,
        ocr_source: str = "cloud:test",
        inpaint_result: bytes | None = None,
    ) -> None:
        """Store the canned task outputs.

        Args:
            subject: Subject cutout bytes.
            background: Repaired background bytes.
            boxes: OCR boxes returned by the OCR task.
            ocr_source: Provenance for the OCR result.
            inpaint_result: Optional bytes returned by the inpaint task.
        """
        self.subject = subject
        self.background = background
        self.boxes = boxes
        self.ocr_source = ocr_source
        self.inpaint_result = inpaint_result or background
        self.calls: list[VisionTask] = []

    async def run_task(
        self,
        task: VisionTask,
        **kwargs: Any,  # ruff: ignore[any-type]
    ) -> TaskResult:
        """Dispatch a task to its canned result.

        Args:
            task: Visual task requested by the worker.
            **kwargs: Task-specific arguments.

        Returns:
            Task result with test provenance.

        Raises:
            AssertionError: When the worker requests an unexpected task.
        """
        _ = kwargs
        self.calls.append(task)
        if task is VisionTask.DECOMPOSE_LAYERS:
            return TaskResult(
                output={"subject": self.subject, "background": self.background},
                source="cloud:test",
            )
        if task is VisionTask.OCR:
            return TaskResult(output=self.boxes, source=self.ocr_source)
        if task is VisionTask.INPAINT:
            return TaskResult(output=self.inpaint_result, source="cloud:test")
        raise AssertionError(f"Unexpected task: {task}")


@pytest.mark.asyncio
async def test_decompose_with_text_creates_editable_layers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Text extraction removes original glyphs and inserts editable layers."""
    from app.worker import worker

    source = LayerNode(
        name="Base",
        kind="raster",
        role="base",
        asset_id=uuid.uuid4(),
        z_index=0,
    )
    user_text = LayerNode(
        name="User title",
        kind="text",
        role="text",
        text_content="Mine",
        z_index=1,
    )
    doc = LayerDocument(
        canvas_width=64,
        canvas_height=48,
        active_layer_id=source.id,
        layers=[source, user_text],
    )
    env = _harness("decompose_layers", {"include_text": True}, doc)
    monkeypatch.setattr(
        worker, "_get_base_image_bytes", AsyncMock(return_value=await _png(64, 48))
    )
    _patch_storage(monkeypatch)
    captured: list[bytes] = []
    original_save = worker._save_asset

    async def capture_save(
        ctx: object,
        image_bytes: bytes,
        mime_type: str = "image/png",
    ) -> Asset:
        captured.append(image_bytes)
        return await original_save(cast("Any", ctx), image_bytes, mime_type)

    monkeypatch.setattr(worker, "_save_asset", capture_save)
    provider = _OcrStubProvider(
        _rgba_png(64, 48),
        await _png(64, 48),
        [{"text": "HELLO", "x": 8, "y": 6, "width": 20, "height": 10}],
    )

    result = await _run_job(env, provider)

    assert result["status"] == "succeeded"
    assert provider.calls == [
        VisionTask.DECOMPOSE_LAYERS,
        VisionTask.OCR,
        VisionTask.INPAINT,
    ]
    layers = _current_doc(env).layers or []
    ocr_layers = [
        layer
        for layer in layers
        if layer.kind == "text" and (layer.source_hash or "").startswith("ocr:")
    ]
    assert len(ocr_layers) == 1
    text_layer = ocr_layers[0]
    assert text_layer.text_content == "HELLO"
    assert (text_layer.transform.x, text_layer.transform.y) == (8.0, 6.0)
    assert text_layer.font_size == 10
    assert text_layer.z_index == max(layer.z_index for layer in layers)
    assert user_text.id in {layer.id for layer in layers}
    assert result["data"]["text_count"] == 1
    assert result["data"]["text_layer_ids"] == [text_layer.id]
    assert result["data"]["ocr_source"] == "cloud:test"

    import pyvips

    punched = pyvips.Image.new_from_buffer(captured[1], "")
    alpha = punched.extract_band(3)
    assert alpha.getpoint(10, 10)[0] == 0
    assert alpha.getpoint(30, 30)[0] == 255

    from app.services.plan_svc import apply_sync_tool_to_document

    updated = apply_sync_tool_to_document(
        _current_doc(env),
        "update_text_layer",
        {"layer_id": text_layer.id, "text": "Changed", "font_size": 18},
    )
    edited = next(layer for layer in updated.layers if layer.id == text_layer.id)
    assert edited.text_content == "Changed"
    assert edited.font_size == 18
    _assert_monotonic_progress(env)


@pytest.mark.asyncio
async def test_decompose_text_extraction_is_idempotent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repeated extraction replaces only OCR layers and keeps user text."""
    from app.worker import worker

    source = LayerNode(name="Base", kind="raster", role="base", asset_id=uuid.uuid4())
    user_text = LayerNode(name="User", kind="text", role="text", text_content="Mine")
    old_ocr = LayerNode(
        name="Old OCR",
        kind="text",
        role="text",
        text_content="Old",
        source_hash="ocr:old",
    )
    doc = LayerDocument(
        canvas_width=64,
        canvas_height=48,
        active_layer_id=source.id,
        layers=[source, user_text, old_ocr],
    )
    env = _harness("decompose_layers", {"include_text": True}, doc)
    monkeypatch.setattr(
        worker, "_get_base_image_bytes", AsyncMock(return_value=await _png(64, 48))
    )
    _patch_storage(monkeypatch)
    provider = _OcrStubProvider(
        _rgba_png(64, 48),
        await _png(64, 48),
        [{"text": "New", "x": 4, "y": 4, "width": 20, "height": 10}],
    )

    first = await _run_job(env, provider)
    second = await _run_job(env, provider)

    assert first["status"] == "succeeded"
    assert second["status"] == "succeeded"
    layers = _current_doc(env).layers or []
    ocr_layers = [
        layer
        for layer in layers
        if layer.kind == "text" and (layer.source_hash or "").startswith("ocr:")
    ]
    assert len(ocr_layers) == 1
    assert ocr_layers[0].text_content == "New"
    assert user_text.id in {layer.id for layer in layers}
    assert old_ocr.id not in {layer.id for layer in layers}


@pytest.mark.asyncio
async def test_decompose_text_extraction_fails_on_mock_ocr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mock OCR cannot silently produce a text-free decomposition."""
    from app.worker import worker

    source = LayerNode(name="Base", kind="raster", role="base", asset_id=uuid.uuid4())
    doc = LayerDocument(
        canvas_width=64,
        canvas_height=48,
        active_layer_id=source.id,
        layers=[source],
    )
    env = _harness("decompose_layers", {"include_text": True}, doc)
    monkeypatch.setattr(
        worker, "_get_base_image_bytes", AsyncMock(return_value=await _png(64, 48))
    )
    _patch_storage(monkeypatch)
    provider = _OcrStubProvider(
        _rgba_png(64, 48),
        await _png(64, 48),
        [],
        ocr_source="mock",
    )

    with pytest.raises(OcrProviderUnavailableError):
        await _run_job(env, provider)

    _assert_failed(env, ErrorCode.OCR_PROVIDER_UNAVAILABLE)
    assert provider.calls == [VisionTask.DECOMPOSE_LAYERS, VisionTask.OCR]


@pytest.mark.asyncio
async def test_decompose_without_detected_text_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A real OCR result with no boxes commits subject and background."""
    from app.worker import worker

    source = LayerNode(name="Base", kind="raster", role="base", asset_id=uuid.uuid4())
    doc = LayerDocument(
        canvas_width=64,
        canvas_height=48,
        active_layer_id=source.id,
        layers=[source],
    )
    env = _harness("decompose_layers", {"include_text": True}, doc)
    monkeypatch.setattr(
        worker, "_get_base_image_bytes", AsyncMock(return_value=await _png(64, 48))
    )
    _patch_storage(monkeypatch)
    provider = _OcrStubProvider(_rgba_png(64, 48), await _png(64, 48), [])

    result = await _run_job(env, provider)

    assert result["status"] == "succeeded"
    assert provider.calls == [VisionTask.DECOMPOSE_LAYERS, VisionTask.OCR]
    assert result["data"]["text_count"] == 0
    assert result["data"]["text_layer_ids"] == []
    _assert_monotonic_progress(env)


@pytest.mark.asyncio
async def test_decompose_default_does_not_call_ocr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The default decomposition path keeps OCR disabled."""
    from app.worker import worker

    source = LayerNode(name="Base", kind="raster", role="base", asset_id=uuid.uuid4())
    existing_ocr = LayerNode(
        name="Existing OCR",
        kind="text",
        role="text",
        text_content="Keep",
        source_hash="ocr:existing",
    )
    doc = LayerDocument(
        canvas_width=64,
        canvas_height=48,
        active_layer_id=source.id,
        layers=[source, existing_ocr],
    )
    env = _harness("decompose_layers", {}, doc)
    monkeypatch.setattr(
        worker, "_get_base_image_bytes", AsyncMock(return_value=await _png(64, 48))
    )
    _patch_storage(monkeypatch)
    provider = _OcrStubProvider(_rgba_png(64, 48), await _png(64, 48), [])

    result = await _run_job(env, provider)

    assert result["status"] == "succeeded"
    assert provider.calls == [VisionTask.DECOMPOSE_LAYERS]
    assert result["data"]["text_count"] == 0
    assert existing_ocr.id in {layer.id for layer in _current_doc(env).layers or []}


@pytest.mark.asyncio
async def test_select_region_by_prompt_commits_selection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prompt selection stores a mask asset and commits the active selection."""
    from app.worker import worker

    doc = LayerDocument(canvas_width=64, canvas_height=48)
    env = _harness("select_region_by_prompt", {"prompt": "dog"}, doc)
    monkeypatch.setattr(
        worker, "_get_base_image_bytes", AsyncMock(return_value=await _png(64, 48))
    )
    _patch_storage(monkeypatch)

    result = await _run_job(env, MockVisionProvider(step_delay=0.0))

    assert result["status"] == "succeeded"
    mask_id = result["data"]["mask_asset_id"]
    redis: AsyncMock = env["redis"]
    key = SelectionService.key(env["session"].id, env["revision_id"])
    args, kwargs = redis.hset.await_args
    assert args[0] == key
    assert kwargs["mapping"]["mask_asset_id"] == mask_id
    assert redis.expire.await_args.args[0] == key
    assert kwargs["mapping"]["simulated_history"] == "[true]"
    _assert_monotonic_progress(env)
    assert result["data"]["source"] == "mock"


@pytest.mark.asyncio
async def test_select_region_does_not_create_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prompt selection mutates no document state and creates no revision."""
    from app.worker import worker

    doc = LayerDocument(canvas_width=64, canvas_height=48)
    env = _harness("select_region_by_prompt", {"prompt": "dog"}, doc)
    monkeypatch.setattr(
        worker, "_get_base_image_bytes", AsyncMock(return_value=await _png(64, 48))
    )
    _patch_storage(monkeypatch)

    result = await _run_job(env, MockVisionProvider(step_delay=0.0))

    assert result["status"] == "succeeded"
    assert env["session"].current_revision_id == env["revision_id"]
    assert not any(isinstance(item, Revision) for item in env["added"])
    assert "new_revision_id" not in result["data"]


@pytest.mark.asyncio
async def test_select_region_without_provider_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Segmentation failure surfaces as a failed run with an error event."""
    from app.worker import worker

    env = _harness(
        "select_region_by_prompt",
        {"prompt": "dog"},
        LayerDocument(canvas_width=64, canvas_height=48),
    )
    monkeypatch.setattr(
        worker, "_get_base_image_bytes", AsyncMock(return_value=await _png(64, 48))
    )
    _patch_storage(monkeypatch)
    provider = AsyncMock()
    provider.run_task.side_effect = RuntimeError("segmentation unavailable")

    with pytest.raises(RuntimeError, match="segmentation unavailable"):
        await _run_job(env, provider)

    _assert_failed(env, ErrorCode.TASK_EXECUTION_FAILED)
    assert env["session"].current_revision_id == env["revision_id"]
    assert not any(isinstance(item, Revision) for item in env["added"])


def _extraction_env(
    *,
    role: str = "base",
    kind: str = "raster",
    with_asset: bool = True,
    plan_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Build a one-layer document plus the source and mask assets.

    Returns:
        Harness environment and the assets used by the run.
    """
    source_asset = Asset(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        storage_key="source.png",
        mime_type="image/png",
        width=40,
        height=30,
        file_size=128,
        has_alpha=False,
    )
    mask_asset = Asset(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        storage_key="mask.png",
        mime_type="image/png",
        width=40,
        height=30,
        file_size=64,
        has_alpha=False,
    )
    layer = LayerNode(
        id="layer_source",
        name="Source",
        kind=kind,  # type: ignore[arg-type]
        role=role,  # type: ignore[arg-type]
        asset_id=source_asset.id if with_asset else None,
        transform=Transform2D(x=7, y=11, scale_x=1.5, rotation=12),
        opacity=0.6,
        adjustments=ColorAdjustments(exposure=0.4, contrast=-0.2),
        z_index=0,
    )
    env = _harness(
        "extract_object_to_layer",
        {"layer_id": "layer_source", "mask_asset_id": str(mask_asset.id)},
        LayerDocument(canvas_width=40, canvas_height=30, layers=[layer]),
        plan_id=plan_id,
    )
    env["assets"][source_asset.id] = source_asset
    env["assets"][mask_asset.id] = mask_asset
    source_asset.user_id = env["session"].user_id
    mask_asset.user_id = env["session"].user_id
    env["source_asset_id"] = source_asset.id
    env["mask_asset_id"] = mask_asset.id
    return env


@pytest.mark.asyncio
async def test_extract_object_inherits_appearance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Extraction copies appearance and punches the source layer."""
    env = _extraction_env()
    source_png = await _png(40, 30)
    _patch_storage(
        monkeypatch, {"source.png": source_png, "mask.png": _mask_png(40, 30)}
    )

    result = await _run_job(env, MockVisionProvider(step_delay=0.0))

    assert result["status"] == "succeeded"
    doc = _current_doc(env)
    assert len(doc.layers) == 2
    source, extracted = doc.layers
    assert extracted.role == "object"
    assert extracted.transform.model_dump() == {
        "x": 7.0,
        "y": 11.0,
        "scale_x": 1.5,
        "scale_y": 1.0,
        "rotation": 12.0,
        "flip_x": False,
        "flip_y": False,
        "crop": None,
    }
    assert extracted.opacity == pytest.approx(0.6)
    assert extracted.adjustments.exposure == pytest.approx(0.4)
    assert extracted.adjustments.contrast == pytest.approx(-0.2)
    expected_hash = hashlib.sha256(
        f"layer_source:{env['mask_asset_id']}".encode()
    ).hexdigest()[:16]
    assert extracted.source_hash == expected_hash
    assert source.asset_id != env["source_asset_id"]
    assert source.asset_id != extracted.asset_id
    assert doc.active_layer_id == extracted.id
    _assert_monotonic_progress(env)


@pytest.mark.asyncio
async def test_extract_object_is_idempotent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A repeated extraction returns the existing layer and adds none."""
    env = _extraction_env()
    _patch_storage(
        monkeypatch, {"source.png": await _png(40, 30), "mask.png": _mask_png(40, 30)}
    )
    provider = MockVisionProvider(step_delay=0.0)

    first = await _run_job(env, provider)

    assert first["status"] == "succeeded"
    revision_after_first = env["session"].current_revision_id
    first_doc = _current_doc(env)
    assert len(first_doc.layers) == 2
    extracted = next(layer for layer in first_doc.layers if layer.role == "object")

    env["run"].status = "queued"
    env["run"].progress = 0
    second = await _run_job(env, provider)

    assert second["status"] == "succeeded"
    assert second["data"]["reused"] is True
    assert second["data"]["new_layer_id"] == extracted.id
    assert env["session"].current_revision_id == revision_after_first
    assert len(_current_doc(env).layers) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "with_asset", "role"),
    [
        ("text", True, "text"),
        ("raster", False, "base"),
        ("raster", True, "object"),
    ],
)
async def test_extract_object_rejects_non_raster_source(
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    with_asset: bool,
    role: str,
) -> None:
    """Text, asset-less, and already-extracted layers are rejected."""
    env = _extraction_env(kind=kind, with_asset=with_asset, role=role)
    _patch_storage(monkeypatch)

    with pytest.raises(ValueError):
        await _run_job(env, MockVisionProvider(step_delay=0.0))

    _assert_failed(env, ErrorCode.TASK_EXECUTION_FAILED)
    assert env["session"].current_revision_id == env["revision_id"]
    assert not any(isinstance(item, Revision) for item in env["added"])


@pytest.mark.asyncio
async def test_replace_background_composes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Background replacement inserts a generated layer beneath the cutout."""
    from app.worker import worker

    source_asset = Asset(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        storage_key="source.png",
        mime_type="image/png",
        width=120,
        height=90,
        file_size=128,
        has_alpha=False,
    )
    layer = LayerNode(
        id="layer_fg", name="Foreground", asset_id=source_asset.id, z_index=0
    )
    plan_id = uuid.uuid4()
    env = _harness(
        "replace_background",
        {"layer_id": "layer_fg", "prompt": "beach"},
        LayerDocument(canvas_width=120, canvas_height=90, layers=[layer]),
        plan_id=plan_id,
    )
    env["assets"][source_asset.id] = source_asset
    monkeypatch.setattr(
        worker, "_get_base_image_bytes", AsyncMock(return_value=await _png(120, 90))
    )
    _patch_storage(monkeypatch)
    advance = AsyncMock()
    monkeypatch.setattr(
        "app.services.plan_svc.PlanService.advance_after_tool_run", advance
    )

    result = await _run_job(env, MockVisionProvider(step_delay=0.0))

    assert result["status"] == "succeeded"
    doc = _current_doc(env)
    assert len(doc.layers) == 2
    background = next(node for node in doc.layers if node.role == "background")
    foreground = next(node for node in doc.layers if node.id == "layer_fg")
    assert background.z_index == 0
    assert foreground.z_index == 1
    assert foreground.role == "subject"
    assert str(foreground.asset_id) == result["data"]["foreground_asset_id"]
    assert str(background.asset_id) == result["data"]["background_asset_id"]
    assert result["data"]["source"] == "mock,mock"
    assert result["data"]["new_revision_id"] == str(env["session"].current_revision_id)
    advance.assert_awaited_once()
    _assert_monotonic_progress(env)


@pytest.mark.asyncio
async def test_outpaint_and_upscale_target_dimensions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Outpainting extends to the target and upscales by the requested factor."""
    from app.worker import worker

    flattened = await _png(100, 80)
    monkeypatch.setattr(worker, "render_document", lambda *_args, **_kwargs: flattened)
    env = _harness(
        "outpaint_and_upscale",
        {"target_width": 150, "target_height": 120, "scale": 2.0},
        LayerDocument(canvas_width=100, canvas_height=80),
    )
    _patch_storage(monkeypatch)

    result = await _run_job(env, MockVisionProvider(step_delay=0.0))

    assert result["status"] == "succeeded"
    doc = _current_doc(env)
    assert (doc.canvas_width, doc.canvas_height) == (300, 240)
    assert len(doc.layers) == 1
    assert doc.layers[0].role == "base"
    assert result["data"]["source"] == "mock,mock"
    _assert_monotonic_progress(env)


@pytest.mark.asyncio
async def test_inpaint_creates_feathered_patch_layer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inpainting preserves the source layer and appends a masked patch layer."""
    from app.worker import worker

    source_bytes = _rgba_png(24, 24)
    mask_id = uuid.uuid4()
    source_layer = LayerNode(
        id="layer_src",
        name="Source",
        role="base",
        asset_id=uuid.uuid4(),
        z_index=0,
        transform=Transform2D(x=5, y=6),
    )
    env = _harness(
        "replace_selection",
        {
            "layer_id": "layer_src",
            "prompt": "flowers",
            "mask_asset_id": str(mask_id),
        },
        LayerDocument(canvas_width=24, canvas_height=24, layers=[source_layer]),
    )
    env["assets"][mask_id] = Asset(
        id=mask_id,
        user_id=env["session"].user_id,
        storage_key="mask.png",
        mime_type="image/png",
        width=24,
        height=24,
        file_size=10,
        has_alpha=False,
    )
    monkeypatch.setattr(
        worker, "_get_base_image_bytes", AsyncMock(return_value=source_bytes)
    )
    _patch_storage(monkeypatch, {"mask.png": _mask_png(24, 24)})

    result = await _run_job(env, MockVisionProvider(step_delay=0.0))

    assert result["status"] == "succeeded"
    doc = _current_doc(env)
    assert len(doc.layers) == 2
    preserved = next(layer for layer in doc.layers if layer.id == "layer_src")
    patch = next(layer for layer in doc.layers if layer.id != "layer_src")
    assert preserved.asset_id == source_layer.asset_id
    assert patch.role == "object"
    assert patch.mask_asset_id is not None
    assert patch.transform.x == 5
    assert patch.transform.y == 6
    assert patch.z_index == 1
    assert doc.active_layer_id == patch.id
    for value in (
        patch.adjustments.exposure,
        patch.adjustments.contrast,
        patch.adjustments.temperature,
    ):
        assert -0.35 <= value <= 0.35
    assert result["data"]["new_layer_id"] == patch.id
    assert str(patch.mask_asset_id) == result["data"]["mask_asset_id"]
    _assert_monotonic_progress(env)


@pytest.mark.asyncio
async def test_outpaint_preserves_foreground_and_text_layers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Outpainting shifts and scales preserved layers instead of flattening them."""
    from app.worker import worker

    flattened = await _png(100, 80)
    monkeypatch.setattr(worker, "render_document", lambda *_args, **_kwargs: flattened)
    env = _harness(
        "outpaint_and_upscale",
        {"target_width": 150, "target_height": 120, "scale": 2.0},
        LayerDocument(
            canvas_width=100,
            canvas_height=80,
            layers=[
                LayerNode(
                    id="layer_bg",
                    name="Base",
                    role="base",
                    asset_id=uuid.uuid4(),
                    z_index=0,
                ),
                LayerNode(
                    id="layer_subject",
                    name="Subject",
                    role="subject",
                    asset_id=uuid.uuid4(),
                    z_index=1,
                    transform=Transform2D(x=10, y=20),
                ),
                LayerNode(
                    id="layer_text",
                    name="Title",
                    kind="text",
                    role="text",
                    text_content="Hi",
                    z_index=2,
                    transform=Transform2D(x=30, y=40),
                ),
            ],
        ),
    )
    _patch_storage(monkeypatch)

    result = await _run_job(env, MockVisionProvider(step_delay=0.0))

    assert result["status"] == "succeeded"
    doc = _current_doc(env)
    assert (doc.canvas_width, doc.canvas_height) == (300, 240)
    assert doc.layers[0].role == "base"
    preserved = {layer.id: layer for layer in doc.layers[1:]}
    assert set(preserved) == {"layer_subject", "layer_text"}
    subject = preserved["layer_subject"]
    assert (subject.transform.x, subject.transform.y) == (70.0, 80.0)
    assert (subject.transform.scale_x, subject.transform.scale_y) == (2.0, 2.0)
    text_layer = preserved["layer_text"]
    assert text_layer.kind == "text"
    assert text_layer.text_content == "Hi"
    assert (text_layer.transform.x, text_layer.transform.y) == (110.0, 120.0)
    assert text_layer.z_index == 2
    assert subject.z_index == 1
    assert result["data"]["preserved_layer_ids"] == [
        "layer_subject",
        "layer_text",
    ]
    _assert_monotonic_progress(env)


def test_every_async_tool_has_handler() -> None:
    """Every registered asynchronous tool resolves to a worker handler."""
    from app.tools.defs import register_all_tools
    from app.tools.registry import tool_registry
    from app.worker.worker import ASYNC_TOOL_HANDLERS

    register_all_tools()
    registered = {spec.name for spec in tool_registry.list_by_mode("ASYNC_WORKER")}
    assert registered <= set(ASYNC_TOOL_HANDLERS)


@pytest.mark.asyncio
async def test_unhandled_async_tool_fails() -> None:
    """A tool without a handler fails instead of reporting success."""
    env = _harness("mystery_tool", {}, LayerDocument())

    with pytest.raises(ValueError, match="Unhandled asynchronous tool"):
        await _run_job(env, MockVisionProvider(step_delay=0.0))

    _assert_failed(env, ErrorCode.TASK_EXECUTION_FAILED)


@pytest.mark.asyncio
async def test_replace_background_generation_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty background generation fails the run without a revision."""
    from app.providers.tasks import VisionTask
    from app.worker import worker

    source_asset = Asset(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        storage_key="source.png",
        mime_type="image/png",
        width=24,
        height=24,
        file_size=64,
        has_alpha=False,
    )
    env = _harness(
        "replace_background",
        {"layer_id": "layer_fg", "prompt": "beach"},
        LayerDocument(
            canvas_width=24,
            canvas_height=24,
            layers=[LayerNode(id="layer_fg", name="F", asset_id=source_asset.id)],
        ),
    )
    env["assets"][source_asset.id] = source_asset
    cutout = await _png(24, 24)
    monkeypatch.setattr(worker, "_get_base_image_bytes", AsyncMock(return_value=cutout))
    _patch_storage(monkeypatch)
    provider = AsyncMock()

    async def run_task(task: VisionTask, **_kwargs: object) -> TaskResult:
        await asyncio.sleep(0)
        if task is VisionTask.GENERATE:
            return TaskResult(output=[], source="cloud:gen/model")
        return TaskResult(output=cutout, source="mock")

    provider.run_task.side_effect = run_task

    with pytest.raises(ValueError, match="returned no images"):
        await _run_job(env, provider)

    _assert_failed(env, ErrorCode.TASK_EXECUTION_FAILED)
    assert env["session"].current_revision_id == env["revision_id"]
    assert not any(isinstance(item, Revision) for item in env["added"])


@pytest.mark.asyncio
async def test_inpaint_failure_marks_run_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A provider failure during inpainting fails the run with an error event."""
    from app.worker import worker

    env = _harness(
        "inpaint",
        {"prompt": "fix", "mask_asset_id": str(uuid.uuid4())},
        LayerDocument(canvas_width=24, canvas_height=24),
    )
    src = await _png(24, 24)
    monkeypatch.setattr(worker, "_get_base_image_bytes", AsyncMock(return_value=src))
    _patch_storage(monkeypatch, {"mask.png": _mask_png(24, 24)})
    mask_asset = Asset(
        id=uuid.uuid4(),
        user_id=env["session"].user_id,
        storage_key="mask.png",
        mime_type="image/png",
        width=24,
        height=24,
        file_size=64,
        has_alpha=False,
    )
    env["assets"][mask_asset.id] = mask_asset
    env["run"].input_params["mask_asset_id"] = str(mask_asset.id)
    provider = AsyncMock()
    provider.run_task.side_effect = RuntimeError("inpaint exploded")

    with pytest.raises(RuntimeError, match="inpaint exploded"):
        await _run_job(env, provider)

    _assert_failed(env, ErrorCode.TASK_EXECUTION_FAILED)
    assert not any(isinstance(item, Revision) for item in env["added"])


@pytest.mark.asyncio
async def test_extract_object_with_missing_revision_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A dangling current revision cannot resolve the source layer."""
    env = _extraction_env()
    env["revisions"].clear()
    _patch_storage(monkeypatch)

    with pytest.raises(ValueError, match="not found"):
        await _run_job(env, MockVisionProvider(step_delay=0.0))

    _assert_failed(env, ErrorCode.TASK_EXECUTION_FAILED)


def test_replace_decomposed_layers_preserves_unrelated_layers() -> None:
    """Decomposition replaces only the source layer and keeps text/object layers."""
    source = LayerNode(
        name="Base",
        kind="raster",
        role="base",
        asset_id=uuid.uuid4(),
        z_index=0,
    )
    text = LayerNode(
        name="Title",
        kind="text",
        role="text",
        text_content="Hello",
        z_index=1,
    )
    extracted = LayerNode(
        name="Object",
        kind="raster",
        role="subject",
        asset_id=uuid.uuid4(),
        z_index=2,
    )
    doc = LayerDocument(
        canvas_width=100,
        canvas_height=100,
        active_layer_id=text.id,
        layers=[source, text, extracted],
    )
    background = LayerNode(
        name="Background",
        kind="raster",
        role="background",
        asset_id=uuid.uuid4(),
    )
    subject = LayerNode(
        name="Subject",
        kind="raster",
        role="subject",
        asset_id=uuid.uuid4(),
    )

    resolved = _resolve_document_layer(doc, {})
    assert resolved is not None
    assert resolved.id == source.id

    _replace_decomposed_layers(doc, resolved, background, subject)

    ids = [layer.id for layer in doc.layers or []]
    assert text.id in ids
    assert extracted.id in ids
    assert source.id not in ids
    assert ids.index(background.id) == 0
    assert ids.index(subject.id) == 1
    assert [layer.z_index for layer in doc.layers or []] == [0, 1, 2, 3]
    assert doc.active_layer_id == subject.id


@pytest.mark.asyncio
async def test_decompose_preserves_layers_and_marks_mock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Decomposition keeps text layers and marks mock-produced layers."""
    from app.worker import worker

    source = LayerNode(
        name="Base",
        kind="raster",
        role="base",
        asset_id=uuid.uuid4(),
        z_index=0,
    )
    text = LayerNode(
        name="Title",
        kind="text",
        role="text",
        text_content="Hello",
        z_index=1,
    )
    doc = LayerDocument(
        canvas_width=64,
        canvas_height=48,
        active_layer_id=source.id,
        layers=[source, text],
    )
    env = _harness("decompose_layers", {}, doc)
    monkeypatch.setattr(
        worker, "_get_base_image_bytes", AsyncMock(return_value=await _png(64, 48))
    )
    _patch_storage(monkeypatch)

    result = await _run_job(env, MockVisionProvider(step_delay=0.0))

    assert result["status"] == "succeeded"
    layers = _current_doc(env).layers or []
    names = [layer.name for layer in layers]
    assert "Title" in names
    assert "Background" in names
    assert "Subject" in names
    assert all(
        layer.simulated for layer in layers if layer.role in {"background", "subject"}
    )
    assert all(not layer.simulated for layer in layers if layer.name == "Title")


def test_reject_mock_in_strict_provider() -> None:
    """Strict routing refuses mock output before it can be committed."""
    provider = cast("Any", type("Provider", (), {"strict": True, "mode": "hybrid"})())
    result = TaskResult(
        output=b"",
        source="mock",
        fallback_reason="mock mode",
        cost=0.0,
    )
    with pytest.raises(ValueError, match="strict"):
        _reject_mock_in_strict(provider, result)


def test_trace_payload_bounds_attempts_and_sums_cost() -> None:
    """The trace keeps a bounded attempt list and the accumulated cost."""
    from datetime import UTC, datetime, timedelta

    from app.providers.base import ProviderAttempt
    from app.worker.worker import MAX_TRACE_ATTEMPTS, _WorkerContext

    started = datetime.now(UTC)
    attempts = [
        ProviderAttempt(
            task="remove_background",
            provider="fal",
            model="birefnet",
            ordinal=index + 1,
            outcome="failed",
            duration_ms=10,
        )
        for index in range(MAX_TRACE_ATTEMPTS + 2)
    ]
    ctx = _WorkerContext(
        db=cast("AsyncSession", None),
        storage=cast("StorageService", None),
        redis=cast("Any", None),
        provider=cast("Any", None),
        session=cast("EditSession", None),
        doc=LayerDocument(canvas_width=32, canvas_height=32),
        current_rev=None,
        run_uuid=uuid.uuid4(),
        session_id="session",
        tool_run_id="run",
        tool_name="remove_background",
        input_params={},
        tool_run=cast("ToolRun", None),
        started_at=started,
        provider_attempts=attempts,
        provider_cost=0.3,
        provider_sources=["cloud:fal/birefnet", "mock"],
        fallback_reasons=["timeout"],
    )

    payload = ctx.trace_payload(started + timedelta(seconds=2))

    assert len(payload["attempts"]) == MAX_TRACE_ATTEMPTS
    assert payload["attempts_truncated"] is True
    assert payload["cost"] == pytest.approx(0.3)
    assert payload["duration_ms"] == 2000
    assert payload["source"] == "mock"
    assert payload["sources"] == ["cloud:fal/birefnet", "mock"]
    assert payload["fallback_reason"] == "timeout"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool_name", "input_params", "has_revision"),
    [
        ("erase_selection", {"layer_id": "l1"}, True),
        ("erase_selection", {"layer_id": "l1", "mask_asset_id": None}, True),
        ("replace_selection", {"layer_id": "l1", "prompt": "flowers"}, True),
        (
            "replace_selection",
            {"layer_id": "l1", "mask_asset_id": None, "prompt": "flowers"},
            False,
        ),
    ],
)
async def test_execute_tool_selection_required_rejects_missing_selection(
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    input_params: dict[str, Any],
    has_revision: bool,
) -> None:
    """execute_tool returns 422 selection.required when no mask or selection exists."""
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    test_user = User(id=user_id, email="selreq@example.com", password_hash="hash")
    mock_session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Session",
        current_revision_id=uuid.uuid4() if has_revision else None,
    )
    mock_db = AsyncMock()
    mock_db.get.return_value = mock_session
    mock_redis = AsyncMock()
    mock_redis.hgetall.return_value = {}
    enqueue = AsyncMock()

    monkeypatch.setattr("app.api.sessions.get_redis_client", lambda: mock_redis)
    monkeypatch.setattr("app.services.queue_svc.QueueService.enqueue_tool_job", enqueue)
    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session_id}/execute-tool",
                json={"tool_name": tool_name, "input_params": input_params},
            )
            assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
            assert resp.json()["error_code"] == ErrorCode.SELECTION_REQUIRED

        mock_db.add.assert_not_called()
        mock_db.scalar.assert_not_awaited()
        enqueue.assert_not_awaited()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool_name", "input_params", "has_active_selection"),
    [
        ("erase_selection", {"layer_id": "l1"}, True),
        ("replace_selection", {"layer_id": "l1", "prompt": "flowers"}, True),
        (
            "erase_selection",
            {"layer_id": "l1", "mask_asset_id": str(uuid.uuid4())},
            False,
        ),
        (
            "replace_selection",
            {
                "layer_id": "l1",
                "mask_asset_id": str(uuid.uuid4()),
                "prompt": "flowers",
            },
            False,
        ),
    ],
)
async def test_execute_tool_selection_required_allows_active_or_explicit_mask(
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    input_params: dict[str, Any],
    has_active_selection: bool,
) -> None:
    """execute_tool enqueues selection edits when active selection or mask exists."""
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    active_mask_id = uuid.uuid4()
    test_user = User(id=user_id, email="selok@example.com", password_hash="hash")
    mock_session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Session",
        current_revision_id=uuid.uuid4(),
    )
    mock_db = AsyncMock()
    mock_db.get.return_value = mock_session
    mock_db.scalar.return_value = 0
    mock_redis = AsyncMock()
    mock_redis.hgetall.return_value = (
        {
            "mask_asset_id": str(active_mask_id),
            "history": json.dumps([str(active_mask_id)]),
            "simulated_history": "[false]",
            "index": "0",
        }
        if has_active_selection
        else {}
    )
    enqueue = AsyncMock(return_value="job_sel_123")

    monkeypatch.setattr("app.api.sessions.get_redis_client", lambda: mock_redis)
    monkeypatch.setattr("app.services.queue_svc.QueueService.enqueue_tool_job", enqueue)
    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session_id}/execute-tool",
                json={"tool_name": tool_name, "input_params": input_params},
            )
            assert resp.status_code == status.HTTP_202_ACCEPTED
            assert resp.json()["job_id"] == "job_sel_123"
            assert resp.json()["status"] == "queued"

        mock_db.add.assert_called_once()
        created_run = mock_db.add.call_args[0][0]
        assert isinstance(created_run, ToolRun)
        if has_active_selection:
            assert created_run.input_params["mask_asset_id"] == str(active_mask_id)
        enqueue.assert_awaited_once()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name", ["erase_selection", "replace_selection"])
async def test_selection_inpaint_fails_closed_when_mask_missing(
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
) -> None:
    """erase_selection and replace_selection fail instead of using a blank mask."""
    from app.worker import worker

    env = _harness(
        tool_name,
        {"layer_id": "l1", "prompt": "flowers"},
        LayerDocument(canvas_width=24, canvas_height=24),
    )
    src = await _png(24, 24)
    monkeypatch.setattr(worker, "_get_base_image_bytes", AsyncMock(return_value=src))
    monkeypatch.setattr(worker, "resolve_mask_asset_id", AsyncMock(return_value=None))
    provider = AsyncMock()

    with pytest.raises(ValueError, match="requires a valid selection mask"):
        await _run_job(env, provider)

    provider.run_task.assert_not_awaited()
    _assert_failed(env, ErrorCode.TASK_EXECUTION_FAILED)


@pytest.mark.asyncio
async def test_verify_job_registered_and_executes_verification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """verify_plan_job is registered in WorkerSettings and runs verification."""
    from app.services import verify_svc
    from app.worker.worker import WorkerSettings, verify_plan_job

    registered = {fn.coroutine: fn for fn in WorkerSettings.functions}
    assert verify_plan_job in registered
    assert registered[verify_plan_job].timeout_s == settings.worker_job_timeout_seconds

    session_id = uuid.uuid4()
    plan_id = uuid.uuid4()
    mock_redis = AsyncMock()
    mock_factory = MagicMock()
    run_verify = AsyncMock(
        return_value={"status": "passed", "verify_round": 1, "revision_updated": False}
    )
    monkeypatch.setattr(verify_svc, "run_plan_verification", run_verify)

    result = await verify_plan_job(
        {"redis": mock_redis, "db_session_factory": mock_factory},
        str(session_id),
        str(plan_id),
    )

    assert result["status"] == "passed"
    run_verify.assert_awaited_once_with(
        mock_factory,
        mock_redis,
        session_id=session_id,
        plan_id=plan_id,
    )


def test_upscale_helper_rewrites_two_layer_document_in_place() -> None:
    """Upscale helper replaces target asset and scales geometry across layers."""
    from app.worker.worker import (
        _apply_upscale_to_document,
        _resolve_upscale_target_layer,
    )

    base_asset = uuid.uuid4()
    overlay_asset = uuid.uuid4()
    new_asset = uuid.uuid4()
    base = LayerNode(
        id="base",
        name="Base",
        kind="raster",
        role="base",
        asset_id=base_asset,
        z_index=0,
        opacity=0.85,
        transform=Transform2D(
            x=10.0,
            y=20.0,
            crop=CropBox(x=4.0, y=6.0, width=40.0, height=30.0),
        ),
        adjustments=ColorAdjustments(exposure=0.25, temperature=0.15),
    )
    overlay = LayerNode(
        id="overlay",
        name="Sticker",
        kind="raster",
        role="object",
        asset_id=overlay_asset,
        z_index=1,
        opacity=0.7,
        transform=Transform2D(x=15.0, y=25.0, scale_x=1.2, scale_y=0.8),
        adjustments=ColorAdjustments(contrast=0.1),
    )
    doc = LayerDocument(
        canvas_width=200,
        canvas_height=100,
        active_layer_id="base",
        layers=[base, overlay],
    )

    target = _resolve_upscale_target_layer(doc, {})
    assert target.id == "base"
    _apply_upscale_to_document(
        doc, target, new_asset_id=new_asset, scale=2.0, simulated=True
    )

    assert (doc.canvas_width, doc.canvas_height) == (400, 200)
    assert len(doc.layers) == 2
    assert base.asset_id == new_asset
    assert base.simulated is True
    assert (base.transform.x, base.transform.y) == (20.0, 40.0)
    assert (base.transform.scale_x, base.transform.scale_y) == (1.0, 1.0)
    assert base.transform.crop is not None
    assert (
        base.transform.crop.x,
        base.transform.crop.y,
        base.transform.crop.width,
        base.transform.crop.height,
    ) == (8.0, 12.0, 80.0, 60.0)
    assert base.opacity == pytest.approx(0.85)
    assert base.adjustments.exposure == pytest.approx(0.25)
    assert base.adjustments.temperature == pytest.approx(0.15)

    assert overlay.asset_id == overlay_asset
    assert (overlay.transform.x, overlay.transform.y) == (30.0, 50.0)
    assert overlay.transform.scale_x == pytest.approx(2.4)
    assert overlay.transform.scale_y == pytest.approx(1.6)
    assert overlay.z_index == 1
    assert overlay.opacity == pytest.approx(0.7)
    assert overlay.adjustments.contrast == pytest.approx(0.1)


@pytest.mark.asyncio
async def test_upscale_single_adjusted_layer_preserves_tone_and_provenance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Single adjusted layer doubles canvas, keeps tone/opacity, and logs mock."""
    import pyvips

    from app.services.render_svc import render_document

    src_asset_id = uuid.uuid4()
    src_img = pyvips.Image.black(32, 24).new_from_image([100, 100, 100])
    src_bytes = bytes(src_img.copy(interpretation="srgb").write_to_buffer(".png"))

    base = LayerNode(
        id="base",
        name="Base Image",
        kind="raster",
        role="base",
        asset_id=src_asset_id,
        z_index=0,
        opacity=0.8,
        transform=Transform2D(x=4.0, y=6.0, scale_x=1.1, scale_y=1.1),
        adjustments=ColorAdjustments(exposure=0.3, temperature=0.2),
    )
    doc = LayerDocument(
        canvas_width=64,
        canvas_height=48,
        active_layer_id="base",
        layers=[base],
    )
    env = _harness("upscale", {"scale": 2.0}, doc)
    env["assets"][src_asset_id] = Asset(
        id=src_asset_id,
        user_id=env["session"].user_id,
        storage_key="sessions/s/assets/src.png",
        mime_type="image/png",
        width=32,
        height=24,
        file_size=len(src_bytes),
        has_alpha=False,
    )
    saved_files: dict[str, bytes] = {"sessions/s/assets/src.png": src_bytes}

    async def save_file_bytes(_self: object, key: str, data: bytes, _ct: str) -> None:
        await asyncio.sleep(0)
        saved_files[key] = data

    async def read_file_bytes(_self: object, key: str) -> bytes:
        await asyncio.sleep(0)
        return saved_files[key]

    monkeypatch.setattr(StorageService, "save_file_bytes", save_file_bytes)
    monkeypatch.setattr(StorageService, "read_file_bytes", read_file_bytes)

    before_render = pyvips.Image.new_from_buffer(
        render_document(doc, {src_asset_id: src_bytes}), ""
    )
    result = await _run_job(env, MockVisionProvider(step_delay=0.0))

    assert result["status"] == "succeeded"
    assert result["data"]["source"] == "mock"
    assert "fallback_reason" in result["data"]
    assert result["data"]["cost"] == pytest.approx(0.0)
    assert "new_asset_id" in result["data"]
    assert "new_revision_id" in result["data"]

    updated = _current_doc(env)
    assert (updated.canvas_width, updated.canvas_height) == (128, 96)
    assert len(updated.layers) == 1
    layer = updated.layers[0]
    assert layer.id == "base"
    assert layer.name == "Base Image"
    assert layer.asset_id != src_asset_id
    assert layer.simulated is True
    assert layer.opacity == pytest.approx(0.8)
    assert layer.adjustments.exposure == pytest.approx(0.3)
    assert layer.adjustments.temperature == pytest.approx(0.2)
    assert (layer.transform.x, layer.transform.y) == (8.0, 12.0)
    assert (layer.transform.scale_x, layer.transform.scale_y) == (1.1, 1.1)

    new_asset_id = uuid.UUID(result["data"]["new_asset_id"])
    new_asset = env["assets"][new_asset_id]
    after_render = pyvips.Image.new_from_buffer(
        render_document(updated, {new_asset_id: saved_files[new_asset.storage_key]}),
        "",
    )
    assert (after_render.width, after_render.height) == (128, 96)
    before_px = before_render.getpoint(16, 16)
    after_px = after_render.getpoint(32, 32)
    for b_ch, a_ch in zip(before_px, after_px, strict=True):
        assert abs(b_ch - a_ch) <= 2


@pytest.mark.asyncio
async def test_upscale_multilayer_scales_overlay_and_text_preserving_z_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Multi-layer upscale scales overlay transforms and text font size cleanly."""
    base_asset_id = uuid.uuid4()
    overlay_asset_id = uuid.uuid4()
    base_bytes = await _png(40, 30)
    overlay_bytes = await _png(10, 10)

    base = LayerNode(
        id="base",
        name="Base",
        kind="raster",
        role="base",
        asset_id=base_asset_id,
        z_index=0,
    )
    overlay = LayerNode(
        id="overlay",
        name="Badge",
        kind="raster",
        role="object",
        asset_id=overlay_asset_id,
        z_index=1,
        transform=Transform2D(x=10.0, y=5.0, scale_x=1.5, scale_y=1.5),
    )
    title = LayerNode(
        id="title",
        name="Headline",
        kind="text",
        role="text",
        text_content="Sale",
        font_size=24,
        z_index=2,
        transform=Transform2D(x=12.0, y=18.0, scale_x=1.0, scale_y=1.0),
    )
    doc = LayerDocument(
        canvas_width=80,
        canvas_height=60,
        active_layer_id="base",
        layers=[base, overlay, title],
    )
    env = _harness("upscale", {"scale": 2.0}, doc)
    env["assets"][base_asset_id] = Asset(
        id=base_asset_id,
        user_id=env["session"].user_id,
        storage_key="base.png",
        mime_type="image/png",
        width=40,
        height=30,
        file_size=len(base_bytes),
        has_alpha=False,
    )
    env["assets"][overlay_asset_id] = Asset(
        id=overlay_asset_id,
        user_id=env["session"].user_id,
        storage_key="overlay.png",
        mime_type="image/png",
        width=10,
        height=10,
        file_size=len(overlay_bytes),
        has_alpha=False,
    )
    _patch_storage(monkeypatch, {"base.png": base_bytes, "overlay.png": overlay_bytes})

    result = await _run_job(env, MockVisionProvider(step_delay=0.0))

    assert result["status"] == "succeeded"
    updated = _current_doc(env)
    assert (updated.canvas_width, updated.canvas_height) == (160, 120)
    assert [layer.id for layer in updated.layers] == ["base", "overlay", "title"]
    assert [layer.z_index for layer in updated.layers] == [0, 1, 2]

    up_base, up_overlay, up_title = updated.layers
    assert up_base.asset_id != base_asset_id
    assert up_overlay.asset_id == overlay_asset_id
    assert (up_overlay.transform.x, up_overlay.transform.y) == (20.0, 10.0)
    assert (up_overlay.transform.scale_x, up_overlay.transform.scale_y) == (3.0, 3.0)
    assert (up_title.transform.x, up_title.transform.y) == (24.0, 36.0)
    assert up_title.font_size == 48
    assert (up_title.transform.scale_x, up_title.transform.scale_y) == (1.0, 1.0)


@pytest.mark.asyncio
async def test_upscale_explicit_non_active_layer_and_crop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Explicit non-active layer_id replaces only that asset and scales its crop."""
    bg_asset_id = uuid.uuid4()
    fg_asset_id = uuid.uuid4()
    bg_bytes = await _png(40, 40)
    fg_bytes = await _png(20, 20)

    bg = LayerNode(
        id="bg",
        name="Background",
        kind="raster",
        role="background",
        asset_id=bg_asset_id,
        z_index=0,
        transform=Transform2D(
            x=2.0,
            y=4.0,
            crop=CropBox(x=5.0, y=5.0, width=20.0, height=20.0),
        ),
    )
    fg = LayerNode(
        id="fg",
        name="Subject",
        kind="raster",
        role="subject",
        asset_id=fg_asset_id,
        z_index=1,
        transform=Transform2D(x=10.0, y=10.0, scale_x=1.0, scale_y=1.0),
    )
    doc = LayerDocument(
        canvas_width=40,
        canvas_height=40,
        active_layer_id="fg",
        layers=[bg, fg],
    )
    env = _harness("upscale", {"layer_id": "bg", "scale": 2.0}, doc)
    env["assets"][bg_asset_id] = Asset(
        id=bg_asset_id,
        user_id=env["session"].user_id,
        storage_key="bg.png",
        mime_type="image/png",
        width=40,
        height=40,
        file_size=len(bg_bytes),
        has_alpha=False,
    )
    env["assets"][fg_asset_id] = Asset(
        id=fg_asset_id,
        user_id=env["session"].user_id,
        storage_key="fg.png",
        mime_type="image/png",
        width=20,
        height=20,
        file_size=len(fg_bytes),
        has_alpha=False,
    )
    _patch_storage(monkeypatch, {"bg.png": bg_bytes, "fg.png": fg_bytes})

    result = await _run_job(env, MockVisionProvider(step_delay=0.0))

    assert result["status"] == "succeeded"
    assert result["data"]["layer_id"] == "bg"
    updated = _current_doc(env)
    up_bg, up_fg = updated.layers
    assert up_bg.asset_id != bg_asset_id
    assert up_bg.transform.crop is not None
    assert (
        up_bg.transform.crop.x,
        up_bg.transform.crop.y,
        up_bg.transform.crop.width,
        up_bg.transform.crop.height,
    ) == (10.0, 10.0, 40.0, 40.0)
    assert up_fg.asset_id == fg_asset_id
    assert (up_fg.transform.scale_x, up_fg.transform.scale_y) == (2.0, 2.0)


@pytest.mark.asyncio
async def test_upscale_missing_raster_source_fails_without_generation_or_revision() -> (
    None
):
    """Text-only or asset-less documents fail cleanly before calling provider."""
    text_only = LayerNode(
        id="title",
        name="Title",
        kind="text",
        role="text",
        text_content="Only text",
        z_index=0,
    )
    doc = LayerDocument(
        canvas_width=100,
        canvas_height=100,
        active_layer_id="title",
        layers=[text_only],
    )
    env = _harness("upscale", {"scale": 2.0}, doc)
    initial_rev_id = env["session"].current_revision_id
    provider = AsyncMock()

    with pytest.raises(ValueError, match="Upscale requires a raster layer"):
        await _run_job(env, provider)

    provider.run_task.assert_not_awaited()
    _assert_failed(env, ErrorCode.TASK_EXECUTION_FAILED)
    assert env["session"].current_revision_id == initial_rev_id
    assert len(env["revisions"]) == 1


@pytest.mark.asyncio
async def test_remove_background_hides_the_source_base(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A successful cutout hides the source base without deleting it."""
    from app.worker import worker

    source = LayerNode(
        id="base",
        name="Base",
        kind="raster",
        role="base",
        asset_id=uuid.uuid4(),
        z_index=0,
    )
    doc = LayerDocument(
        canvas_width=32,
        canvas_height=32,
        active_layer_id="base",
        layers=[source],
    )
    env = _harness("remove_background", {"layer_id": "base"}, doc)
    cutout = await _png(32, 32)
    monkeypatch.setattr(worker, "_get_base_image_bytes", AsyncMock(return_value=cutout))
    _patch_storage(monkeypatch)
    provider = AsyncMock()
    provider.run_task.return_value = TaskResult(output=cutout, source="cloud:test")

    result = await _run_job(env, provider)

    assert result["status"] == "succeeded"
    layers = _current_doc(env).layers or []
    hidden_base = next(layer for layer in layers if layer.id == "base")
    cutouts = [layer for layer in layers if layer.role == "subject"]
    assert hidden_base.visible is False
    assert len(cutouts) == 1
    assert cutouts[0].visible is True


@pytest.mark.asyncio
async def test_remove_background_rejects_a_locked_base(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A locked base is never hidden and the provider is never called."""
    source = LayerNode(
        id="base",
        name="Base",
        kind="raster",
        role="base",
        asset_id=uuid.uuid4(),
        z_index=0,
        locked=True,
    )
    doc = LayerDocument(
        canvas_width=32,
        canvas_height=32,
        active_layer_id="base",
        layers=[source],
    )
    env = _harness("remove_background", {"layer_id": "base"}, doc)
    _patch_storage(monkeypatch)
    provider = AsyncMock()

    with pytest.raises(LayerLockedError):
        await _run_job(env, provider)

    provider.run_task.assert_not_awaited()
    _assert_failed(env, ErrorCode.LAYER_LOCKED)
    layers = _current_doc(env).layers or []
    layer = next(item for item in layers if item.id == "base")
    assert layer.visible is True
    assert len(_current_doc(env).layers or []) == 1


@pytest.mark.asyncio
async def test_empty_alpha_mask_fails_before_the_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An all-zero mask fails with selection.empty and spends no provider call."""
    import pyvips

    from app.worker import worker

    mask_id = uuid.uuid4()
    env = _harness(
        "inpaint",
        {"prompt": "remove it", "mask_asset_id": str(mask_id)},
        LayerDocument(canvas_width=24, canvas_height=24),
    )
    blank = pyvips.Image.black(24, 24).new_from_image([0]).cast("uchar")
    empty_mask = bytes(blank.write_to_buffer(".png"))
    _patch_storage(monkeypatch, {"mask.png": empty_mask})
    env["assets"][mask_id] = Asset(
        id=mask_id,
        user_id=env["session"].user_id,
        storage_key="mask.png",
        mime_type="image/png",
        width=24,
        height=24,
        file_size=len(empty_mask),
        has_alpha=False,
    )
    monkeypatch.setattr(
        worker, "_get_base_image_bytes", AsyncMock(return_value=await _png(24, 24))
    )
    provider = AsyncMock()

    with pytest.raises(SelectionEmptyError):
        await _run_job(env, provider)

    provider.run_task.assert_not_awaited()
    _assert_failed(env, ErrorCode.SELECTION_EMPTY)
    assert env["run"].error_params == {"task": "inpaint", "prompt": "remove it"}


@pytest.mark.asyncio
async def test_selection_prompt_is_passed_to_the_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The step prompt reaches the inpainting provider verbatim."""
    from app.worker import worker

    mask_id = uuid.uuid4()
    env = _harness(
        "erase_selection",
        {
            "layer_id": "l1",
            "prompt": "去掉左侧绿衣女士",
            "mask_asset_id": str(mask_id),
        },
        LayerDocument(canvas_width=24, canvas_height=24),
    )
    mask = _mask_png(24, 24)
    _patch_storage(monkeypatch, {"mask.png": mask})
    env["assets"][mask_id] = Asset(
        id=mask_id,
        user_id=env["session"].user_id,
        storage_key="mask.png",
        mime_type="image/png",
        width=24,
        height=24,
        file_size=len(mask),
        has_alpha=False,
    )
    output = await _png(24, 24)
    monkeypatch.setattr(worker, "_get_base_image_bytes", AsyncMock(return_value=output))
    provider = AsyncMock()
    provider.run_task.return_value = TaskResult(output=output, source="cloud:test")

    result = await _run_job(env, provider)

    assert result["status"] == "succeeded"
    assert provider.run_task.await_args.kwargs["prompt"] == "去掉左侧绿衣女士"


@pytest.mark.asyncio
async def test_missing_prompt_uses_neutral_removal_instruction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No prompt never falls back to the old 'seamless inpaint' wording."""
    from app.worker import worker

    mask_id = uuid.uuid4()
    env = _harness(
        "inpaint",
        {"mask_asset_id": str(mask_id)},
        LayerDocument(canvas_width=24, canvas_height=24),
    )
    mask = _mask_png(24, 24)
    _patch_storage(monkeypatch, {"mask.png": mask})
    env["assets"][mask_id] = Asset(
        id=mask_id,
        user_id=env["session"].user_id,
        storage_key="mask.png",
        mime_type="image/png",
        width=24,
        height=24,
        file_size=len(mask),
        has_alpha=False,
    )
    output = await _png(24, 24)
    monkeypatch.setattr(worker, "_get_base_image_bytes", AsyncMock(return_value=output))
    provider = AsyncMock()
    provider.run_task.return_value = TaskResult(output=output, source="cloud:test")

    result = await _run_job(env, provider)

    assert result["status"] == "succeeded"
    prompt = provider.run_task.await_args.kwargs["prompt"]
    assert prompt.startswith("Remove the selected object")
    assert "seamless inpaint" not in prompt


@pytest.mark.asyncio
async def test_select_region_grounds_a_point_only_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prompt selection falls back to VLM bbox -> SAM points."""
    from app.worker import worker

    env = _harness(
        "select_region_by_prompt",
        {"prompt": "the left woman in green"},
        LayerDocument(canvas_width=64, canvas_height=48),
    )
    base = await _png(64, 48)
    mask = _mask_png(64, 48)
    monkeypatch.setattr(worker, "_get_base_image_bytes", AsyncMock(return_value=base))
    monkeypatch.setattr(
        worker,
        "ground_region",
        AsyncMock(return_value=(0.25, 0.25, 0.75, 0.75)),
    )
    _patch_storage(monkeypatch)
    provider = AsyncMock()
    provider.run_task.side_effect = [
        PromptUnsupportedError("point-only"),
        TaskResult(output=mask, source="cloud:local-cv/sam"),
    ]

    result = await _run_job(env, provider)

    assert result["status"] == "succeeded"
    points = provider.run_task.await_args.kwargs["points"]
    assert len(points) == 13
    assert {point["label"] for point in points} == {"foreground", "background"}
    assert provider.run_task.await_args.kwargs["prompt"] is None
    assert result["data"]["mask_asset_id"]


@pytest.mark.asyncio
async def test_select_region_grounding_failure_is_stable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A VLM that cannot localize the target fails with selection.grounding_failed."""
    from app.worker import worker

    env = _harness(
        "select_region_by_prompt",
        {"prompt": "the missing unicorn"},
        LayerDocument(canvas_width=64, canvas_height=48),
    )
    monkeypatch.setattr(
        worker, "_get_base_image_bytes", AsyncMock(return_value=await _png(64, 48))
    )
    monkeypatch.setattr(worker, "ground_region", AsyncMock(return_value=None))
    _patch_storage(monkeypatch)
    provider = AsyncMock()
    provider.run_task.side_effect = PromptUnsupportedError("point-only")

    with pytest.raises(SelectionGroundingFailedError):
        await _run_job(env, provider)

    _assert_failed(env, ErrorCode.SELECTION_GROUNDING_FAILED)
    assert env["run"].error_params == {
        "task": "select_region_by_prompt",
        "prompt": "the missing unicorn",
    }
    assert not any(isinstance(item, Revision) for item in env["added"])
