"""Integration tests for Server-Sent Events (SSE) and async candidate generation."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

from fastapi import status
import httpx
import pytest

from app.api.auth import get_current_user
from app.core.database import get_db_session
from app.main import app
from app.models.asset import Asset
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.models.user import User
from app.services.queue_svc import QueueService
from app.services.quota_svc import SessionBusyError


@pytest.fixture(autouse=True)
def _admit_session_execution(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep endpoint tests independent of the live session admission gate.

    Args:
        monkeypatch: Pytest patching helper.
    """
    monkeypatch.setattr("app.api.sessions.ensure_session_execution_slot", AsyncMock())


@pytest.mark.asyncio
async def test_generate_candidates_endpoint() -> None:
    """Verify POST /sessions/{id}/generate enqueues task and returns 202."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="test_async@studio.ai",
        password_hash="mock_hash",
        created_at=now,
    )
    sess_id = uuid.uuid4()
    session = EditSession(
        id=sess_id,
        user_id=user_id,
        title="Async Session",
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )

    mock_db = AsyncMock()
    mock_db.scalar.return_value = 0
    mock_db.get.return_value = session

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    # Mock QueueService.enqueue_tool_job
    orig_enqueue = QueueService.enqueue_tool_job
    enqueue_mock = AsyncMock(return_value="arq-job-1234")
    QueueService.enqueue_tool_job = enqueue_mock

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/sessions/{sess_id}/generate",
                json={
                    "prompt": "Majestic waterfall",
                    "count": 4,
                    "aspect_ratio": "16:9",
                },
            )
            assert resp.status_code == status.HTTP_202_ACCEPTED
            data = resp.json()
            assert data["job_id"] == "arq-job-1234"
            assert data["status"] == "queued"
            assert "tool_run_id" in data

        enqueued = enqueue_mock.call_args.kwargs["input_params"]
        assert enqueued["width"] == 1024
        assert enqueued["height"] == 576
    finally:
        QueueService.enqueue_tool_job = orig_enqueue
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_generate_rejects_unsupported_aspect_ratio() -> None:
    """An unsupported ratio is rejected before any run is enqueued."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="{{EMAIL_unsupported_ratio}}",
        password_hash="mock_hash",
        created_at=now,
    )
    sess_id = uuid.uuid4()
    session = EditSession(
        id=sess_id,
        user_id=user_id,
        title="Ratio Session",
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )

    mock_db = AsyncMock()
    mock_db.scalar.return_value = 0
    mock_db.get.return_value = session

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    orig_enqueue = QueueService.enqueue_tool_job
    enqueue_mock = AsyncMock(return_value="arq-job-1234")
    QueueService.enqueue_tool_job = enqueue_mock

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/sessions/{sess_id}/generate",
                json={"prompt": "Ratio check", "aspect_ratio": "7:3"},
            )
        assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        enqueue_mock.assert_not_called()
    finally:
        QueueService.enqueue_tool_job = orig_enqueue
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_execute_tool_endpoint() -> None:
    """Verify POST /sessions/{id}/execute-tool enqueues arbitrary vision task."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="test_tool@studio.ai",
        password_hash="mock_hash",
        created_at=now,
    )
    sess_id = uuid.uuid4()
    session = EditSession(
        id=sess_id,
        user_id=user_id,
        title="Tool Session",
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )

    mock_db = AsyncMock()
    mock_db.scalar.return_value = 0
    mock_db.get.return_value = session

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    orig_enqueue = QueueService.enqueue_tool_job
    QueueService.enqueue_tool_job = AsyncMock(return_value="tool-job-5678")

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/sessions/{sess_id}/execute-tool",
                json={
                    "tool_name": "remove_background",
                    "input_params": {},
                },
            )
            assert resp.status_code == status.HTTP_202_ACCEPTED
            data = resp.json()
            assert data["job_id"] == "tool-job-5678"
            assert data["status"] == "queued"
    finally:
        QueueService.enqueue_tool_job = orig_enqueue
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_select_candidate_endpoint() -> None:
    """Verify candidate selection creates new Revision mounting selected asset."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="test_select@studio.ai",
        password_hash="mock_hash",
        created_at=now,
    )
    sess_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    rev0_id = uuid.uuid4()

    session = EditSession(
        id=sess_id,
        user_id=user_id,
        title="Select Candidate Session",
        current_revision_id=rev0_id,
        candidate_asset_ids=[asset_id],
        created_at=now,
        updated_at=now,
    )
    asset = Asset(
        id=asset_id,
        user_id=user_id,
        storage_key="test_key.png",
        mime_type="image/png",
        width=1080,
        height=1080,
        file_size=2048,
        has_alpha=False,
        blurhash="L6PZfSi_.AyE",
    )
    rev0 = Revision(
        id=rev0_id,
        session_id=sess_id,
        revision_number=0,
        document={"canvas_width": 1080, "canvas_height": 1080, "layers": []},
    )

    mock_db = AsyncMock()
    mock_db.scalar.return_value = 0

    def mock_get(
        entity_cls: type[object], pk: object, **kwargs: object
    ) -> object | None:
        if entity_cls is EditSession:
            return session
        if entity_cls is Asset and pk == asset_id:
            return asset
        if entity_cls is Revision and pk == rev0_id:
            return rev0
        return None

    mock_db.get.side_effect = mock_get
    revision_result = MagicMock()
    revision_result.scalar_one_or_none.return_value = rev0
    mock_db.execute.return_value = revision_result

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/sessions/{sess_id}/select-candidate",
                json={"asset_id": str(asset_id)},
            )
            assert resp.status_code == status.HTTP_200_OK
            data = resp.json()
            assert data["source_asset_id"] == str(asset_id)
            assert len(data["document"]["layers"]) == 1
            assert data["document"]["layers"][0]["asset_id"] == str(asset_id)
            saved_revision = mock_db.add.call_args.args[0]
            assert saved_revision.document["layers"][0]["asset_id"] == str(asset_id)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_sse_event_stream_initial_snapshot() -> None:
    """Verify SSE endpoint subscribes and replays active tool run snapshot."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="test_sse@studio.ai",
        password_hash="mock_hash",
        created_at=now,
    )
    sess_id = uuid.uuid4()
    session = EditSession(
        id=sess_id,
        user_id=user_id,
        title="SSE Session",
        created_at=now,
        updated_at=now,
    )
    _ = session
    tool_run = ToolRun(
        id=uuid.uuid4(),
        session_id=sess_id,
        tool_name="generate_image",
        status="running",
        progress=45,
    )

    mock_db = AsyncMock()
    mock_db.scalar.return_value = 0

    runs_result = MagicMock()
    runs_result.scalars.return_value.all.return_value = [tool_run]

    mock_db.execute.return_value = runs_result

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    # Mock Redis client and pubsub
    mock_pubsub = AsyncMock()
    mock_pubsub.get_message.return_value = None  # Will emit ping then exit

    mock_redis = MagicMock()
    mock_redis.pubsub.return_value = mock_pubsub

    import app.api.events as events_module

    orig_get_redis = events_module.get_redis_client
    events_module.get_redis_client = lambda: mock_redis

    try:
        from app.api.events import session_event_generator

        factory = MagicMock()
        factory.return_value.__aenter__ = AsyncMock(return_value=mock_db)
        factory.return_value.__aexit__ = AsyncMock(return_value=None)
        with patch("app.api.events.async_session_factory", factory):
            gen = session_event_generator(sess_id)
            # Read the first event produced from the snapshot
            first_event = await gen.asend(None)
            assert "event: progress" in first_event
            assert '"progress": 45' in first_event
            assert '"tool_name": "generate_image"' in first_event

            # Ensure subscription was opened first
            mock_pubsub.subscribe.assert_awaited_once_with(f"session:{sess_id}:events")
            await gen.aclose()
    finally:
        events_module.get_redis_client = orig_get_redis
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_sse_snapshot_reports_failure_code() -> None:
    """Verify a failed run snapshot carries the stable error code and params."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="{{EMAIL_430dmqud}}",
        password_hash="mock_hash",
        created_at=now,
    )
    sess_id = uuid.uuid4()
    tool_run = ToolRun(
        id=uuid.uuid4(),
        session_id=sess_id,
        tool_name="generate_image",
        status="failed",
        progress=60,
        error_message="Task execution failed; please retry",
        error_code="task.execution_failed",
        error_params={},
    )

    mock_db = AsyncMock()
    mock_db.scalar.return_value = 0
    runs_result = MagicMock()
    runs_result.scalars.return_value.all.return_value = [tool_run]
    mock_db.execute.return_value = runs_result

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    mock_pubsub = AsyncMock()
    mock_pubsub.get_message.return_value = None

    mock_redis = MagicMock()
    mock_redis.pubsub.return_value = mock_pubsub

    import app.api.events as events_module

    orig_get_redis = events_module.get_redis_client
    events_module.get_redis_client = lambda: mock_redis

    try:
        from app.api.events import session_event_generator

        factory = MagicMock()
        factory.return_value.__aenter__ = AsyncMock(return_value=mock_db)
        factory.return_value.__aexit__ = AsyncMock(return_value=None)
        with patch("app.api.events.async_session_factory", factory):
            gen = session_event_generator(sess_id)
            first_event = await gen.asend(None)
            assert "event: error" in first_event
            assert '"error_code": "task.execution_failed"' in first_event
            assert '"params": {}' in first_event
            assert '"error": "Task execution failed; please retry"' in first_event
            await gen.aclose()
    finally:
        events_module.get_redis_client = orig_get_redis
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_session_asset_and_candidate_ownership() -> None:
    """Only session-owned candidates may be viewed or selected."""
    user_id, session_id, asset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    user = User(id=user_id, email="test@example.com", password_hash="hash")
    session = EditSession(
        id=session_id, user_id=user_id, candidate_asset_ids=[asset_id]
    )
    asset = Asset(
        id=asset_id,
        user_id=user_id,
        storage_key="test.png",
        mime_type="image/png",
        width=1,
        height=1,
        file_size=3,
        has_alpha=False,
    )
    db = AsyncMock()
    db.get.side_effect = lambda cls, pk: (
        session if cls is EditSession else asset if cls is Asset else None
    )
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    from unittest.mock import patch

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        with patch(
            "app.api.sessions.storage_service.read_file_bytes",
            new_callable=AsyncMock,
            return_value=b"png",
        ):
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                url = f"/api/sessions/{session_id}/assets/{asset_id}"
                response = await client.get(url)
                assert response.status_code == 200 and response.content == b"png"
                asset.user_id = uuid.uuid4()
                assert (await client.get(url)).status_code == 404
                assert (
                    await client.post(
                        f"/api/sessions/{session_id}/select-candidate",
                        json={"asset_id": str(asset_id)},
                    )
                ).status_code == 404
                asset.user_id = user_id
                session.candidate_asset_ids = []
                assert (await client.get(url)).status_code == 404
                assert (
                    await client.post(
                        f"/api/sessions/{session_id}/select-candidate",
                        json={"asset_id": str(asset_id)},
                    )
                ).status_code == 404
                session.user_id = uuid.uuid4()
                assert (await client.get(url)).status_code == 404
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_sse_replays_persisted_generation_result() -> None:
    """A completed task is recoverable after an SSE connection race."""
    from unittest.mock import patch

    from app.api.events import session_event_generator

    session_id = uuid.uuid4()
    run = ToolRun(
        id=uuid.uuid4(),
        session_id=session_id,
        tool_name="generate_image",
        status="succeeded",
        progress=100,
        result_data={
            "source": "mock",
            "fallback_reason": "Cloud generation request failed",
            "generated_asset_ids": [str(uuid.uuid4())],
        },
    )
    db = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = [run]
    db.execute.return_value = result
    redis = MagicMock()
    redis.pubsub.return_value = AsyncMock()
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=db)
    factory.return_value.__aexit__ = AsyncMock(return_value=None)
    with (
        patch("app.api.events.get_redis_client", return_value=redis),
        patch("app.api.events.async_session_factory", factory),
    ):
        generator = session_event_generator(session_id)
        event = await anext(generator)
        assert "event: step_completed" in event
        assert '"source": "mock"' in event
        await generator.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "payload"),
    [
        (
            "/generate",
            {"prompt": "Busy session", "count": 1, "aspect_ratio": "1:1"},
        ),
        (
            "/execute-tool",
            {"tool_name": "remove_background", "input_params": {}},
        ),
    ],
)
async def test_busy_session_rejects_submission(
    path: str,
    payload: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A second asynchronous submission is rejected with the active task named."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="{{EMAIL_busy_gate}}",
        password_hash="mock_hash",
        created_at=now,
    )
    sess_id = uuid.uuid4()
    session = EditSession(
        id=sess_id,
        user_id=user_id,
        title="Busy Session",
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )
    active_run_id = uuid.uuid4()

    async def busy(*_args: object, **_kwargs: object) -> None:
        await asyncio.sleep(0)
        raise SessionBusyError(active_run_id, "remove_background")

    mock_db = AsyncMock()
    mock_db.get.return_value = session
    enqueue = AsyncMock(return_value="job")
    monkeypatch.setattr("app.api.sessions.ensure_session_execution_slot", busy)
    monkeypatch.setattr(QueueService, "enqueue_tool_job", enqueue)
    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(f"/api/sessions/{sess_id}{path}", json=payload)
        assert resp.status_code == status.HTTP_409_CONFLICT
        body = resp.json()
        assert body["error_code"] == "session.execution_in_progress"
        assert body["params"] == {
            "active_run_id": str(active_run_id),
            "tool_name": "remove_background",
        }
        enqueue.assert_not_called()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_run_queued_published_before_enqueue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An admitted run is announced as queued before the worker can claim it."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="{{EMAIL_run_queued}}",
        password_hash="mock_hash",
        created_at=now,
    )
    sess_id = uuid.uuid4()
    session = EditSession(
        id=sess_id,
        user_id=user_id,
        title="Queued Session",
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )
    order: list[str] = []
    published: list[dict[str, object]] = []

    async def publish(_redis: object, _sid: str, payload: dict[str, object]) -> None:
        await asyncio.sleep(0)
        order.append("publish")
        published.append(payload)

    async def enqueue(**_kwargs: object) -> str:
        await asyncio.sleep(0)
        order.append("enqueue")
        return "job-queued"

    mock_db = AsyncMock()
    mock_db.get.return_value = session
    mock_db.scalar.return_value = 0
    monkeypatch.setattr("app.api.sessions.publish_session_event", publish)
    monkeypatch.setattr("app.api.sessions.get_redis_client", lambda: object())
    monkeypatch.setattr(QueueService, "enqueue_tool_job", enqueue)
    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/sessions/{sess_id}/execute-tool",
                json={"tool_name": "remove_background", "input_params": {}},
            )
        assert resp.status_code == status.HTTP_202_ACCEPTED
        assert order == ["publish", "enqueue"]
        assert published[0]["event_type"] == "run_queued"
        assert published[0]["tool_run_id"] == resp.json()["tool_run_id"]
        assert published[0]["tool_name"] == "remove_background"
        assert published[0]["status"] == "queued"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_session_endpoints_require_authentication() -> None:
    """Unauthenticated requests must be rejected before touching session data."""
    session_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    app.dependency_overrides[get_db_session] = lambda: AsyncMock()

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            requests = [
                c.get(f"/api/sessions/{session_id}"),
                c.post(f"/api/sessions/{session_id}/generate", json={"prompt": "x"}),
                c.get(f"/api/sessions/{session_id}/assets/{asset_id}"),
                c.post(
                    f"/api/sessions/{session_id}/select-candidate",
                    json={"asset_id": str(asset_id)},
                ),
            ]
            for response in [await coro for coro in requests]:
                assert response.status_code == status.HTTP_401_UNAUTHORIZED
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_sse_last_event_id_header_precedence_and_shutdown_drain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SSE endpoint prefers Last-Event-ID header, uses 1 DB tx, and drains."""
    import app.api.events as events_module
    from app.services.queue_svc import SSEFrame, SSEPubSubMultiplexer

    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    user = User(
        id=user_id,
        email="sse_resume@studio.ai",
        password_hash="mock_hash",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Resume Session",
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )

    tx_enter_count = 0
    mock_db = AsyncMock()
    mock_db.get.return_value = session
    runs_result = MagicMock()
    runs_result.scalars.return_value.all.return_value = []
    mock_db.execute.return_value = runs_result

    class _CountingFactory:
        def __call__(self) -> object:
            class _Ctx:
                async def __aenter__(self) -> object:
                    nonlocal tx_enter_count
                    tx_enter_count += 1
                    return mock_db

                async def __aexit__(self, *_args: object) -> None:
                    return None

            return _Ctx()

    captured_last_ids: list[str] = []

    async def fake_replay(
        channel: str,
        last_event_id: str,
        *,
        redis_client: object = None,
        count: int = 500,
    ) -> list[SSEFrame]:
        _ = channel, redis_client, count
        await asyncio.sleep(0)
        captured_last_ids.append(last_event_id)
        return [
            SSEFrame(
                event_id="1700000000000-2",
                event_type="progress",
                data='{"id":"1700000000000-2","event_type":"progress","progress":60}',
            )
        ]

    shutdown_event = asyncio.Event()
    shutdown_event.set()
    app.state.shutdown_event = shutdown_event

    fake_mux = MagicMock(spec=SSEPubSubMultiplexer)
    live_queue: asyncio.Queue[SSEFrame | None] = asyncio.Queue(maxsize=64)
    # Put a duplicate frame that should be dropped + verify shutdown exits immediately
    live_queue.put_nowait(
        SSEFrame(
            event_id="1700000000000-2",
            event_type="progress",
            data='{"id":"1700000000000-2","event_type":"progress","progress":60}',
        )
    )
    fake_mux.subscribe = AsyncMock(return_value=live_queue)
    fake_mux.unsubscribe = AsyncMock()

    monkeypatch.setattr(events_module, "async_session_factory", _CountingFactory())
    monkeypatch.setattr(
        events_module, "load_user_from_request", AsyncMock(return_value=user)
    )
    monkeypatch.setattr(events_module, "replay_sse_stream", fake_replay)
    monkeypatch.setattr(events_module, "get_sse_multiplexer", lambda: fake_mux)

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.get(
                f"/api/sessions/{session_id}/events",
                params={"last_event_id": "1700000000000-0"},
                headers={"Last-Event-ID": "1700000000000-1"},
            )
        assert resp.status_code == status.HTTP_200_OK
        assert tx_enter_count == 1
        assert captured_last_ids == ["1700000000000-1"]
        assert "id: 1700000000000-2\n" in resp.text
        assert resp.text.count("1700000000000-2") == 2  # id line + json data, once
        fake_mux.unsubscribe.assert_awaited_once()
    finally:
        if hasattr(app.state, "shutdown_event"):
            del app.state.shutdown_event
