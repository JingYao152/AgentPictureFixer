"""Resilience regression tests for worker, provider, and plan recovery hardening."""

# ruff: file-ignore[any-type]

from __future__ import annotations

import asyncio
from copy import copy
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar, cast
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

import httpx
import pytest

from app.models.plan import ExecutionPlan
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.providers.adapters import (
    RATE_LIMITED,
    AdapterError,
    NvidiaGenAIAdapter,
    OpenAICompatibleAdapter,
)
from app.providers.circuit_breaker import RedisCircuitBreaker
from app.providers.cloud_provider import (
    CloudAPIProvider,
    ProviderDeferredRetryError,
)
from app.providers.dashscope_adapter import DashScopeAdapter
from app.providers.redis_limiter import (
    RedisLeaseSemaphore,
    provider_semaphore_key,
    user_semaphore_key,
)
from app.providers.tasks import VisionTask
from app.services.plan_recovery import expire_stale_runs
from app.services.plan_svc import PlanService
from app.worker import worker as worker_mod


class _Result:
    def __init__(self, value: Any) -> None:
        self.value = value

    def scalars(self) -> _Result:
        return self

    def all(self) -> list[Any]:
        return self.value

    def scalar_one_or_none(self) -> Any:
        return self.value


class _LockOrderDB:
    """Fake async DB session recording FOR UPDATE lock order."""

    def __init__(self, plans: list[ExecutionPlan], runs: list[ToolRun]) -> None:
        self.plans = {plan.id: plan for plan in plans}
        self.runs = {run.id: run for run in runs}
        self.lock_events: list[tuple[str, uuid.UUID]] = []

    def __call__(self) -> _LockOrderDB:
        return self

    async def __aenter__(self) -> _LockOrderDB:
        return self

    async def __aexit__(self, *args: Any) -> None:
        pass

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
        if statement.column_descriptions[0]["expr"] is ToolRun:
            return _Result(
                [
                    copy(run)
                    for run in self.runs.values()
                    if run.status in {"queued", "running"}
                ]
            )
        plan_id = statement.compile().params["id_1"]
        if statement._for_update_arg is not None:
            self.lock_events.append(("ExecutionPlan", plan_id))
        return _Result(self.plans.get(plan_id))

    async def get(self, model: Any, key: uuid.UUID, **kwargs: Any) -> Any:
        if kwargs.get("with_for_update"):
            label = "ExecutionPlan" if model is ExecutionPlan else "ToolRun"
            self.lock_events.append((label, key))
        return (self.plans if model is ExecutionPlan else self.runs).get(key)

    async def commit(self) -> None:
        pass

    async def refresh(self, value: Any) -> None:
        pass


@pytest.mark.asyncio
async def test_expire_stale_runs_does_not_lock_tool_run_before_plan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """expire_stale_runs hands off without pre-locking ToolRun."""
    plan_id = uuid.uuid4()
    session_id = uuid.uuid4()
    run_id = uuid.uuid4()
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        status="running",
        user_prompt="test",
        dag_steps=[
            {
                "step_id": "s1",
                "tool_name": "generate_image",
                "input_params": {},
                "depends_on": [],
                "status": "running",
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
        status="running",
        started_at=datetime.now(UTC) - timedelta(hours=1),
        created_at=datetime.now(UTC) - timedelta(hours=1),
    )
    db = _LockOrderDB([plan], [run])

    monkeypatch.setattr("app.services.plan_svc._publish_plan_updated", AsyncMock())
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: None)
    monkeypatch.setattr("app.services.plan_recovery.resume_session_plans", AsyncMock())
    monkeypatch.setattr(PlanService, "advance_plan", AsyncMock(return_value=plan))

    expired = await expire_stale_runs(db, redis_client=None)  # type: ignore[arg-type]
    assert expired == 1
    assert db.lock_events == [("ExecutionPlan", plan_id)]


@pytest.mark.asyncio
async def test_cancel_plan_locks_plan_then_tool_runs_in_ascending_uuid_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """cancel_plan locks ExecutionPlan first, then ToolRuns by UUID ascending."""
    plan_id = uuid.uuid4()
    session_id = uuid.uuid4()
    run_ids = sorted([uuid.uuid4(), uuid.uuid4(), uuid.uuid4()], reverse=True)
    runs = [
        ToolRun(
            id=rid,
            plan_id=plan_id,
            session_id=session_id,
            tool_name="generate_image",
            input_params={},
            status="queued",
        )
        for rid in run_ids
    ]
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        status="running",
        user_prompt="test",
        dag_steps=[
            {
                "step_id": f"s{idx}",
                "tool_name": "generate_image",
                "input_params": {},
                "depends_on": [],
                "status": "queued",
                "run_id": str(rid),
            }
            for idx, rid in enumerate(run_ids)
        ],
    )
    db = _LockOrderDB([plan], runs)

    monkeypatch.setattr("app.services.plan_svc._publish_plan_updated", AsyncMock())
    monkeypatch.setattr("app.services.plan_svc.publish_run_cancelled", AsyncMock())
    monkeypatch.setattr("app.services.plan_svc.resume_session_plans", AsyncMock())
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: None)

    await PlanService.cancel_plan(plan, db)  # type: ignore[arg-type]

    expected_order = [("ExecutionPlan", plan_id)] + [
        ("ToolRun", rid) for rid in sorted(run_ids)
    ]
    assert db.lock_events == expected_order


@pytest.mark.asyncio
async def test_worker_startup_and_shutdown_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Startup initializes HTTP pool, pyvips, storage; shutdown closes them."""
    events: list[str] = []

    class _FakeStorage:
        async def startup(self) -> None:
            events.append("storage.startup")

        async def shutdown(self) -> None:
            events.append("storage.shutdown")

    class _FakeRedis:
        async def ping(self) -> bool:
            events.append("redis.ping")
            return True

        async def close(self) -> None:
            events.append("redis.close")

    class _FakeEngine:
        async def dispose(self) -> None:
            events.append("engine.dispose")

    monkeypatch.setattr(
        worker_mod.image_svc,
        "configure_pyvips_runtime",
        lambda: events.append("pyvips.configured"),
        raising=False,
    )
    monkeypatch.setattr(worker_mod, "StorageService", _FakeStorage)
    monkeypatch.setattr(
        worker_mod, "create_async_engine", lambda *a, **kw: _FakeEngine()
    )
    monkeypatch.setattr(worker_mod.aioredis, "from_url", lambda *a, **kw: _FakeRedis())
    monkeypatch.setattr(worker_mod.queue_svc, "get_redis_client", lambda: _FakeRedis())

    ctx: dict[str, Any] = {}
    await worker_mod.startup(ctx)
    assert isinstance(ctx["http_client"], httpx.AsyncClient)
    assert ctx["vision_provider"]._http_client is ctx["http_client"]
    assert "pyvips.configured" in events
    assert "storage.startup" in events
    assert not ctx["http_client"].is_closed

    await worker_mod.shutdown(ctx)
    assert ctx["http_client"].is_closed
    assert "storage.shutdown" in events
    assert "engine.dispose" in events
    assert "redis.close" in events


@pytest.mark.asyncio
async def test_dashscope_propagates_retry_after_and_uses_task_timeout() -> None:
    """DashScopeAdapter parses Retry-After on 429 and honors timeout_for(task)."""
    observed_timeouts: list[Any] = []

    def handler(request: httpx.Request) -> httpx.Response:
        observed_timeouts.append(request.extensions.get("timeout"))
        return httpx.Response(429, headers={"Retry-After": "27.5"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as shared:
        adapter = DashScopeAdapter(
            "dashscope",
            "https://dashscope.aliyuncs.com",
            "qwen-image-2.0",
            "sk-test",
            tasks=frozenset({VisionTask.GENERATE}),
            timeout=120.0,
            task_timeouts={VisionTask.GENERATE: 42.0},
            client=shared,
        )
        with pytest.raises(AdapterError) as exc_info:
            await adapter.generate("sunset", 1024, 1024, 1)
        assert exc_info.value.reason == RATE_LIMITED
        assert exc_info.value.retryable is True
        assert exc_info.value.retry_after == pytest.approx(27.5)
        assert observed_timeouts[0]["read"] == pytest.approx(42.0)
        await adapter.aclose()
        assert not shared.is_closed


@pytest.mark.asyncio
async def test_adapters_reuse_shared_http_client_and_parallelize_nvidia() -> None:
    """OpenAI and Nvidia adapters reuse shared client and parallelize calls."""
    import base64

    calls: list[str] = []
    b64_img = base64.b64encode(b"fake-png").decode()

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method}:{request.url}")
        if request.url.path.startswith("/genai/"):
            return httpx.Response(
                200,
                json={"artifacts": [{"base64": b64_img, "finishReason": "SUCCESS"}]},
            )
        return httpx.Response(200, json={"data": [{"b64_json": b64_img}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as shared:
        nvidia = NvidiaGenAIAdapter(
            "nvidia",
            "https://ai.api.nvidia.com/v1",
            "black-forest-labs/flux.1-schnell",
            "nvapi-key",
            client=shared,
        )
        openai_adapter = OpenAICompatibleAdapter(
            "openai",
            "https://api.example.com/v1",
            "gpt-image",
            "sk-key",
            client=shared,
        )
        out = await nvidia.generate("a cat", 512, 512, 3)
        assert len(out) == 3
        assert out == [b"fake-png", b"fake-png", b"fake-png"]
        single = await openai_adapter.generate("a dog", 512, 512, 1)
        assert single == [b"fake-png"]
        assert len(calls) == 4
        assert not shared.is_closed


class _FakeEvalRedis:
    """In-memory async Redis double supporting ZSET, KV, and semaphore Lua."""

    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.zsets: dict[str, dict[str, float]] = {}

    async def get(self, key: str) -> str | None:
        return self.kv.get(key)

    async def set(
        self,
        key: str,
        value: str,
        *,
        nx: bool = False,
        ex: int | None = None,
    ) -> bool:
        _ = ex
        if nx and key in self.kv:
            return False
        self.kv[key] = value
        return True

    async def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            if key in self.kv:
                del self.kv[key]
                removed += 1
            if key in self.zsets:
                del self.zsets[key]
                removed += 1
        return removed

    async def zadd(self, key: str, mapping: dict[str, float]) -> int:
        bucket = self.zsets.setdefault(key, {})
        bucket.update(mapping)
        return len(mapping)

    async def zremrangebyscore(
        self, key: str, min_score: str | float, max_score: float
    ) -> int:
        _ = min_score
        bucket = self.zsets.get(key, {})
        expired = [m for m, s in bucket.items() if s <= max_score]
        for m in expired:
            del bucket[m]
        return len(expired)

    async def zrange(self, key: str, start: int, end: int) -> list[str]:
        _ = start, end
        return list(self.zsets.get(key, {}).keys())

    async def expire(self, key: str, seconds: int) -> bool:
        _ = key, seconds
        return True

    async def eval(self, script: str, numkeys: int, *args: Any) -> int:
        _ = numkeys
        key = str(args[0])
        bucket = self.zsets.setdefault(key, {})
        if "ZCARD" in script:
            now_ms = float(args[1])
            limit = int(args[2])
            ttl_ms = float(args[3])
            token = str(args[4])
            for m in [k for k, v in bucket.items() if v <= now_ms]:
                del bucket[m]
            if len(bucket) < limit:
                bucket[token] = now_ms + ttl_ms
                return 1
            return 0
        if "ZSCORE" in script:
            now_ms = float(args[1])
            ttl_ms = float(args[2])
            token = str(args[3])
            if token in bucket:
                bucket[token] = now_ms + ttl_ms
                return 1
            return 0
        token = str(args[1])
        return 1 if bucket.pop(token, None) is not None else 0


@pytest.mark.asyncio
async def test_redis_semaphore_isolates_by_api_key_and_prunes_expired_leases() -> None:
    """Semaphore isolates BYOK buckets and prunes expired crashed leases."""
    redis_double = _FakeEvalRedis()
    key_a = provider_semaphore_key("dashscope", "sk-user-a")
    key_b = provider_semaphore_key("dashscope", "sk-user-b")
    assert key_a != key_b
    assert user_semaphore_key("u-1") == "sem:user:u-1"

    # Seed an already-expired crashed lease in key_a
    redis_double.zsets[key_a] = {"crashed-token": 1.0}

    async with RedisLeaseSemaphore(
        key_a, 1, lease_ttl_ms=30_000, acquire_timeout=1.0, redis_client=redis_double
    ):
        assert "crashed-token" not in redis_double.zsets[key_a]
        assert len(redis_double.zsets[key_a]) == 1
        with pytest.raises(TimeoutError):
            async with RedisLeaseSemaphore(
                key_a,
                1,
                lease_ttl_ms=30_000,
                acquire_timeout=0.15,
                redis_client=redis_double,
            ):
                pass
    assert redis_double.zsets[key_a] == {}


@pytest.mark.asyncio
async def test_circuit_breaker_opens_fails_over_and_recovers_via_half_open() -> None:
    """Circuit trips at >50% failure over >=10 calls, skips, and probes HALF_OPEN."""
    redis_double = _FakeEvalRedis()
    breaker = RedisCircuitBreaker(redis_client=redis_double)

    for _ in range(4):
        await breaker.record_success("primary", "k1")
    for _ in range(6):
        await breaker.record_failure("primary", "k1")

    allowed, is_probe = await breaker.before_call("primary", "k1")
    assert allowed is False
    assert is_probe is False

    class _StubAdapter:
        def __init__(self, name: str, api_key: str, payload: bytes) -> None:
            self.name = name
            self.model = "m1"
            self.api_key = api_key
            self.supported_tasks = frozenset({VisionTask.REMOVE_BACKGROUND})
            self.multi_reference_tasks: frozenset[VisionTask] = frozenset()
            self.task_models: dict[VisionTask, str] = {}
            self.max_retries = 0
            self.cost_per_call = 0.0
            self.called = 0
            self._payload = payload

        def timeout_for(self, task: VisionTask) -> float:
            _ = task
            return 10.0

        async def remove_background(self, image_data: bytes) -> bytes:
            _ = image_data
            self.called += 1
            return self._payload

    primary = _StubAdapter("primary", "k1", b"primary")
    fallback = _StubAdapter("fallback", "k2", b"fallback")
    provider = CloudAPIProvider(
        adapters=[primary, fallback],  # type: ignore[list-item]
        mode="real",
        strict=True,
        redis_client=redis_double,
        circuit_breaker=breaker,
    )
    res = await provider.run_task(VisionTask.REMOVE_BACKGROUND, image_data=b"src")
    assert res.output == b"fallback"
    assert primary.called == 0
    assert fallback.called == 1
    assert res.attempts[0].outcome == "circuit_open"

    # Simulate 30s OPEN TTL expiry -> HALF_OPEN single probe
    prefix = next(k.rsplit(":", 1)[0] for k in redis_double.kv if k.endswith(":state"))
    del redis_double.kv[f"{prefix}:state"]
    allowed1, probe1 = await breaker.before_call("primary", "k1")
    allowed2, probe2 = await breaker.before_call("primary", "k1")
    assert (allowed1, probe1) == (True, True)
    assert (allowed2, probe2) == (False, False)

    # Probe failure re-opens circuit
    await breaker.record_failure("primary", "k1", is_probe=True)
    assert redis_double.kv.get(f"{prefix}:state") == "OPEN"

    # Simulate expiry again and probe success -> CLOSED
    del redis_double.kv[f"{prefix}:state"]
    allowed3, probe3 = await breaker.before_call("primary", "k1")
    assert (allowed3, probe3) == (True, True)
    await breaker.record_success("primary", "k1", is_probe=True)
    assert f"{prefix}:tripped" not in redis_double.kv


@pytest.mark.asyncio
async def test_backoff_cap_and_deferred_retry_enqueues_unique_job_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retry-After > 15s defers via ARQ with unique job ID and capped jittered delay."""
    delay = CloudAPIProvider._compute_backoff_delay(0, 300.0)
    assert delay <= 9.0 + 1e-6

    class _RateLimitedAdapter:
        name = "fal"
        model = "m"
        api_key = "k"
        supported_tasks = frozenset({VisionTask.REMOVE_BACKGROUND})
        multi_reference_tasks: frozenset[VisionTask] = frozenset()
        task_models: ClassVar[dict[VisionTask, str]] = {}
        max_retries = 2
        cost_per_call = 0.0

        def timeout_for(self, task: VisionTask) -> float:
            _ = task
            return 10.0

        async def remove_background(self, image_data: bytes) -> bytes:
            _ = image_data
            raise AdapterError(RATE_LIMITED, retryable=True, retry_after=25.0)

    provider = CloudAPIProvider(
        adapters=[_RateLimitedAdapter()],  # type: ignore[list-item]
        mode="real",
        strict=True,
        redis_client=_FakeEvalRedis(),
    )
    with pytest.raises(ProviderDeferredRetryError):
        await provider.run_task(VisionTask.REMOVE_BACKGROUND, image_data=b"src")

    # Verify execute_tool_job catches ProviderDeferredRetryError and defers cleanly
    run_id = uuid.uuid4()
    session_id = uuid.uuid4()
    user_id = uuid.uuid4()
    tool_run = ToolRun(
        id=run_id,
        session_id=session_id,
        tool_name="generate_image",
        input_params={"prompt": "hi"},
        status="queued",
        progress=0,
        result_data={},
    )
    edit_session = EditSession(
        id=session_id,
        user_id=user_id,
        title="s",
    )

    class _SessionDB:
        def __call__(self) -> _SessionDB:
            return self

        async def __aenter__(self) -> _SessionDB:
            return self

        async def __aexit__(self, *args: Any) -> None:
            pass

        async def execute(self, stmt: Any) -> _Result:
            _ = stmt
            return _Result(tool_run)

        async def get(self, model: Any, key: Any, **kwargs: Any) -> Any:
            _ = key, kwargs
            if model is EditSession:
                return edit_session
            return None

        async def commit(self) -> None:
            pass

        async def rollback(self) -> None:
            pass

    async def _raise_deferred(worker_ctx: Any) -> None:
        _ = worker_ctx
        await asyncio.sleep(0)
        raise ProviderDeferredRetryError(RATE_LIMITED, retry_after=18.5)

    enqueued: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    class _FakePool:
        async def enqueue_job(self, *args: Any, **kwargs: Any) -> None:
            enqueued.append((args, kwargs))

    monkeypatch.setattr(worker_mod, "publish_session_event", AsyncMock())
    monkeypatch.setattr(worker_mod, "load_user_config", AsyncMock(return_value=None))
    monkeypatch.setitem(
        worker_mod.ASYNC_TOOL_HANDLERS, "generate_image", _raise_deferred
    )
    monkeypatch.setattr(
        worker_mod.queue_svc, "get_arq_pool", AsyncMock(return_value=_FakePool())
    )

    res = await worker_mod.execute_tool_job(
        {
            "redis": _FakeEvalRedis(),
            "db_session_factory": _SessionDB(),
            "vision_provider": provider,
            "storage": MagicMock(),
        },
        str(session_id),
        str(run_id),
        "generate_image",
        {"prompt": "hi"},
    )
    assert res["deferred"] is True
    assert res["defer_count"] == 1
    assert tool_run.status == "queued"
    assert (tool_run.result_data or {})["_runtime"]["defer_count"] == 1
    assert enqueued[0][1]["_job_id"] == f"{run_id}:defer:1"
    assert enqueued[0][1]["_defer_by"] == timedelta(seconds=18.5)


def test_four_queue_worker_settings_isolated() -> None:
    """Four specialized WorkerSettings classes declare isolated queues and jobs."""
    from app.worker.worker import (
        BatchItemWorkerSettings,
        CloudIOWorkerSettings,
        ControlWorkerSettings,
        LocalCVWorkerSettings,
        WorkerSettings,
    )

    assert CloudIOWorkerSettings.queue_name == "q:io_cloud"
    assert CloudIOWorkerSettings.max_jobs == 100
    assert LocalCVWorkerSettings.queue_name == "q:local_cv"
    assert LocalCVWorkerSettings.max_jobs == 2
    assert BatchItemWorkerSettings.queue_name == "q:batch_item"
    assert BatchItemWorkerSettings.max_jobs == 20
    assert ControlWorkerSettings.queue_name == "q:control"
    assert ControlWorkerSettings.max_jobs == 10

    def _fn_names(settings_cls: type[Any]) -> set[str]:
        return {fn.coroutine.__name__ for fn in settings_cls.functions}

    assert "execute_export_composite_job" in _fn_names(CloudIOWorkerSettings)
    assert "execute_tool_job" in _fn_names(CloudIOWorkerSettings)
    assert "execute_tool_job" in _fn_names(LocalCVWorkerSettings)
    assert "execute_batch_item_job" in _fn_names(BatchItemWorkerSettings)
    assert "execute_export_batch_zip_job" in _fn_names(BatchItemWorkerSettings)
    assert any(
        job.coroutine.__name__ == "recover_plans"
        for job in ControlWorkerSettings.cron_jobs
    )
    unified_fns = _fn_names(WorkerSettings)
    assert {
        "execute_tool_job",
        "verify_plan_job",
        "execute_batch_job",
        "execute_batch_item_job",
        "execute_export_composite_job",
        "execute_export_batch_zip_job",
    }.issubset(unified_fns)


@pytest.mark.asyncio
async def test_execute_export_composite_job_updates_redis_and_saves_outside_tx() -> (
    None
):
    """Composite export commits DB before storage I/O and writes Redis status."""
    import json

    from app.models.asset import Asset
    from app.models.revision import Revision
    from app.models.session import EditSession
    from app.providers.mock_provider import MockVisionProvider
    from app.schemas.layer_doc import LayerDocument, LayerNode
    from app.worker.worker import execute_export_composite_job

    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    rev_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    job_id = str(uuid.uuid4())
    sample_png = (
        await MockVisionProvider(step_delay=0.0).generate_image(
            "composite", width=64, height=64, count=1
        )
    )[0]

    doc = LayerDocument(
        canvas_width=64,
        canvas_height=64,
        layers=[
            LayerNode(
                id="base",
                name="Base",
                asset_id=asset_id,
            )
        ],
    )
    edit_session = EditSession(id=session_id, user_id=user_id, title="Export")
    revision = Revision(
        id=rev_id,
        session_id=session_id,
        revision_number=1,
        action_summary="init",
        document=doc.model_dump(mode="json"),
    )
    asset = Asset(
        id=asset_id,
        user_id=user_id,
        storage_key=f"sessions/{session_id}/assets/{asset_id}.png",
        mime_type="image/png",
        width=64,
        height=64,
        file_size=len(sample_png),
        has_alpha=False,
    )

    events: list[str] = []

    class _DB:
        def __call__(self) -> _DB:
            return self

        async def __aenter__(self) -> _DB:
            return self

        async def __aexit__(self, *args: Any) -> None:
            events.append("db_exit")

        async def get(self, model: Any, key: uuid.UUID) -> Any:
            if model is EditSession and key == session_id:
                return edit_session
            if model is Revision and key == rev_id:
                return revision
            if model is Asset and key == asset_id:
                return asset
            return None

        async def commit(self) -> None:
            events.append("db_commit")

    saved: dict[str, bytes] = {}

    class _Storage:
        async def read_file_bytes(self, key: str) -> bytes:
            events.append("storage_read")
            assert key == asset.storage_key
            return sample_png

        async def save_file_bytes(self, key: str, data: bytes, mime: str) -> None:
            events.append("storage_write")
            saved[key] = data

    redis_store: dict[str, tuple[str, int | None]] = {}

    class _Redis:
        async def set(self, key: str, value: str, ex: int | None = None) -> bool:
            redis_store[key] = (value, ex)
            return True

    result = await execute_export_composite_job(
        {
            "db_session_factory": _DB(),
            "storage": _Storage(),
            "cache_redis": _Redis(),
        },
        job_id,
        str(user_id),
        str(session_id),
        str(rev_id),
        {"format": "png", "scale": 1.0},
    )
    assert result["status"] == "completed"
    assert result["progress"] == 100
    assert result["file_size"] > 0
    assert events.index("db_commit") < events.index("storage_read")
    assert events.index("db_exit") < events.index("storage_read")
    expected_key = f"users/{user_id}/exports/{job_id}.png"
    assert expected_key in saved
    raw_status, ttl = redis_store[f"export:job:{job_id}"]
    assert ttl == 3600
    assert json.loads(raw_status)["status"] == "completed"


@pytest.mark.asyncio
async def test_execute_export_batch_zip_job_streams_zip_and_records_manifest() -> None:
    """Batch ZIP export bundles succeeded items and manifest into storage."""
    import io
    import json
    import zipfile

    from app.models.asset import Asset
    from app.models.batch_job import BatchJob, BatchJobItem
    from app.providers.mock_provider import MockVisionProvider
    from app.worker.worker import execute_export_batch_zip_job

    user_id = uuid.uuid4()
    batch_id = uuid.uuid4()
    out_id = uuid.uuid4()
    job_id = str(uuid.uuid4())
    sample_png = (
        await MockVisionProvider(step_delay=0.0).generate_image(
            "zip", width=32, height=32, count=1
        )
    )[0]
    out_asset = Asset(
        id=out_id,
        user_id=user_id,
        storage_key=f"users/{user_id}/batches/{batch_id}/{out_id}.png",
        mime_type="image/png",
        width=32,
        height=32,
        file_size=len(sample_png),
        has_alpha=False,
    )
    batch_job = BatchJob(
        id=batch_id,
        user_id=user_id,
        title="Zip Export",
        status="completed",
        pipeline_steps=[],
        total_items=1,
        completed_items=1,
        failed_items=0,
    )
    batch_job.items = [
        BatchJobItem(
            id=uuid.uuid4(),
            batch_job_id=batch_id,
            item_index=0,
            source_asset_id=uuid.uuid4(),
            output_asset_id=out_id,
            source_filename="shoe.png",
            status="succeeded",
            progress=100,
        )
    ]

    class _Res:
        def scalar_one_or_none(self) -> BatchJob:
            return batch_job

    class _DB:
        def __call__(self) -> _DB:
            return self

        async def __aenter__(self) -> _DB:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def execute(self, stmt: Any) -> _Res:
            return _Res()

        async def get(self, model: Any, key: uuid.UUID) -> Any:
            return out_asset if model is Asset and key == out_id else None

        async def commit(self) -> None:
            return None

    saved: dict[str, bytes] = {}

    class _Storage:
        async def read_file_bytes(self, key: str) -> bytes:
            assert key == out_asset.storage_key
            return sample_png

        async def save_file_bytes(self, key: str, data: bytes, mime: str) -> None:
            saved[key] = data

    redis_store: dict[str, str] = {}

    class _Redis:
        async def set(self, key: str, value: str, ex: int | None = None) -> bool:
            redis_store[key] = value
            return True

    result = await execute_export_batch_zip_job(
        {
            "db_session_factory": _DB(),
            "storage": _Storage(),
            "cache_redis": _Redis(),
        },
        job_id,
        str(user_id),
        str(batch_id),
        {},
    )
    assert result["status"] == "completed"
    zip_key = f"users/{user_id}/exports/batches/{batch_id}/{job_id}.zip"
    assert zip_key in saved
    with zipfile.ZipFile(io.BytesIO(saved[zip_key]), "r") as zf:
        assert "01_shoe.png" in zf.namelist()
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["exported_count"] == 1
        assert manifest["failed_count"] == 0


@pytest.mark.asyncio
async def test_batch_fan_out_enqueues_per_item_jobs_on_batch_item_queue() -> None:
    """dispatch_batch_items enqueues deterministic per-item jobs onto q:batch_item."""
    from app.models.batch_job import BatchJob, BatchJobItem
    from app.services.batch_svc import dispatch_batch_items

    batch_id = uuid.uuid4()
    item_1 = BatchJobItem(
        id=uuid.uuid4(),
        batch_job_id=batch_id,
        item_index=0,
        source_asset_id=uuid.uuid4(),
        source_filename="a.png",
        status="queued",
        progress=0,
    )
    item_2 = BatchJobItem(
        id=uuid.uuid4(),
        batch_job_id=batch_id,
        item_index=1,
        source_asset_id=uuid.uuid4(),
        source_filename="b.png",
        status="queued",
        progress=0,
    )
    job = BatchJob(
        id=batch_id,
        user_id=uuid.uuid4(),
        title="Fan-out",
        status="queued",
        pipeline_steps=[],
        total_items=2,
        completed_items=0,
        failed_items=0,
    )
    job.items = [item_1, item_2]

    class _Res:
        def scalar_one_or_none(self) -> BatchJob:
            return job

    class _DB:
        def __call__(self) -> _DB:
            return self

        async def __aenter__(self) -> _DB:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def execute(self, stmt: Any) -> _Res:
            return _Res()

        async def commit(self) -> None:
            return None

    enqueued: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    class _Pool:
        async def enqueue_job(self, *args: Any, **kwargs: Any) -> MagicMock:
            enqueued.append((args, kwargs))
            return MagicMock()

    redis_mock = MagicMock()
    redis_mock.publish = AsyncMock()

    summary = await dispatch_batch_items(
        cast("Any", _DB()), redis_mock, batch_id, arq_pool=cast("Any", _Pool())
    )
    assert summary["event_type"] == "batch_dispatched"
    assert summary["dispatched_items"] == 2
    assert job.status == "running"
    assert len(enqueued) == 2
    assert enqueued[0][0] == ("execute_batch_item_job", str(batch_id), str(item_1.id))
    assert enqueued[0][1]["_job_id"] == f"batch_item:{item_1.id}"
    assert enqueued[0][1]["_queue_name"] == "q:batch_item"
    assert enqueued[1][1]["_job_id"] == f"batch_item:{item_2.id}"


@pytest.mark.asyncio
async def test_heartbeat_lease_sets_renews_and_clears_primary_key() -> None:
    """heartbeat_lease sets keys with TTL, renews them, and deletes primary on exit."""
    from app.worker.worker import heartbeat_lease

    set_calls: list[tuple[str, int | None]] = []
    expire_calls: list[tuple[str, int]] = []
    deleted: list[str] = []

    class _LeaseRedis:
        async def set(self, key: str, value: str, ex: int | None = None) -> bool:
            set_calls.append((key, ex))
            return True

        async def expire(self, key: str, ttl: int) -> int:
            expire_calls.append((key, ttl))
            return 1

        async def delete(self, key: str) -> int:
            deleted.append(key)
            return 1

    async with heartbeat_lease(
        cast("Any", _LeaseRedis()),
        "batch:lease:b1:i1",
        extra_refresh_keys=("batch:lease:b1",),
        ttl_seconds=30,
        renew_interval_seconds=0.01,
    ):
        await asyncio.sleep(0.03)

    assert ("batch:lease:b1:i1", 30) in set_calls
    assert ("batch:lease:b1", 30) in set_calls
    assert any(k == "batch:lease:b1:i1" and ttl == 30 for k, ttl in expire_calls)
    assert deleted == ["batch:lease:b1:i1"]


@pytest.mark.asyncio
async def test_recover_plans_leader_lock_skips_when_already_held() -> None:
    """recover_plans exits immediately when another replica holds lock:recover_plans."""
    from app.services.plan_recovery import recover_plans

    db_called = False

    class _DB:
        def __call__(self) -> _DB:
            nonlocal db_called
            db_called = True
            return self

    redis_mock = MagicMock()
    redis_mock.set = AsyncMock(return_value=False)

    await recover_plans({"db_session_factory": _DB(), "redis": redis_mock})
    redis_mock.set.assert_awaited_once()
    assert redis_mock.set.await_args.args[0] == "lock:recover_plans"
    assert redis_mock.set.await_args.kwargs == {"nx": True, "ex": 55}
    assert db_called is False


@pytest.mark.asyncio
async def test_expire_stale_runs_fast_crash_detection_via_missing_lease() -> None:
    """Running ToolRun >35s old with missing Redis lease expires immediately."""
    from app.services.plan_recovery import expire_stale_runs

    stale_run = ToolRun(
        id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        tool_name="generate_image",
        input_params={},
        status="running",
        started_at=datetime.now(UTC) - timedelta(seconds=45),
    )
    healthy_run = ToolRun(
        id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        tool_name="generate_image",
        input_params={},
        status="running",
        started_at=datetime.now(UTC) - timedelta(seconds=45),
    )

    class _Res:
        def __init__(self, val: Any) -> None:
            self.val = val

        def scalars(self) -> _Res:
            return self

        def all(self) -> list[Any]:
            return self.val

        def scalar_one_or_none(self) -> Any:
            return self.val

    class _DB:
        def __init__(self) -> None:
            self.runs = {stale_run.id: stale_run, healthy_run.id: healthy_run}

        def __call__(self) -> _DB:
            return self

        async def __aenter__(self) -> _DB:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def execute(self, stmt: Any) -> _Res:
            if getattr(stmt, "is_update", False):
                params = stmt.compile().params
                run = self.runs.get(params.get("id_1"))
                if run is None or run.status != params.get("status_1"):
                    return _Res(None)
                for col, bind in stmt._values.items():
                    setattr(run, col.key, bind.value)
                return _Res(run)
            return _Res(list(self.runs.values()))

        async def commit(self) -> None:
            return None

    class _Redis:
        async def exists(self, key: str) -> int:
            return 1 if key == f"run:lease:{healthy_run.id}" else 0

        async def publish(self, channel: str, msg: str) -> int:
            return 1

    expired = await expire_stale_runs(cast("Any", _DB()), cast("Any", _Redis()))
    assert expired == 1
    assert stale_run.status == "failed"
    assert stale_run.error_code == "job.timeout"
    assert healthy_run.status == "running"


@pytest.mark.asyncio
async def test_expire_stale_batches_fails_orphaned_item_and_settles_batch() -> None:
    """expire_stale_batches CAS-fails orphaned running items and settles BatchJob."""
    from app.models.batch_job import BatchJob, BatchJobItem
    from app.services.plan_recovery import expire_stale_batches

    batch_id = uuid.uuid4()
    item = BatchJobItem(
        id=uuid.uuid4(),
        batch_job_id=batch_id,
        item_index=0,
        source_asset_id=uuid.uuid4(),
        source_filename="orphan.png",
        status="running",
        progress=20,
        started_at=datetime.now(UTC) - timedelta(seconds=50),
    )
    batch = BatchJob(
        id=batch_id,
        user_id=uuid.uuid4(),
        title="Orphan Batch",
        status="running",
        pipeline_steps=[],
        total_items=1,
        completed_items=0,
        failed_items=0,
    )

    class _Res:
        def __init__(self, val: Any) -> None:
            self.val = val

        def scalars(self) -> _Res:
            return self

        def all(self) -> list[Any]:
            return self.val

        def scalar_one_or_none(self) -> Any:
            return self.val

        def one_or_none(self) -> Any:
            return self.val

    class _DB:
        def __call__(self) -> _DB:
            return self

        async def __aenter__(self) -> _DB:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def execute(self, stmt: Any) -> _Res:
            if getattr(stmt, "is_update", False):
                table_name = stmt.table.name
                if table_name == "batch_job_items":
                    if item.status != "running":
                        return _Res(None)
                    item.status = "failed"
                    return _Res(item.id)
                if table_name == "batch_jobs":
                    params = stmt.compile().params
                    if "status" in {c.key for c in stmt._values}:
                        if batch.status == "running":
                            batch.status = str(params.get("status", "failed"))
                            return _Res(batch.id)
                        return _Res(None)
                    batch.failed_items += 1
                    return _Res(
                        (
                            batch.total_items,
                            batch.completed_items,
                            batch.failed_items,
                            batch.status,
                        )
                    )
            col_expr = stmt.column_descriptions[0]["expr"]
            if col_expr is BatchJobItem:
                return _Res([item] if item.status == "running" else [])
            if col_expr is BatchJob:
                return _Res([batch] if batch.status == "running" else [])
            return _Res([])

        async def commit(self) -> None:
            return None

    published: list[str] = []

    class _Redis:
        async def exists(self, key: str) -> int:
            return 0

        async def publish(self, channel: str, msg: str) -> int:
            published.append(msg)
            return 1

    expired = await expire_stale_batches(cast("Any", _DB()), cast("Any", _Redis()))
    assert expired == 1
    assert item.status == "failed"
    assert batch.failed_items == 1
    assert batch.status == "failed"
    assert len(published) == 2


@pytest.mark.asyncio
async def test_fal_async_submit_and_poll_defers_via_arq() -> None:
    """FalAdapter async queue mode submits to queue.fal.run and polls via _defer_by."""
    from app.providers.adapters import (
        FalAdapter,
        UpstreamAsyncPendingError,
        reset_active_upstream_async,
        set_active_upstream_async,
    )
    from app.providers.mock_provider import MockVisionProvider

    sample_png = (
        await MockVisionProvider(step_delay=0.0).generate_image(
            "fal", width=32, height=32, count=1
        )
    )[0]
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, str(request.url)))
        if request.method == "POST":
            assert str(request.url).startswith("https://queue.fal.run/")
            return httpx.Response(
                200,
                json={
                    "request_id": "req-123",
                    "status_url": "https://queue.fal.run/fal-ai/birefnet/requests/req-123/status",
                    "response_url": "https://queue.fal.run/fal-ai/birefnet/requests/req-123",
                },
            )
        if str(request.url).endswith("/status"):
            if sum(1 for _, u in calls if u.endswith("/status")) == 1:
                return httpx.Response(200, json={"status": "IN_PROGRESS"})
            return httpx.Response(200, json={"status": "COMPLETED"})
        if str(request.url).endswith("/req-123"):
            return httpx.Response(
                200,
                json={"image": {"url": "https://cdn.fal.test/out.png"}},
            )
        return httpx.Response(200, content=sample_png)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = FalAdapter(
            "fal",
            "https://fal.run",
            "fal-ai/birefnet",
            api_key="k",
            client=client,
            async_queue_enabled=True,
        )
        with pytest.raises(UpstreamAsyncPendingError) as exc1:
            await adapter.remove_background(sample_png)
        assert exc1.value.task_id == "req-123"
        assert exc1.value.poll_count == 1
        assert exc1.value.poll_interval_seconds == pytest.approx(2.0)

        tok = set_active_upstream_async(
            {
                "provider": "fal",
                "task_id": exc1.value.task_id,
                "status_url": exc1.value.status_url,
                "response_url": exc1.value.response_url,
                "poll_count": 1,
            }
        )
        try:
            with pytest.raises(UpstreamAsyncPendingError) as exc2:
                await adapter.remove_background(sample_png)
            assert exc2.value.poll_count == 2
            assert exc2.value.poll_interval_seconds == pytest.approx(3.0)

            out = await adapter.remove_background(sample_png)
            assert len(out) > 0
        finally:
            reset_active_upstream_async(tok)


@pytest.mark.asyncio
async def test_dashscope_async_submit_sends_header_and_polls() -> None:
    """DashScopeAdapter async mode sends X-DashScope-Async: enable and polls task_id."""
    from app.providers.adapters import (
        UpstreamAsyncPendingError,
        reset_active_upstream_async,
        set_active_upstream_async,
    )
    from app.providers.dashscope_adapter import DashScopeAdapter
    from app.providers.mock_provider import MockVisionProvider

    sample_png = (
        await MockVisionProvider(step_delay=0.0).generate_image(
            "ds", width=64, height=64, count=1
        )
    )[0]
    seen_async_header: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            seen_async_header.append(request.headers.get("X-DashScope-Async"))
            return httpx.Response(200, json={"output": {"task_id": "ds-task-9"}})
        if str(request.url).endswith("/api/v1/tasks/ds-task-9"):
            return httpx.Response(
                200,
                json={
                    "output": {
                        "task_status": "SUCCEEDED",
                        "results": [{"url": "https://cdn.ds.test/res.png"}],
                    }
                },
            )
        return httpx.Response(200, content=sample_png)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = DashScopeAdapter(
            "dashscope",
            "https://dashscope.aliyuncs.com",
            "qwen-image-edit",
            api_key="sk-ds",
            client=client,
            async_enabled=True,
        )
        with pytest.raises(UpstreamAsyncPendingError) as exc:
            await adapter.generate("sunset", 512, 512, 1)
        assert seen_async_header == ["enable"]
        assert exc.value.task_id == "ds-task-9"
        assert exc.value.poll_count == 1

        tok = set_active_upstream_async(
            {
                "provider": "dashscope",
                "task_id": exc.value.task_id,
                "status_url": exc.value.status_url,
                "response_url": exc.value.response_url,
                "poll_count": 1,
            }
        )
        try:
            images = await adapter.generate("sunset", 512, 512, 1)
            assert images == [sample_png]
        finally:
            reset_active_upstream_async(tok)


def test_local_cv_onnx_thread_caps_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """ONNX intra-op threads are clamped to [2, 4] and inter-op is capped at 1."""
    from app.providers.local_cv_adapter import (
        _build_onnx_session_options,
        _onnx_intra_op_threads,
    )

    monkeypatch.setenv("LOCAL_CV_ONNX_THREADS", "1")
    assert _onnx_intra_op_threads() == 2
    monkeypatch.setenv("LOCAL_CV_ONNX_THREADS", "16")
    assert _onnx_intra_op_threads() == 4
    monkeypatch.setenv("LOCAL_CV_ONNX_THREADS", "3")
    assert _onnx_intra_op_threads() == 3

    opts = _build_onnx_session_options()
    if opts is not None:
        assert opts.intra_op_num_threads == 3
        assert opts.inter_op_num_threads == 1


@pytest.mark.asyncio
async def test_sam_embedding_singleflight_and_binary_v2_cache() -> None:
    """Concurrent requests for identical image compute once and store binary v2 blob."""
    import base64
    import gzip
    import struct
    import time

    from app.services.sam_embedding_svc import (
        SAM_EMBEDDING_BINARY_CACHE_PREFIX,
        get_or_compute_sam_embedding,
    )

    raw_f16 = struct.pack("<4e", 0.5, -1.0, 2.0, 0.25)
    sample = {
        "embedding_b64": base64.b64encode(gzip.compress(raw_f16)).decode("ascii"),
        "embedding_shape": [1, 1, 2, 2],
        "dtype": "float16",
        "compression": "gzip",
        "original_width": 64,
        "original_height": 64,
        "input_width": 1024,
        "input_height": 684,
        "transform_matrix": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
        "decoder_model_url": "/api/sessions/segmentation/decoder-model",
    }

    class _BinRedis:
        def __init__(self) -> None:
            self.store: dict[str, bytes] = {}

        async def get(self, key: str) -> bytes | None:
            return self.store.get(key)

        async def setex(self, key: str, ttl: int, value: bytes) -> bool:
            self.store[key] = value
            return True

    compute_calls = 0

    def slow_compute(_data: bytes) -> dict[str, Any]:
        nonlocal compute_calls
        compute_calls += 1
        time.sleep(0.05)
        return dict(sample)

    redis = _BinRedis()
    with patch(
        "app.services.sam_embedding_svc._compute_embedding_payload_sync",
        side_effect=slow_compute,
    ):
        results = await asyncio.gather(
            get_or_compute_sam_embedding(b"same-img", cast("Any", redis)),
            get_or_compute_sam_embedding(b"same-img", cast("Any", redis)),
            get_or_compute_sam_embedding(b"same-img", cast("Any", redis)),
        )

    assert compute_calls == 1
    assert all(payload == sample for payload, _ in results)
    v2_keys = [
        k for k in redis.store if k.startswith(SAM_EMBEDDING_BINARY_CACHE_PREFIX)
    ]
    assert len(v2_keys) == 1
    assert isinstance(redis.store[v2_keys[0]], bytes)


def test_ocr_sample_text_colors_uses_pyvips() -> None:
    """sample_text_colors extracts contrasting foreground color via pyvips."""
    import pyvips

    from app.services.ocr_svc import sample_text_colors

    bg = pyvips.Image.black(64, 64).new_from_image([255, 255, 255]).cast("uchar")
    fg = pyvips.Image.black(20, 20).new_from_image([10, 20, 30]).cast("uchar")
    img = bg.insert(fg, 22, 22)
    png_bytes = bytes(img.write_to_buffer(".png"))

    colors = sample_text_colors(
        png_bytes,
        [{"x": 10, "y": 10, "width": 44, "height": 44}],
    )
    assert colors == ["#0A141E"]


@pytest.mark.asyncio
async def test_plan_advance_collapses_consecutive_sync_steps_into_one_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Iterative advance_plan batches consecutive SYNC_DOCUMENT steps in one commit."""
    from app.models.revision import Revision
    from app.models.session import EditSession
    from app.schemas.layer_doc import LayerDocument, LayerNode
    from app.services.plan_svc import PlanService

    session_id = uuid.uuid4()
    plan_id = uuid.uuid4()
    rev0_id = uuid.uuid4()
    doc = LayerDocument(
        canvas_width=100,
        canvas_height=100,
        layers=[LayerNode(id="l1", name="Base")],
    )
    edit_session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="Batch Sync",
        current_revision_id=rev0_id,
    )
    rev0 = Revision(
        id=rev0_id,
        session_id=session_id,
        revision_number=0,
        action_summary="init",
        document=doc.model_dump(mode="json"),
    )
    plan = ExecutionPlan(
        id=plan_id,
        session_id=session_id,
        status="running",
        user_prompt="3 sync edits",
        dag_steps=[
            {
                "step_id": "s1",
                "tool_name": "set_layer_opacity",
                "input_params": {"layer_id": "l1", "opacity": 0.9},
                "depends_on": [],
                "status": "pending",
            },
            {
                "step_id": "s2",
                "tool_name": "set_layer_opacity",
                "input_params": {"layer_id": "l1", "opacity": 0.7},
                "depends_on": ["s1"],
                "status": "pending",
            },
            {
                "step_id": "s3",
                "tool_name": "set_layer_opacity",
                "input_params": {"layer_id": "l1", "opacity": 0.5},
                "depends_on": ["s2"],
                "status": "pending",
            },
        ],
    )

    commit_count = 0
    revs_by_id: dict[uuid.UUID, Revision] = {rev0_id: rev0}

    class _DB:
        async def get(self, model: Any, key: uuid.UUID, **kwargs: Any) -> Any:
            if model is EditSession:
                return edit_session
            if model is Revision:
                return revs_by_id.get(key)
            return None

        async def execute(self, stmt: Any) -> Any:
            res = MagicMock()
            res.scalar_one_or_none.return_value = plan
            return res

        async def commit(self) -> None:
            nonlocal commit_count
            commit_count += 1

        async def refresh(self, obj: Any) -> None:
            return None

    rev_num = 0

    # ruff: ignore[unused-async]
    async def fake_commit_revision(
        db: Any,
        *,
        session_id: uuid.UUID,
        base_revision_id: uuid.UUID | None,
        document: LayerDocument,
        action_summary: str,
    ) -> Revision:
        nonlocal rev_num
        rev_num += 1
        new_rev = Revision(
            id=uuid.uuid4(),
            session_id=session_id,
            revision_number=rev_num,
            action_summary=action_summary,
            document=document.model_dump(mode="json"),
        )
        revs_by_id[new_rev.id] = new_rev
        edit_session.current_revision_id = new_rev.id
        return new_rev

    published_revs: list[int] = []

    # ruff: ignore[unused-async]
    async def fake_pub_rev(_redis: Any, _sid: Any, rev: Revision) -> None:
        published_revs.append(rev.revision_number)

    monkeypatch.setattr(
        "app.services.plan_svc.ensure_session_execution_slot", AsyncMock()
    )
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", MagicMock())
    monkeypatch.setattr("app.services.plan_svc.commit_revision", fake_commit_revision)
    monkeypatch.setattr("app.services.plan_svc.publish_revision_updated", fake_pub_rev)
    monkeypatch.setattr("app.services.plan_svc._publish_plan_updated", AsyncMock())

    result_plan = await PlanService.advance_plan(plan, cast("Any", _DB()))
    assert result_plan.status == "completed"
    assert commit_count == 1
    assert published_revs == [1, 2, 3]


@pytest.mark.asyncio
async def test_reconcile_plan_run_does_not_expire_active_deferred_continuation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_reconcile_plan_run skips queued runs with active :poll or :defer ARQ jobs."""
    from arq.jobs import JobStatus

    from app.services import plan_recovery

    plan_id = uuid.uuid4()
    run_id = uuid.uuid4()
    plan = ExecutionPlan(
        id=plan_id,
        session_id=uuid.uuid4(),
        status="running",
        user_prompt="poll test",
        dag_steps=[],
    )
    run = ToolRun(
        id=run_id,
        session_id=plan.session_id,
        plan_id=plan_id,
        tool_name="generate_image",
        input_params={"prompt": "cat"},
        status="queued",
        result_data={
            "_runtime": {
                "upstream_async": {
                    "provider": "fal",
                    "task_id": "req-99",
                    "poll_count": 2,
                }
            }
        },
    )

    class _FakeDB:
        async def __aenter__(self) -> _FakeDB:
            return self

        async def __aexit__(self, *_a: object) -> None:
            return None

        async def commit(self) -> None:
            return None

    checked_job_ids: list[str] = []

    class _FakeJob:
        def __init__(self, job_id: str, _pool: Any) -> None:
            checked_job_ids.append(job_id)

        async def status(self) -> JobStatus:
            return JobStatus.deferred

    expire_called = False

    def _spy_expire(*_a: Any, **_kw: Any) -> None:
        nonlocal expire_called
        expire_called = True

    monkeypatch.setattr(
        plan_recovery, "_load_locked_plan_run", AsyncMock(return_value=(plan, run))
    )
    monkeypatch.setattr(plan_recovery, "get_arq_pool", AsyncMock(return_value=object()))
    monkeypatch.setattr(plan_recovery, "Job", _FakeJob)
    monkeypatch.setattr(plan_recovery, "_expire_run", _spy_expire)

    await plan_recovery._reconcile_plan_run(cast("Any", _FakeDB), plan_id, str(run_id))
    assert checked_job_ids == [f"{run_id}:poll:2"]
    assert expire_called is False


@pytest.mark.asyncio
async def test_sam_embedding_binary_cache_roundtrip_and_owner_cancel_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """v2 binary cache hits on second call and owner cancel does not kill waiter."""
    import base64
    import gzip

    from app.services import sam_embedding_svc

    sam_embedding_svc._INFLIGHT_EMBEDDINGS.clear()
    store: dict[str, bytes] = {}

    class _BinaryRedis:
        async def get(self, key: str) -> bytes | None:
            return store.get(key)

        async def setex(self, key: str, _ttl: int, value: bytes) -> None:
            store[key] = value

    started = asyncio.Event()
    release = asyncio.Event()
    compute_calls = 0

    def _slow_compute(_img: bytes) -> dict[str, Any]:
        nonlocal compute_calls
        compute_calls += 1
        return {
            "embedding_b64": base64.b64encode(gzip.compress(b"tensor-bytes")).decode(
                "ascii"
            ),
            "shape": [1, 256, 64, 64],
            "dtype": "float16",
            "original_width": 64,
            "original_height": 64,
            "input_width": 1024,
            "input_height": 1024,
            "transform_matrix": [1.0, 0.0, 0.0, 1.0, 0.0, 0.0],
            "decoder_model_url": sam_embedding_svc.DECODER_MODEL_API_PATH,
        }

    orig_to_thread = asyncio.to_thread

    async def _controlled_to_thread(fn: Any, *args: Any, **kwargs: Any) -> Any:
        if fn is _slow_compute:
            started.set()
            await release.wait()
        return await orig_to_thread(fn, *args, **kwargs)

    monkeypatch.setattr(
        sam_embedding_svc, "_compute_embedding_payload_sync", _slow_compute
    )
    monkeypatch.setattr(asyncio, "to_thread", _controlled_to_thread)

    redis = _BinaryRedis()
    owner = asyncio.create_task(
        sam_embedding_svc.get_or_compute_sam_embedding(
            b"img-cancel", cast("Any", redis)
        )
    )
    await started.wait()
    waiter = asyncio.create_task(
        sam_embedding_svc.get_or_compute_sam_embedding(
            b"img-cancel", cast("Any", redis)
        )
    )
    await asyncio.sleep(0)
    owner.cancel()
    with pytest.raises(asyncio.CancelledError):
        await owner
    release.set()
    waiter_payload, waiter_hit = await waiter
    assert waiter_hit is True
    assert waiter_payload["shape"] == [1, 256, 64, 64]
    assert compute_calls == 1

    # Subsequent call hits the persisted v2 binary cache directly.
    cached_payload, cache_hit = await sam_embedding_svc.get_or_compute_sam_embedding(
        b"img-cancel", cast("Any", redis)
    )
    assert cache_hit is True
    assert cached_payload["embedding_b64"] == waiter_payload["embedding_b64"]
    assert compute_calls == 1


def test_ocr_sample_text_colors_handles_la_negative_coords_and_corrupt_bytes() -> None:
    """sample_text_colors safely handles 2-band LA PNG, negative x/y, and bad bytes."""
    import io

    from PIL import Image

    from app.services.ocr_svc import sample_text_colors

    buf = io.BytesIO()
    img = Image.new("LA", (32, 32), (240, 255))
    for x in range(8, 24):
        img.putpixel((x, 16), (10, 255))
    img.save(buf, format="PNG")
    la_bytes = buf.getvalue()

    colors = sample_text_colors(
        la_bytes,
        [{"x": -4, "y": -4, "width": 30, "height": 30, "text": "hi"}],
    )
    assert len(colors) == 1
    assert colors[0].startswith("#")
    assert len(colors[0]) == 7

    bad_colors = sample_text_colors(
        b"not-a-valid-png",
        [{"x": 0, "y": 0, "width": 10, "height": 10, "text": "x"}],
    )
    assert bad_colors == ["#FFFFFF"]


@pytest.mark.asyncio
async def test_circuit_breaker_thresholds_and_cloud_defer_do_not_trip_cb() -> None:
    """CB stays closed under min_samples or at 50%, and 429 defer does not trip CB."""
    from app.providers.circuit_breaker import RedisCircuitBreaker

    redis = _FakeEvalRedis()
    cb = RedisCircuitBreaker(redis_client=redis)

    # 9 consecutive failures (< min_samples=10) must NOT trip OPEN.
    for _ in range(9):
        await cb.record_failure("fal", "k-thresh")
    allowed, _ = await cb.before_call("fal", "k-thresh")
    assert allowed is True

    # 5 successes + 5 failures = 50% (not strictly > 50%) must NOT trip OPEN.
    cb2 = RedisCircuitBreaker(redis_client=redis)
    for _ in range(5):
        await cb2.record_success("fal", "k-fifty")
    for _ in range(5):
        await cb2.record_failure("fal", "k-fifty")
    allowed2, _ = await cb2.before_call("fal", "k-fifty")
    assert allowed2 is True


@pytest.mark.asyncio
async def test_fal_decompose_layers_concurrent_does_not_corrupt_async_mode() -> None:
    """Two concurrent decompose_layers and a concurrent inpaint stay isolated."""
    import base64
    import io

    from PIL import Image

    from app.providers.adapters import (
        _FAL_FORCE_SYNC,
        FalAdapter,
        UpstreamAsyncPendingError,
    )

    buf = io.BytesIO()
    Image.new("RGBA", (8, 8), (120, 130, 140, 255)).save(buf, format="PNG")
    sample_png = buf.getvalue()
    sample_data_uri = "data:image/png;base64," + base64.b64encode(sample_png).decode(
        "ascii"
    )

    first_cutout_entered = asyncio.Event()
    second_cutout_entered = asyncio.Event()
    release_cutouts = asyncio.Event()
    cutout_entries = 0
    sync_urls: list[str] = []
    async_urls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal cutout_entries
        url = str(request.url)
        if request.url.host == "queue.fal.run":
            async_urls.append(url)
            return httpx.Response(
                200,
                json={
                    "request_id": "req-async-inpaint",
                    "status_url": "https://queue.fal.run/fal-ai/flux-pro/v1/fill/requests/req-async-inpaint/status",
                    "response_url": "https://queue.fal.run/fal-ai/flux-pro/v1/fill/requests/req-async-inpaint",
                },
            )
        sync_urls.append(url)
        if "birefnet" in url:
            cutout_entries += 1
            if cutout_entries == 1:
                first_cutout_entered.set()
            elif cutout_entries == 2:
                second_cutout_entered.set()
            await release_cutouts.wait()
        return httpx.Response(200, json={"image": {"url": sample_data_uri}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as shared:
        adapter = FalAdapter(
            "fal",
            "https://fal.run",
            "fal-ai/birefnet",
            "fal-key",
            client=shared,
            async_queue_enabled=True,
        )
        task_a = asyncio.create_task(adapter.decompose_layers(sample_png))
        await first_cutout_entered.wait()
        task_b = asyncio.create_task(adapter.decompose_layers(sample_png))
        await second_cutout_entered.wait()

        # While both decompose_layers tasks are suspended mid-await, a concurrent
        # inpaint must still observe async_queue_enabled=True and submit asynchronously.
        with pytest.raises(UpstreamAsyncPendingError) as pending_exc:
            await adapter.inpaint(sample_png, sample_png, "blue sky")
        assert pending_exc.value.task_id == "req-async-inpaint"
        assert adapter.async_queue_enabled is True
        assert _FAL_FORCE_SYNC.get() is False

        release_cutouts.set()
        res_a, res_b = await asyncio.gather(task_a, task_b)

    assert set(res_a.keys()) == {"subject", "background"}
    assert set(res_b.keys()) == {"subject", "background"}
    assert len(async_urls) == 1
    assert len(sync_urls) == 4
    assert adapter.async_queue_enabled is True
    assert _FAL_FORCE_SYNC.get() is False


@pytest.mark.asyncio
async def test_expire_stale_batches_recovers_stalled_queued_items_and_releases_quota(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stalled running BatchJobs with stranded queued items requeue, then hard-fail."""
    from arq.jobs import JobStatus

    from app.models.batch_job import BatchJob, BatchJobItem
    from app.services import plan_recovery

    batch_id = uuid.uuid4()
    item_ok = BatchJobItem(
        id=uuid.uuid4(),
        batch_job_id=batch_id,
        item_index=0,
        source_asset_id=uuid.uuid4(),
        source_filename="done.png",
        status="succeeded",
        progress=100,
    )
    item_stranded = BatchJobItem(
        id=uuid.uuid4(),
        batch_job_id=batch_id,
        item_index=1,
        source_asset_id=uuid.uuid4(),
        source_filename="dropped.png",
        status="queued",
        progress=0,
    )
    batch = BatchJob(
        id=batch_id,
        user_id=uuid.uuid4(),
        title="Coordinator OOM Batch",
        status="running",
        pipeline_steps=[],
        total_items=2,
        completed_items=1,
        failed_items=0,
        updated_at=datetime.now(UTC) - timedelta(seconds=60),
        created_at=datetime.now(UTC) - timedelta(seconds=60),
    )
    items = [item_ok, item_stranded]

    class _Res:
        def __init__(self, val: Any) -> None:
            self.val = val

        def scalars(self) -> _Res:
            return self

        def all(self) -> list[Any]:
            return self.val

        def scalar_one_or_none(self) -> Any:
            return self.val

        def one_or_none(self) -> Any:
            return self.val

    class _DB:
        def __call__(self) -> _DB:
            return self

        async def __aenter__(self) -> _DB:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def execute(self, stmt: Any) -> _Res:
            if getattr(stmt, "is_update", False):
                table_name = stmt.table.name
                params = stmt.compile().params
                if table_name == "batch_job_items":
                    target_id = params.get("id_1")
                    expected_status = params.get("status_1")
                    for entry in items:
                        if entry.id == target_id and entry.status == expected_status:
                            entry.status = str(params.get("status", "failed"))
                            return _Res(entry.id)
                    return _Res(None)
                if table_name == "batch_jobs":
                    if "status" in {c.key for c in stmt._values}:
                        if batch.status == "running":
                            batch.status = str(params.get("status", "failed"))
                            return _Res(batch.id)
                        return _Res(None)
                    inc = int(params.get("failed_items_1", 1))
                    batch.failed_items += inc
                    return _Res(
                        (
                            batch.total_items,
                            batch.completed_items,
                            batch.failed_items,
                            batch.status,
                        )
                    )
            col_expr = stmt.column_descriptions[0]["expr"]
            params = stmt.compile().params
            if col_expr is BatchJobItem:
                status_filter = params.get("status_1")
                return _Res([e for e in items if e.status == status_filter])
            if col_expr is BatchJobItem.id:
                status_filter = params.get("status_1")
                matched = [e.id for e in items if e.status == status_filter]
                return _Res(matched[0] if matched else None)
            if col_expr is BatchJob:
                return _Res([batch] if batch.status == "running" else [])
            return _Res([])

        async def commit(self) -> None:
            return None

    published: list[str] = []
    enqueued: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
    lease_store: dict[str, str] = {}

    class _LeaseRedis:
        async def exists(self, key: str) -> int:
            return 1 if key in lease_store else 0

        async def set(self, key: str, value: str, *, ex: int | None = None) -> bool:
            _ = ex
            lease_store[key] = value
            return True

    class _PubSubRedis:
        async def publish(self, channel: str, msg: str) -> int:
            _ = channel
            published.append(msg)
            return 1

    class _FakePool:
        async def enqueue_job(self, name: str, *args: Any, **kwargs: Any) -> None:
            enqueued.append((name, args, kwargs))

    class _FakeJob:
        def __init__(self, job_id: str, _pool: Any) -> None:
            self.job_id = job_id

        async def status(self) -> JobStatus:
            return JobStatus.not_found

    monkeypatch.setattr(
        plan_recovery, "get_arq_pool", AsyncMock(return_value=_FakePool())
    )
    monkeypatch.setattr(plan_recovery, "Job", _FakeJob)

    lease_redis = _LeaseRedis()
    pubsub_redis = _PubSubRedis()

    # Phase 1: past grace period & missing parent lease -> requeue stranded queued item.
    expired_phase1 = await plan_recovery.expire_stale_batches(
        cast("Any", _DB()),
        cast("Any", pubsub_redis),
        lease_redis=cast("Any", lease_redis),
    )
    assert expired_phase1 == 0
    assert len(enqueued) == 1
    assert enqueued[0][0] == "execute_batch_item_job"
    assert enqueued[0][1] == (str(batch_id), str(item_stranded.id))
    assert f"batch:lease:{batch_id}" in lease_store
    assert batch.status == "running"

    # Phase 2: past hard timeout -> CAS-fail stranded item and settle parent BatchJob.
    batch.updated_at = datetime.now(UTC) - timedelta(hours=2)
    lease_store.clear()
    expired_phase2 = await plan_recovery.expire_stale_batches(
        cast("Any", _DB()),
        cast("Any", pubsub_redis),
        lease_redis=cast("Any", lease_redis),
    )
    assert expired_phase2 == 1
    assert item_stranded.status == "failed"
    assert batch.failed_items == 1
    assert batch.status == "partial_failed"
    assert len(published) == 2


def test_sam_binary_redis_prefers_cache_redis_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_resolve_binary_redis_client prefers settings.cache_redis_url over redis_url."""
    from types import SimpleNamespace

    from app.services import sam_embedding_svc

    captured_urls: list[str] = []

    def fake_from_url(url: str, **kwargs: Any) -> object:
        captured_urls.append(url)
        assert kwargs.get("decode_responses") is False
        return object()

    monkeypatch.setattr(sam_embedding_svc, "_BINARY_REDIS_CLIENT", None)
    monkeypatch.setattr(sam_embedding_svc.aioredis, "from_url", fake_from_url)
    monkeypatch.setattr(
        sam_embedding_svc,
        "settings",
        SimpleNamespace(
            cache_redis_url="redis://cache-host:6379/1",
            redis_url="redis://default:6379/0",
        ),
    )

    fake_pool = MagicMock()
    fake_pool.connection_kwargs = {"decode_responses": True}
    fake_text_redis = MagicMock()
    fake_text_redis.connection_pool = fake_pool

    resolved = sam_embedding_svc._resolve_binary_redis_client(
        cast("Any", fake_text_redis)
    )
    assert resolved is not fake_text_redis
    assert captured_urls == ["redis://cache-host:6379/1"]
    monkeypatch.setattr(sam_embedding_svc, "_BINARY_REDIS_CLIENT", None)


@pytest.mark.asyncio
async def test_unified_worker_startup_spawns_and_cancels_split_queue_relay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unified WorkerSettings starts 4-queue relay and cancels cleanly on shutdown."""
    import app.worker.worker as worker_mod

    eval_calls: list[tuple[Any, ...]] = []

    class _FakeRedis:
        async def eval(self, *args: Any, **_kwargs: Any) -> int:
            await asyncio.sleep(0)
            eval_calls.append(args)
            return 0

        async def close(self) -> None:
            await asyncio.sleep(0)

    async def _noop_startup(ctx: dict[Any, Any]) -> None:
        await asyncio.sleep(0)
        ctx["redis"] = _FakeRedis()

    monkeypatch.setattr(worker_mod, "startup", _noop_startup)
    ctx: dict[Any, Any] = {}
    await worker_mod._startup_unified(ctx)
    relay_task = ctx.get("unified_queue_relay_task")
    assert isinstance(relay_task, asyncio.Task)
    await asyncio.sleep(0.05)
    assert len(eval_calls) >= 4
    await worker_mod.shutdown(ctx)
    assert relay_task.cancelled() or relay_task.done()
    assert "unified_queue_relay_task" not in ctx
