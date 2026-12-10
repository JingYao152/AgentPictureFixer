"""Regression tests for the hardened asynchronous job runtime."""

# ruff: file-ignore[any-type]

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import json
import threading
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, ClassVar, cast
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

from fastapi import status
import httpx
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
import pytest
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.agent.react import SyncCommitResult, run_react_loop
from app.api.auth import get_current_user
import app.api.events as events_module
from app.core.config import TOOL_DEADLINE_SECONDS, settings
from app.core.database import engine, get_db_session
from app.core.errors import ErrorCode
from app.main import app, pool_timeout_handler
from app.models.asset import Asset
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.models.user import User
from app.providers.adapters import (
    RATE_LIMITED,
    SERVICE_ERROR,
    AdapterError,
    VisionAdapter,
)
from app.providers.base import TaskResult
from app.providers.cloud_provider import (
    CloudAPIProvider,
    ProviderRateLimitedError,
    ProviderUnavailableError,
)
from app.providers.mock_provider import MockVisionProvider
from app.providers.tasks import VisionTask
from app.schemas.layer_doc import LayerDocument, LayerNode
from app.services.agent_svc import _DbReactRuntime
import app.services.plan_svc as plan_svc_module
from app.services.plan_svc import PlanService
from app.services.quota_svc import (
    QueueFullError,
    SessionBusyError,
    ensure_queue_slot,
    ensure_session_execution_slot,
)
from app.services.revision_svc import RevisionConflictError
from app.services.tool_run_svc import mark_run_cancelled
from app.tools.defs import register_all_tools
import app.worker.worker as worker_module
from app.worker.worker import ASYNC_TOOL_HANDLERS, _save_asset, execute_tool_job

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator


def test_engine_uses_configured_pool_limits() -> None:
    """The engine honors explicit pool size, overflow, and acquire timeout."""
    pool = cast("Any", engine.pool)
    assert pool.size() == settings.db_pool_size
    assert pool._max_overflow == settings.db_max_overflow
    assert pool._timeout == settings.db_pool_timeout


def test_pool_exhaustion_maps_to_stable_error() -> None:
    """A checkout timeout renders the service-unavailable envelope."""
    response = pool_timeout_handler(
        cast("Any", None), PoolTimeoutError("pool exhausted")
    )
    body = json.loads(cast("bytes", response.body))
    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert body["error_code"] == ErrorCode.SERVICE_UNAVAILABLE
    assert body["params"] == {"timeout_seconds": settings.db_pool_timeout}


def test_sse_route_has_no_request_scoped_session() -> None:
    """The SSE route dependency tree never resolves get_db_session."""
    route = cast(
        "Any",
        next(
            item
            for item in events_module.router.routes
            if getattr(item, "path", None) == "/sessions/{session_id}/events"
        ),
    )
    dependant = route.dependant

    def calls(node: Any) -> set[str]:
        found: set[str] = set()
        for dependency in node.dependencies:
            found.add(getattr(dependency.call, "__name__", ""))
            found |= calls(dependency)
        return found

    assert "get_db_session" not in calls(dependant)


class _QuotaDB:
    """Serialize quota checks with an in-process stand-in for an advisory lock."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.queued = 0

    async def execute(self, _statement: Any) -> None:
        await self.lock.acquire()

    async def scalar(self, _statement: Any) -> int:
        return self.queued

    def release(self) -> None:
        if self.lock.locked():
            self.lock.release()


@pytest.mark.asyncio
async def test_queue_quota_serializes_concurrent_submissions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent submissions cannot overshoot the per-user queue limit."""
    monkeypatch.setattr(settings, "user_max_queued_runs", 3)
    db = _QuotaDB()
    user_id = uuid.uuid4()

    async def submit() -> bool:
        try:
            await ensure_queue_slot(cast("Any", db), user_id)
            db.queued += 1
            return True
        except QueueFullError:
            return False
        finally:
            db.release()

    results = await asyncio.gather(*(submit() for _ in range(20)))
    assert sum(results) == 3
    assert db.queued == 3


class _RateLimitThenSuccess:
    """Adapter that rate limits once with Retry-After, then succeeds."""

    model = "m"
    supported_tasks = frozenset({VisionTask.GENERATE})
    task_models: ClassVar[dict[VisionTask, str]] = {}
    max_retries = 1
    cost_per_call = 0.0

    def __init__(self) -> None:
        self.name = f"rate-{uuid.uuid4().hex}"
        self.calls = 0

    def timeout_for(self, task: VisionTask) -> float:
        """Return a permissive timeout."""
        return 1.0

    async def generate(
        self, prompt: str, width: int, height: int, count: int
    ) -> list[bytes]:
        """Rate limit once, then return one image.

        Args:
            prompt: Text prompt.
            width: Output width.
            height: Output height.
            count: Candidate count.

        Returns:
            One encoded image.

        Raises:
            AdapterError: The first call is rate limited.
        """
        _ = prompt, width, height, count
        self.calls += 1
        if self.calls == 1:
            raise AdapterError(RATE_LIMITED, retryable=True, retry_after=1.25)
        return [b"image"]


class _NonRetryableAdapter(_RateLimitThenSuccess):
    """Adapter that fails with a non-retryable service error."""

    def __init__(self) -> None:
        super().__init__()
        self.name = f"fatal-{uuid.uuid4().hex}"

    async def generate(
        self, prompt: str, width: int, height: int, count: int
    ) -> list[bytes]:
        """Always fail without retrying.

        Args:
            prompt: Text prompt.
            width: Output width.
            height: Output height.
            count: Candidate count.

        Raises:
            AdapterError: Always.
        """
        _ = prompt, width, height, count
        self.calls += 1
        raise AdapterError(SERVICE_ERROR)


class _AlwaysRateLimited(_RateLimitThenSuccess):
    """Adapter that keeps rate limiting until the attempt budget is spent."""

    def __init__(self) -> None:
        super().__init__()
        self.name = f"limited-{uuid.uuid4().hex}"
        self.max_retries = 2

    async def generate(
        self, prompt: str, width: int, height: int, count: int
    ) -> list[bytes]:
        """Always fail with a retryable rate limit.

        Args:
            prompt: Text prompt.
            width: Output width.
            height: Output height.
            count: Candidate count.

        Raises:
            AdapterError: Always.
        """
        _ = prompt, width, height, count
        self.calls += 1
        raise AdapterError(RATE_LIMITED, retryable=True, retry_after=0.0)


class _ConcurrentAdapter(_RateLimitThenSuccess):
    """Adapter tracking peak concurrent calls."""

    max_retries = 0

    def __init__(self) -> None:
        super().__init__()
        self.name = f"concurrent-{uuid.uuid4().hex}"
        self.active = 0
        self.peak = 0

    async def generate(
        self, prompt: str, width: int, height: int, count: int
    ) -> list[bytes]:
        """Measure concurrency while yielding once.

        Args:
            prompt: Text prompt.
            width: Output width.
            height: Output height.
            count: Candidate count.

        Returns:
            One encoded image.
        """
        _ = prompt, width, height, count
        self.active += 1
        self.peak = max(self.peak, self.active)
        await asyncio.sleep(0.01)
        self.active -= 1
        return [b"image"]


@pytest.mark.asyncio
async def test_rate_limit_honors_retry_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 429 waits for Retry-After instead of retrying immediately."""
    sleeps: list[float] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)
        await real_sleep(0)

    monkeypatch.setattr("app.providers.cloud_provider.asyncio.sleep", fake_sleep)
    adapter = _RateLimitThenSuccess()
    result = await CloudAPIProvider(
        adapters=cast("list[VisionAdapter]", [adapter]), mode="real"
    ).run_task(VisionTask.GENERATE, prompt="x", width=8, height=8, count=1)

    assert result.output == [b"image"]
    assert adapter.calls == 2
    assert len(sleeps) == 1
    assert 1.25 <= sleeps[0] <= 2.25


@pytest.mark.asyncio
async def test_non_retryable_failure_is_not_retried() -> None:
    """A non-retryable adapter failure stops after one attempt."""
    adapter = _NonRetryableAdapter()
    with pytest.raises(ProviderUnavailableError):
        await CloudAPIProvider(
            adapters=cast("list[VisionAdapter]", [adapter]), mode="real"
        ).run_task(VisionTask.GENERATE, prompt="x", width=8, height=8, count=1)
    assert adapter.calls == 1


@pytest.mark.asyncio
async def test_rate_limit_budget_is_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Persistent rate limiting stops at the attempt limit."""
    monkeypatch.setattr("app.providers.cloud_provider.asyncio.sleep", AsyncMock())
    adapter = _AlwaysRateLimited()
    with pytest.raises(ProviderRateLimitedError) as exc:
        await CloudAPIProvider(
            adapters=cast("list[VisionAdapter]", [adapter]), mode="real"
        ).run_task(VisionTask.GENERATE, prompt="x", width=8, height=8, count=1)
    assert adapter.calls == 3
    assert exc.value.retry_after == pytest.approx(0.0)


@pytest.mark.asyncio
async def test_provider_and_user_concurrency_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Provider and user semaphores bound simultaneous calls."""
    monkeypatch.setattr(settings, "provider_concurrency_limit", 2)
    monkeypatch.setattr(settings, "user_concurrency_limit", 10)
    provider_adapter = _ConcurrentAdapter()
    provider = CloudAPIProvider(
        adapters=cast("list[VisionAdapter]", [provider_adapter]), mode="real"
    )
    await asyncio.gather(
        *(
            provider.run_task(
                VisionTask.GENERATE,
                prompt="x",
                width=8,
                height=8,
                count=1,
                user_id=uuid.uuid4(),
            )
            for _ in range(6)
        )
    )
    assert provider_adapter.peak <= 2

    monkeypatch.setattr(settings, "provider_concurrency_limit", 10)
    monkeypatch.setattr(settings, "user_concurrency_limit", 1)
    user_id = uuid.uuid4()
    user_adapter = _ConcurrentAdapter()
    user_provider = CloudAPIProvider(
        adapters=cast("list[VisionAdapter]", [user_adapter]), mode="real"
    )
    await asyncio.gather(
        *(
            user_provider.run_task(
                VisionTask.GENERATE,
                prompt="x",
                width=8,
                height=8,
                count=1,
                user_id=user_id,
            )
            for _ in range(4)
        )
    )
    assert user_adapter.peak == 1


def _tool_run_client(
    db: AsyncMock, user: User
) -> tuple[httpx.AsyncClient, httpx.ASGITransport]:
    """Build an ASGI client with auth and database dependencies overridden.

    Args:
        db: Mocked request-scoped database session.
        user: Authenticated user returned by the override.

    Returns:
        Client and its ASGI transport.
    """
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    transport = httpx.ASGITransport(app=cast("Any", app))
    return (
        httpx.AsyncClient(transport=transport, base_url="http://test"),
        transport,
    )


@pytest.mark.asyncio
async def test_tool_run_query_and_cancel_endpoints() -> None:
    """Owners can query and cancel a run; foreign runs report not_found."""
    now = datetime.now(UTC)
    user_id, session_id, run_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    user = User(id=user_id, email="{{EMAIL_runtime_owner}}", password_hash="hash")
    run = ToolRun(
        id=run_id,
        session_id=session_id,
        tool_name="remove_background",
        input_params={},
        status="queued",
        progress=0,
        created_at=now,
    )
    db = AsyncMock()
    db.scalar.return_value = run.id
    db.get.return_value = run
    publish = AsyncMock()

    with patch("app.api.tool_runs.publish_run_cancelled", publish):
        client, _ = _tool_run_client(db, user)
        async with client:
            detail = await client.get(f"/api/tool-runs/{run_id}")
            assert detail.status_code == status.HTTP_200_OK
            assert detail.json()["status"] == "queued"

            cancelled = await client.post(f"/api/tool-runs/{run_id}/cancel")
            assert cancelled.status_code == status.HTTP_200_OK
            assert cancelled.json()["status"] == "cancelled"
            assert cancelled.json()["error_code"] == ErrorCode.JOB_CANCELLED
            publish.assert_awaited_once()
    app.dependency_overrides.clear()

    assert run.status == "cancelled"
    assert mark_run_cancelled(run) is False


@pytest.mark.asyncio
async def test_foreign_tool_run_is_not_found() -> None:
    """A run owned by another user reports the same not-found code."""
    user = User(
        id=uuid.uuid4(), email="{{EMAIL_runtime_foreign}}", password_hash="hash"
    )
    db = AsyncMock()
    db.scalar.return_value = None
    db.get.return_value = None
    client, _ = _tool_run_client(db, user)
    try:
        async with client:
            response = await client.get(f"/api/tool-runs/{uuid.uuid4()}")
        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.json()["error_code"] == ErrorCode.JOB_NOT_FOUND
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_sse_snapshot_is_bounded_and_session_closes() -> None:
    """The snapshot query is windowed and its session closes before yielding."""
    session_id = uuid.uuid4()
    captured: dict[str, Any] = {}
    closed = False
    run = ToolRun(
        id=uuid.uuid4(),
        session_id=session_id,
        tool_name="generate_image",
        status="cancelled",
        progress=40,
        error_code=ErrorCode.JOB_CANCELLED,
    )

    class _Session:
        async def __aenter__(self) -> Any:
            return self

        async def __aexit__(self, *_args: Any) -> None:
            nonlocal closed
            closed = True

        async def execute(self, statement: Any) -> Any:
            captured["statement"] = statement
            result = MagicMock()
            result.scalars.return_value.all.return_value = [run]
            return result

    with patch.object(events_module, "async_session_factory", _Session):
        snapshot = await events_module._load_snapshot(session_id)

    sql = str(captured["statement"])
    assert "finished_at >=" in sql
    assert closed is True
    assert snapshot[0]["event_type"] == "cancelled"
    assert snapshot[0]["status"] == "cancelled"


@pytest.mark.asyncio
async def test_plan_creation_releases_connection_before_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The plan endpoint commits before invoking the planning model."""
    order: list[str] = []
    session_id = uuid.uuid4()
    session = EditSession(id=session_id, user_id=uuid.uuid4(), title="s")
    db = AsyncMock()
    db.get.return_value = session

    async def commit() -> None:
        order.append("commit")
        await asyncio.sleep(0)

    db.commit.side_effect = commit

    async def ainvoke(_state: Any) -> dict[str, Any]:
        order.append("llm")
        await asyncio.sleep(0)
        return {"status": "pending_confirm", "steps": []}

    monkeypatch.setattr(plan_svc_module.plan_graph, "ainvoke", ainvoke)
    monkeypatch.setattr(plan_svc_module, "get_redis_client", lambda: AsyncMock())

    await PlanService.create_plan(
        session_id=session_id,
        user_prompt="x",
        base_revision_id=None,
        db=db,
    )

    assert order.index("commit") < order.index("llm")


class _RecordingSnapshotDB:
    """Record reads and commits issued by the DB-backed ReAct runtime."""

    def __init__(self, session: EditSession, revision: Revision) -> None:
        self.session = session
        self.revision = revision
        self.order: list[str] = []

    async def get(self, model: Any, _ident: Any, **_kwargs: Any) -> Any:
        self.order.append("read")
        return self.session if model is EditSession else self.revision

    async def commit(self) -> None:
        self.order.append("commit")


class _RecordingRuntime(_DbReactRuntime):
    """Record tool commits without touching the database."""

    order: list[str]

    async def commit_document(
        self,
        *,
        document: LayerDocument,
        base_revision_id: uuid.UUID | None,
        action_summary: str,
    ) -> SyncCommitResult:
        _ = base_revision_id
        self.order.append("tool_commit")
        return SyncCommitResult(
            revision_id=uuid.uuid4(),
            revision_number=2,
            document=document,
            canvas_context="canvas",
            summary=action_summary,
        )


class _SessionGateResult:
    """Result wrapper exposing the active-run row to the admission helper."""

    def __init__(self, rows: list[tuple[uuid.UUID, str]]) -> None:
        self._rows = rows

    def first(self) -> tuple[uuid.UUID, str] | None:
        return self._rows[0] if self._rows else None


class _SessionGateDB:
    """Serialize session admission with an in-process advisory-lock stand-in."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.active: list[tuple[uuid.UUID, str]] = []

    async def execute(self, statement: Any) -> Any:
        if "pg_advisory_xact_lock" in str(statement):
            await self.lock.acquire()
            return MagicMock()
        return _SessionGateResult(list(self.active))

    def release(self) -> None:
        if self.lock.locked():
            self.lock.release()


@pytest.mark.asyncio
async def test_session_admission_allows_one_active_run() -> None:
    """Concurrent submissions for one session yield one run and one rejection."""
    db = _SessionGateDB()
    session_id = uuid.uuid4()

    async def submit(tool_name: str) -> tuple[str, SessionBusyError | None]:
        try:
            await ensure_session_execution_slot(cast("Any", db), session_id)
        except SessionBusyError as exc:
            db.release()
            return "busy", exc
        run_id = uuid.uuid4()
        db.active.append((run_id, tool_name))
        db.release()
        return "admitted", None

    results = await asyncio.gather(submit("remove_background"), submit("upscale"))
    kinds = sorted(result[0] for result in results)
    assert kinds == ["admitted", "busy"]
    busy = next(exc for kind, exc in results if kind == "busy")
    assert busy is not None
    assert busy.active_run_id == db.active[0][0]
    assert busy.tool_name == db.active[0][1]


@pytest.mark.asyncio
async def test_react_snapshot_commit_precedes_every_model_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A multi-iteration ReAct turn holds no connection during any model call."""
    register_all_tools()
    now = datetime.now(UTC)
    session_id, revision_id = uuid.uuid4(), uuid.uuid4()
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="ReAct",
        current_revision_id=revision_id,
        created_at=now,
        updated_at=now,
    )
    revision = Revision(
        id=revision_id,
        session_id=session_id,
        revision_number=1,
        document={
            "canvas_width": 64,
            "canvas_height": 64,
            "active_layer_id": "l1",
            "layers": [LayerNode(id="l1", name="Base", role="base").model_dump()],
        },
        created_at=now,
    )
    db = _RecordingSnapshotDB(session, revision)

    async def _context(*_args: Any, **_kwargs: Any) -> tuple[str, None]:
        await asyncio.sleep(0)
        return "canvas", None

    monkeypatch.setattr(
        "app.services.agent_svc.load_canvas_observation_context", _context
    )
    runtime = _RecordingRuntime(
        cast("Any", db),
        session_id=session_id,
        message_id=uuid.uuid4(),
        include_selection=False,
    )
    runtime.order = db.order
    responses = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "id": "call_1",
                    "name": "add_text_layer",
                    "args": {"x": 1, "y": 1, "text": "Hi", "name": "Caption"},
                }
            ],
        ),
        AIMessage(content="Done."),
    ]
    model_index = 0

    def _invoke(_messages: Any) -> AIMessage:
        nonlocal model_index
        db.order.append("model")
        reply = responses[min(model_index, len(responses) - 1)]
        model_index += 1
        return reply

    result = await run_react_loop(
        session_id=session_id,
        message_id=uuid.uuid4(),
        prompt="Add a label",
        runtime=runtime,
        model=RunnableLambda(_invoke),
        max_iterations=3,
    )

    assert result.iterations == 1, f"stop_reason={result.stop_reason} order={db.order}"
    assert "tool_commit" in db.order, (result.stop_reason, result.error, db.order)
    model_positions = [index for index, item in enumerate(db.order) if item == "model"]
    assert len(model_positions) == 2
    for index in model_positions:
        assert index > 0
        assert db.order[index - 1] in {"commit", "tool_commit"}


@pytest.mark.asyncio
async def test_export_renders_off_loop_after_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Export commits before rendering and renders on a worker thread."""
    now = datetime.now(UTC)
    user_id, session_id, revision_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    user = User(id=user_id, email="{{EMAIL_runtime_export}}", password_hash="hash")
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Export",
        current_revision_id=revision_id,
        created_at=now,
        updated_at=now,
    )
    revision = Revision(
        id=revision_id,
        session_id=session_id,
        revision_number=1,
        document={"canvas_width": 8, "canvas_height": 8, "layers": []},
        created_at=now,
    )
    db = AsyncMock()
    db.get.return_value = session
    revision_result = MagicMock()
    revision_result.scalar_one_or_none.return_value = revision
    db.execute.return_value = revision_result
    order: list[str] = []
    threads: list[threading.Thread] = []

    async def commit() -> None:
        order.append("commit")
        await asyncio.sleep(0)

    db.commit.side_effect = commit

    def fake_render(*_args: Any, **_kwargs: Any) -> bytes:
        order.append("render")
        threads.append(threading.current_thread())
        return b"png"

    monkeypatch.setattr("app.api.export.render_document", fake_render)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.post(
                f"/api/sessions/{session_id}/export",
                json={"format": "png", "scale": 1.0},
            )
        assert response.status_code == status.HTTP_200_OK
        assert order.index("commit") < order.index("render")
        assert threads[0] is not threading.main_thread()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_password_hashing_runs_off_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Registration hashes bcrypt passwords on a worker thread."""
    threads: list[threading.Thread] = []

    def fake_hash(password: str) -> str:
        threads.append(threading.current_thread())
        return "hashed"

    monkeypatch.setattr("app.api.auth.hash_password", fake_hash)
    db = AsyncMock()
    existing = MagicMock()
    existing.scalar_one_or_none.return_value = None
    db.execute.return_value = existing

    async def refresh(instance: User) -> None:
        instance.id = uuid.uuid4()
        instance.created_at = datetime.now(UTC)
        await asyncio.sleep(0)

    db.refresh.side_effect = refresh
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/auth/register",
                json={"email": "{{EMAIL_runtime_hash}}", "password": "secret"},
            )
        assert response.status_code == status.HTTP_201_CREATED
        assert threads and threads[0] is not threading.main_thread()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_segmentation_commits_before_provider_call() -> None:
    """Segmentation releases its connection before calling the provider."""
    now = datetime.now(UTC)
    user_id, session_id, revision_id, asset_id = (
        uuid.uuid4(),
        uuid.uuid4(),
        uuid.uuid4(),
        uuid.uuid4(),
    )
    user = User(id=user_id, email="{{EMAIL_runtime_segment}}", password_hash="hash")
    mask = await MockVisionProvider(step_delay=0.0).segment(
        (await MockVisionProvider(step_delay=0.0).generate_image("x", 64, 64, 1))[0],
        [{"x": 32, "y": 32, "label": "foreground"}],
    )
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Segment",
        current_revision_id=revision_id,
        created_at=now,
        updated_at=now,
    )
    revision = Revision(
        id=revision_id,
        session_id=session_id,
        revision_number=1,
        document={
            "canvas_width": 64,
            "canvas_height": 64,
            "layers": [
                {
                    "id": "l1",
                    "name": "Base",
                    "kind": "raster",
                    "asset_id": str(asset_id),
                    "z_index": 0,
                }
            ],
        },
        created_at=now,
    )
    asset = Asset(
        id=asset_id,
        user_id=user_id,
        storage_key="x.png",
        mime_type="image/png",
        width=64,
        height=64,
        file_size=1,
        has_alpha=False,
    )
    db = AsyncMock()
    db.get.side_effect = lambda model, *_a, **_kw: (
        session if model is EditSession else asset
    )
    revision_result = MagicMock()
    revision_result.scalar_one_or_none.return_value = revision
    db.execute.return_value = revision_result
    committed = False

    async def commit() -> None:
        nonlocal committed
        committed = True
        await asyncio.sleep(0)

    db.commit.side_effect = commit

    class _Provider:
        async def run_task(self, _task: VisionTask, **_kwargs: Any) -> TaskResult:
            assert committed is True
            return TaskResult(output=mask, source="cloud:test/mask")

    selection = AsyncMock()
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    from app.api.segmentation import get_segmentation_provider

    app.dependency_overrides[get_segmentation_provider] = lambda: _Provider()
    with (
        patch(
            "app.api.segmentation.StorageService.read_file_bytes",
            new_callable=AsyncMock,
            return_value=b"image",
        ),
        patch(
            "app.api.segmentation.StorageService.save_file_bytes",
            new_callable=AsyncMock,
        ),
    ):
        from app.api.selection import get_selection_service

        app.dependency_overrides[get_selection_service] = lambda: selection
        try:
            transport = httpx.ASGITransport(app=cast("Any", app))
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                response = await client.post(
                    f"/api/sessions/{session_id}/segment-point",
                    json={"layer_id": "l1", "x": 32, "y": 32},
                )
            assert response.status_code == status.HTTP_200_OK
        finally:
            app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_late_result_after_cancellation_is_discarded() -> None:
    """A worker attempt for a cancelled run never executes the tool."""
    run = ToolRun(
        id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        tool_name="generate_image",
        input_params={},
        status="cancelled",
        progress=40,
    )
    db = AsyncMock()
    query_result = MagicMock()
    query_result.scalar_one_or_none.return_value = run
    db.execute.return_value = query_result
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = db
    provider = AsyncMock()

    result = await execute_tool_job(
        {
            "redis": AsyncMock(),
            "db_session_factory": factory,
            "vision_provider": provider,
        },
        str(run.session_id),
        str(run.id),
        "generate_image",
        {},
    )

    assert result == {"status": "cancelled", "executed": False}
    provider.run_task.assert_not_awaited()


@pytest.mark.asyncio
async def test_revision_conflict_keeps_produced_asset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A conflicting run keeps its asset row and reports the produced id."""
    run_id, session_id = uuid.uuid4(), uuid.uuid4()
    run = ToolRun(
        id=run_id,
        session_id=session_id,
        tool_name="remove_background",
        input_params={},
        status="queued",
        progress=0,
    )
    edit_session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="conflict",
        candidate_asset_ids=[],
    )
    db = AsyncMock()
    query_result = MagicMock()
    query_result.scalar_one_or_none.return_value = run
    db.execute.return_value = query_result
    db.get.return_value = edit_session
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = db
    provider = AsyncMock()
    produced: list[uuid.UUID] = []

    async def conflicting(ctx: Any) -> None:
        asset = await _save_asset(ctx, b"png")
        produced.append(asset.id)
        await ctx.db.commit()
        raise RevisionConflictError(uuid.uuid4(), uuid.uuid4())

    monkeypatch.setitem(ASYNC_TOOL_HANDLERS, "remove_background", conflicting)
    monkeypatch.setattr(
        worker_module,
        "inspect_image_bytes",
        lambda _data: (SimpleNamespace(width=8, height=8, has_alpha=True), "hash"),
    )
    monkeypatch.setattr(
        worker_module.StorageService,
        "save_file_bytes",
        AsyncMock(),
    )

    with pytest.raises(RevisionConflictError):
        await execute_tool_job(
            {
                "redis": AsyncMock(),
                "db_session_factory": factory,
                "vision_provider": provider,
            },
            str(session_id),
            str(run_id),
            "remove_background",
            {},
        )

    assert run.status == "failed"
    assert run.error_code == ErrorCode.JOB_REVISION_CONFLICT
    assert produced
    assert run.error_params is not None
    assert run.error_params["produced_asset_ids"] == [
        str(asset_id) for asset_id in produced
    ]
    added = [call.args[0] for call in db.add.call_args_list]
    assert any(isinstance(item, Asset) and item.id in produced for item in added)
    assert not any(isinstance(item, Revision) for item in added)
    provider.run_task.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name", ["generate_image", "outpaint_and_upscale"])
async def test_worker_deadline_fails_run_without_retry(
    monkeypatch: pytest.MonkeyPatch, tool_name: str
) -> None:
    """A tool exceeding its deadline becomes failed with job.timeout."""
    run_id, session_id = uuid.uuid4(), uuid.uuid4()
    run = ToolRun(
        id=run_id,
        session_id=session_id,
        tool_name=tool_name,
        input_params={},
        status="queued",
        progress=0,
    )
    edit_session = EditSession(
        id=session_id, user_id=uuid.uuid4(), title="s", candidate_asset_ids=[]
    )
    db = AsyncMock()
    query_result = MagicMock()
    query_result.scalar_one_or_none.return_value = run
    db.execute.return_value = query_result
    db.get.return_value = edit_session
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = db
    provider = AsyncMock()

    async def hang(_ctx: Any) -> None:
        await asyncio.sleep(1.0)

    monkeypatch.setitem(ASYNC_TOOL_HANDLERS, tool_name, hang)
    monkeypatch.setitem(TOOL_DEADLINE_SECONDS, tool_name, 0.01)

    with pytest.raises(TimeoutError):
        await execute_tool_job(
            {
                "redis": AsyncMock(),
                "db_session_factory": factory,
                "vision_provider": provider,
            },
            str(session_id),
            str(run_id),
            tool_name,
            {},
        )

    assert run.status == "failed"
    assert run.error_code == ErrorCode.JOB_TIMEOUT
    assert run.error_params == {
        "task": tool_name,
        "deadline_seconds": 0.01,
    }
    provider.run_task.assert_not_awaited()


@pytest.mark.asyncio
async def test_arq_pool_lock_serializes_concurrent_initialization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent cold-start calls to get_arq_pool create only one pool."""
    import app.services.queue_svc as queue_svc_module

    created: list[Any] = []

    async def fake_create_pool(_settings: Any) -> Any:
        await asyncio.sleep(0.02)
        pool = AsyncMock()
        created.append(pool)
        return pool

    monkeypatch.setattr(queue_svc_module, "_arq_pool", None)
    monkeypatch.setattr(queue_svc_module.arq, "create_pool", fake_create_pool)

    pools = await asyncio.gather(*(queue_svc_module.get_arq_pool() for _ in range(10)))
    assert len(created) == 1
    assert all(p is created[0] for p in pools)
    monkeypatch.setattr(queue_svc_module, "_arq_pool", None)


@pytest.mark.asyncio
async def test_queue_service_routes_four_queues_and_aborts_multi_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """QueueService routes jobs across the 4 ARQ queues and aborts across queues."""
    import app.services.queue_svc as queue_svc_module

    pool = AsyncMock()
    pool.enqueue_job.side_effect = lambda *_a, **kw: SimpleNamespace(
        job_id=kw["_job_id"]
    )
    monkeypatch.setattr(queue_svc_module, "get_arq_pool", AsyncMock(return_value=pool))

    session_id = uuid.uuid4()
    run_cloud = uuid.uuid4()
    run_cv = uuid.uuid4()
    plan_id = uuid.uuid4()
    batch_id = uuid.uuid4()
    export_id = uuid.uuid4()
    user_id = uuid.uuid4()
    rev_id = uuid.uuid4()

    await queue_svc_module.QueueService.enqueue_tool_job(
        session_id, run_cloud, "generate_image", {}
    )
    await queue_svc_module.QueueService.enqueue_tool_job(
        session_id, run_cv, "remove_background", {}
    )
    await queue_svc_module.QueueService.enqueue_verify_job(session_id, plan_id)
    await queue_svc_module.QueueService.enqueue_batch_job(batch_id)
    await queue_svc_module.QueueService.enqueue_export_composite_job(
        export_id, user_id, session_id, rev_id, {"format": "png"}
    )
    await queue_svc_module.QueueService.enqueue_export_batch_zip_job(
        export_id, user_id, session_id, {"format": "png"}
    )

    queued_names = [
        call.kwargs["_queue_name"] for call in pool.enqueue_job.call_args_list
    ]
    assert queued_names == [
        queue_svc_module.QUEUE_IO_CLOUD,
        queue_svc_module.QUEUE_LOCAL_CV,
        queue_svc_module.QUEUE_CONTROL,
        queue_svc_module.QUEUE_BATCH_ITEM,
        queue_svc_module.QUEUE_IO_CLOUD,
        queue_svc_module.QUEUE_LOCAL_CV,
    ]

    attempted_queues: list[str] = []

    class _FakeJob:
        def __init__(self, _job_id: str, _pool: Any, *, _queue_name: str = "") -> None:
            self._queue_name = _queue_name

        async def abort(self, *, timeout: float = 0.1) -> bool:
            _ = timeout
            attempted_queues.append(self._queue_name)
            return self._queue_name == queue_svc_module.QUEUE_LOCAL_CV

    monkeypatch.setattr(queue_svc_module, "Job", _FakeJob)
    assert await queue_svc_module.QueueService.abort_tool_job(run_cv) is True
    assert attempted_queues == [
        queue_svc_module.QUEUE_IO_CLOUD,
        queue_svc_module.QUEUE_LOCAL_CV,
    ]


@pytest.mark.asyncio
async def test_dual_redis_pool_bounds_and_publish_sse_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Queue/Cache Redis use distinct URLs/bounds; publish writes Stream + PUBLISH."""
    import app.services.queue_svc as queue_svc_module

    captured_calls: list[tuple[str, dict[str, Any]]] = []

    def fake_from_url(url: str, **kwargs: Any) -> Any:
        captured_calls.append((url, kwargs))
        return SimpleNamespace(url=url, kwargs=kwargs, close=AsyncMock())

    monkeypatch.setattr(queue_svc_module, "_redis_client", None)
    monkeypatch.setattr(queue_svc_module, "_cache_redis_client", None)
    monkeypatch.setattr(queue_svc_module, "_cache_binary_redis_client", None)
    monkeypatch.setattr(queue_svc_module.aioredis, "from_url", fake_from_url)
    monkeypatch.setattr(settings, "redis_url", "redis://queue-host:6379/0")
    monkeypatch.setattr(settings, "cache_redis_url", "redis://cache-host:6379/0")

    q_client = queue_svc_module.get_redis_client()
    c_client = queue_svc_module.get_cache_redis_client()
    b_client = queue_svc_module.get_cache_redis_client(decode_responses=False)

    assert q_client is not c_client
    assert c_client is not b_client
    assert captured_calls[0][0] == "redis://queue-host:6379/0"
    assert captured_calls[1][0] == "redis://cache-host:6379/0"
    assert captured_calls[2][0] == "redis://cache-host:6379/0"
    assert captured_calls[0][1]["max_connections"] == 200
    assert captured_calls[0][1]["socket_timeout"] == pytest.approx(5.0)
    assert captured_calls[0][1]["health_check_interval"] == 30
    assert captured_calls[2][1]["decode_responses"] is False

    fake_redis = AsyncMock()
    fake_redis.xadd.return_value = "1700000000000-0"
    event_id = await queue_svc_module.publish_sse_event(
        "session:abc:events",
        {"event_type": "progress", "progress": 50},
        redis_client=fake_redis,
        replay_window_seconds=120,
    )
    assert event_id == "1700000000000-0"
    fake_redis.xadd.assert_awaited_once()
    fake_redis.expire.assert_awaited_once_with("sse:stream:session:abc:events", 120)
    fake_redis.publish.assert_awaited_once()
    published_channel, published_raw = fake_redis.publish.call_args.args
    assert published_channel == "session:abc:events"
    assert json.loads(published_raw)["id"] == "1700000000000-0"

    await queue_svc_module.close_queue_connections()


@pytest.mark.asyncio
async def test_lifespan_initializes_wave1_hooks_and_drains_sse_before_disposal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Lifespan runs startup hooks and sets shutdown_event before disposing pools."""
    import contextlib

    import app.main as main_module

    events: list[str] = []

    def fake_pyvips() -> None:
        events.append("pyvips")

    async def fake_storage_startup() -> None:
        await asyncio.sleep(0)
        events.append("storage.startup")

    async def fake_storage_shutdown() -> None:
        await asyncio.sleep(0)
        events.append("storage.shutdown")

    async def fake_llm_startup() -> None:
        await asyncio.sleep(0)
        events.append("llm.startup")

    async def fake_llm_shutdown() -> None:
        await asyncio.sleep(0)
        events.append("llm.shutdown")

    async def fake_close_queue() -> None:
        await asyncio.sleep(0)
        events.append("queue.close")

    async def fake_engine_dispose() -> None:
        await asyncio.sleep(0)
        events.append("engine.dispose")

    class _FakeMux:
        def __init__(self) -> None:
            self.bound_event: asyncio.Event | None = None

        def bind_shutdown_event(self, ev: asyncio.Event) -> None:
            self.bound_event = ev

        async def start(self) -> None:
            await asyncio.sleep(0)
            events.append("mux.start")

        async def stop(self) -> None:
            await asyncio.sleep(0)
            assert self.bound_event is not None
            assert self.bound_event.is_set()
            events.append("mux.stop")

    @contextlib.asynccontextmanager
    async def fake_mcp_run() -> AsyncGenerator[None]:
        events.append("mcp.enter")
        try:
            yield
        finally:
            events.append("mcp.exit")

    fake_mux = _FakeMux()
    monkeypatch.setattr(main_module, "configure_pyvips_runtime", fake_pyvips)
    monkeypatch.setattr(main_module.storage_service, "startup", fake_storage_startup)
    monkeypatch.setattr(main_module.storage_service, "shutdown", fake_storage_shutdown)
    monkeypatch.setattr(main_module.llm_factory, "startup", fake_llm_startup)
    monkeypatch.setattr(main_module.llm_factory, "shutdown", fake_llm_shutdown)
    monkeypatch.setattr(main_module, "get_sse_multiplexer", lambda: fake_mux)
    monkeypatch.setattr(main_module, "close_queue_connections", fake_close_queue)
    monkeypatch.setattr(
        main_module, "engine", SimpleNamespace(dispose=fake_engine_dispose)
    )
    monkeypatch.setattr(main_module.mcp_session_manager, "run", fake_mcp_run)

    test_app = SimpleNamespace(state=SimpleNamespace())
    async with main_module.lifespan(cast("Any", test_app)):
        assert isinstance(test_app.state.shutdown_event, asyncio.Event)
        assert not test_app.state.shutdown_event.is_set()
        assert test_app.state.sse_multiplexer is fake_mux

    assert test_app.state.shutdown_event.is_set()
    assert events == [
        "pyvips",
        "storage.startup",
        "llm.startup",
        "mux.start",
        "mcp.enter",
        "mcp.exit",
        "mux.stop",
        "llm.shutdown",
        "storage.shutdown",
        "queue.close",
        "engine.dispose",
    ]
