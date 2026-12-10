"""Tests for Redis-backed selection state and its API endpoints."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock
import uuid

from fastapi import status
import httpx
import pytest
import pyvips

from app.api.auth import get_current_user
from app.api.selection import get_selection_service
from app.core.database import get_db_session
from app.main import app
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.user import User
from app.providers.mock_provider import MockVisionProvider
from app.services.selection_svc import (
    SELECTION_CLEAR_LUA,
    SELECTION_COMMIT_LUA,
    SELECTION_REDO_LUA,
    SELECTION_UNDO_LUA,
    SelectionService,
    SelectionState,
    resolve_mask_asset_id,
)
from app.services.storage_svc import storage_service


class FakeRedis:
    """Minimal async Redis hash store used by selection tests."""

    def __init__(self) -> None:
        """Initialize an empty hash, TTL, and event store."""
        self.hashes: dict[str, dict[str, str]] = {}
        self.ttls: dict[str, int] = {}
        self.published: list[tuple[str, str]] = []
        self.eval_calls: int = 0

    async def eval(
        self,
        script: str,
        numkeys: int,
        *keys_and_args: str,
    ) -> list[str]:
        """Atomically emulate the selection Lua scripts in-memory.

        Args:
            script: Lua script source string.
            numkeys: Number of Redis keys passed first.
            *keys_and_args: Key names followed by script arguments.

        Returns:
            4-element list matching the Redis Lua return tuple.

        Raises:
            ValueError: If an unknown Lua script is passed.
        """
        import json

        self.eval_calls += 1
        key = keys_and_args[0]
        args = keys_and_args[numkeys:]
        data = self.hashes.get(key, {})
        history: list[str] = json.loads(data.get("history", "[]"))
        sim_history: list[bool] = json.loads(data.get("simulated_history", "[]"))
        idx = int(data.get("index", "-1"))
        mask = data.get("mask_asset_id", "")

        if script == SELECTION_COMMIT_LUA:
            mask_id, sim_flag, max_hist_s, ttl_s = args
            max_hist = int(max_hist_s)
            ttl = int(ttl_s)
            new_hist = [*history[: idx + 1], mask_id][-max_hist:]
            new_sim = [*sim_history[: idx + 1], sim_flag == "1"][-max_hist:]
            new_idx = len(new_hist) - 1
            hist_json = json.dumps(new_hist)
            sim_json = json.dumps(new_sim)
            self.hashes[key] = {
                "mask_asset_id": mask_id,
                "history": hist_json,
                "simulated_history": sim_json,
                "index": str(new_idx),
            }
            self.ttls[key] = ttl
            return [mask_id, hist_json, sim_json, str(new_idx)]

        if script == SELECTION_UNDO_LUA:
            ttl = int(args[0])
            hist_json = json.dumps(history)
            sim_json = json.dumps(sim_history)
            if idx < 0:
                return [mask, hist_json, sim_json, str(idx)]
            new_idx = idx - 1
            new_mask = history[new_idx] if new_idx >= 0 else ""
            self.hashes[key] = {
                "mask_asset_id": new_mask,
                "history": hist_json,
                "simulated_history": sim_json,
                "index": str(new_idx),
            }
            self.ttls[key] = ttl
            return [new_mask, hist_json, sim_json, str(new_idx)]

        if script == SELECTION_REDO_LUA:
            ttl = int(args[0])
            hist_json = json.dumps(history)
            sim_json = json.dumps(sim_history)
            if idx >= len(history) - 1:
                return [mask, hist_json, sim_json, str(idx)]
            new_idx = idx + 1
            new_mask = history[new_idx]
            self.hashes[key] = {
                "mask_asset_id": new_mask,
                "history": hist_json,
                "simulated_history": sim_json,
                "index": str(new_idx),
            }
            self.ttls[key] = ttl
            return [new_mask, hist_json, sim_json, str(new_idx)]

        if script == SELECTION_CLEAR_LUA:
            ttl = int(args[0])
            self.hashes[key] = {
                "mask_asset_id": "",
                "history": "[]",
                "simulated_history": "[]",
                "index": "-1",
            }
            self.ttls[key] = ttl
            return ["", "[]", "[]", "-1"]

        raise ValueError("Unsupported Lua script in FakeRedis")

    async def hgetall(self, key: str) -> dict[str, str]:
        """Return a copy of the stored hash.

        Returns:
            Stored hash fields.
        """
        return dict(self.hashes.get(key, {}))

    async def hset(self, key: str, mapping: dict[str, str] | None = None) -> int:
        """Merge a mapping into the stored hash.

        Returns:
            Number of written fields.
        """
        self.hashes.setdefault(key, {}).update(mapping or {})
        return len(mapping or {})

    async def expire(self, key: str, seconds: int) -> int:
        """Record the requested TTL.

        Returns:
            1 when the TTL was recorded.
        """
        self.ttls[key] = seconds
        return 1

    async def publish(self, channel: str, message: str) -> int:
        """Record a published session event.

        Returns:
            0, since the fake has no subscribers.
        """
        self.published.append((channel, message))
        return 0


def _service() -> tuple[SelectionService, FakeRedis]:
    """Build a selection service backed by the fake Redis.

    Returns:
        The service and its fake Redis instance.
    """
    redis = FakeRedis()
    return SelectionService(cast("Any", redis)), redis


@pytest.mark.asyncio
async def test_commit_undo_and_redo_move_the_pointer() -> None:
    """Commits append versions and undo/redo traverse them, including empty."""
    service, redis = _service()
    session_id, revision_id = uuid.uuid4(), uuid.uuid4()
    first, second = uuid.uuid4(), uuid.uuid4()

    empty = await service.get(session_id, revision_id)
    assert empty.mask_asset_id is None
    assert empty.index == -1
    assert not empty.can_undo
    assert not empty.can_redo

    committed = await service.commit(session_id, revision_id, first)
    assert committed.mask_asset_id == first
    assert committed.history == [first]
    assert committed.index == 0
    assert committed.can_undo
    assert not committed.can_redo
    assert redis.ttls[service.key(session_id, revision_id)] == 24 * 60 * 60

    committed = await service.commit(session_id, revision_id, second)
    assert committed.history == [first, second]
    assert committed.index == 1

    undone = await service.undo(session_id, revision_id)
    assert undone.mask_asset_id == first
    assert undone.index == 0
    assert undone.can_redo

    cleared = await service.undo(session_id, revision_id)
    assert cleared.mask_asset_id is None
    assert cleared.index == -1
    assert not cleared.can_undo
    assert cleared.can_redo

    redone = await service.redo(session_id, revision_id)
    assert redone.mask_asset_id == first
    assert redone.index == 0


@pytest.mark.asyncio
async def test_simulated_provenance_follows_the_pointer() -> None:
    """Mock provenance is stored per version and restored by undo/redo."""
    service, _ = _service()
    session_id, revision_id = uuid.uuid4(), uuid.uuid4()
    first, second = uuid.uuid4(), uuid.uuid4()

    await service.commit(session_id, revision_id, first, simulated=True)
    assert (await service.get(session_id, revision_id)).simulated is True

    await service.commit(session_id, revision_id, second, simulated=False)
    assert (await service.get(session_id, revision_id)).simulated is False

    assert (await service.undo(session_id, revision_id)).simulated is True
    assert (await service.redo(session_id, revision_id)).simulated is False


@pytest.mark.asyncio
async def test_commit_after_undo_drops_the_redo_tail() -> None:
    """A new commit replaces the branch that was undone."""
    service, _ = _service()
    session_id, revision_id = uuid.uuid4(), uuid.uuid4()
    first, second, third = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    await service.commit(session_id, revision_id, first)
    await service.commit(session_id, revision_id, second)
    await service.undo(session_id, revision_id)
    state = await service.commit(session_id, revision_id, third)

    assert state.history == [first, third]
    assert state.mask_asset_id == third
    assert state.index == 1


@pytest.mark.asyncio
async def test_resolve_mask_prefers_explicit_and_falls_back_to_active() -> None:
    """An explicit mask wins; otherwise the active selection is used."""
    service, redis = _service()
    session_id, revision_id = uuid.uuid4(), uuid.uuid4()
    active, explicit = uuid.uuid4(), uuid.uuid4()
    await service.commit(session_id, revision_id, active)

    resolved = await resolve_mask_asset_id(cast("Any", redis), session_id, revision_id)
    assert resolved == active

    resolved = await resolve_mask_asset_id(
        cast("Any", redis), session_id, revision_id, explicit
    )
    assert resolved == explicit

    resolved = await resolve_mask_asset_id(
        cast("Any", redis), session_id, revision_id, "not-a-uuid"
    )
    assert resolved is None


def _api_context() -> tuple[User, EditSession, Revision, Revision, AsyncMock]:
    """Build an owned session with two revisions and a mocked database.

    Returns:
        The user, session, both revisions, and the mocked database.
    """
    now = datetime.now(UTC)
    user = User(
        id=uuid.uuid4(),
        email="{{EMAIL_l87h1i9a}}",
        password_hash="mock_hash",
        created_at=now,
    )
    revision_a = Revision(
        id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        revision_number=1,
        document={"canvas_width": 64, "canvas_height": 64, "layers": []},
        created_at=now,
    )
    revision_b = Revision(
        id=uuid.uuid4(),
        session_id=revision_a.session_id,
        revision_number=2,
        document={"canvas_width": 64, "canvas_height": 64, "layers": []},
        created_at=now,
    )
    session = EditSession(
        id=revision_a.session_id,
        user_id=user.id,
        title="Selection Session",
        current_revision_id=revision_a.id,
        created_at=now,
        updated_at=now,
    )
    db = AsyncMock()

    def mock_get(
        entity_cls: type[object], pk: object, **kwargs: object
    ) -> object | None:
        if entity_cls is EditSession:
            return session
        if entity_cls is Revision and pk == revision_a.id:
            return revision_a
        if entity_cls is Revision and pk == revision_b.id:
            return revision_b
        return None

    db.get.side_effect = mock_get
    db.add = MagicMock()
    return user, session, revision_a, revision_b, db


async def _post_mask(
    client: httpx.AsyncClient,
    session_id: uuid.UUID,
    mask_bytes: bytes,
) -> httpx.Response:
    """Commit a mask PNG through the multipart endpoint.

    Returns:
        The endpoint response.
    """
    return await client.post(
        f"/api/sessions/{session_id}/selection",
        files={"file": ("mask.png", mask_bytes, "image/png")},
    )


@pytest.mark.asyncio
async def test_selection_api_commit_read_undo_redo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The API commits masks, restores them after refresh, and undoes them."""
    user, session, _, _, db = _api_context()
    service, _ = _service()
    mask = (await MockVisionProvider(step_delay=0.0).generate_image("mask", 64, 64, 1))[
        0
    ]
    monkeypatch.setattr(storage_service, "save_file_bytes", AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    app.dependency_overrides[get_selection_service] = lambda: service
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            empty = await c.get(f"/api/sessions/{session.id}/selection")
            assert empty.status_code == status.HTTP_200_OK
            assert empty.json()["mask_asset_id"] is None

            committed = await _post_mask(c, session.id, mask)
            assert committed.status_code == status.HTTP_201_CREATED
            body = committed.json()
            assert body["mask_asset_id"] is not None
            assert body["history"] == [body["mask_asset_id"]]
            assert body["can_undo"] is True
            assert body["can_redo"] is False

            restored = await c.get(f"/api/sessions/{session.id}/selection")
            assert restored.json()["mask_asset_id"] == body["mask_asset_id"]

            undone = await c.post(f"/api/sessions/{session.id}/selection/undo")
            assert undone.json()["mask_asset_id"] is None
            assert undone.json()["can_redo"] is True

            redone = await c.post(f"/api/sessions/{session.id}/selection/redo")
            assert redone.json()["mask_asset_id"] == body["mask_asset_id"]

            second = await _post_mask(c, session.id, mask)
            assert second.status_code == status.HTTP_201_CREATED
            assert len(second.json()["history"]) == 2

            cleared = await c.delete(f"/api/sessions/{session.id}/selection")
            assert cleared.status_code == status.HTTP_200_OK
            cleared_body = cleared.json()
            assert cleared_body["mask_asset_id"] is None
            assert cleared_body["history"] == []
            assert cleared_body["can_undo"] is False
            assert cleared_body["can_redo"] is False

            after_clear = await c.get(f"/api/sessions/{session.id}/selection")
            assert after_clear.status_code == status.HTTP_200_OK
            assert after_clear.json()["mask_asset_id"] is None
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_clear_resets_multi_commit_selection_stack() -> None:
    """Clearing resets mask_asset_id to None across multi-commit stacks."""
    service, _ = _service()
    session_id, revision_id = uuid.uuid4(), uuid.uuid4()
    first, second = uuid.uuid4(), uuid.uuid4()

    await service.commit(session_id, revision_id, first)
    await service.commit(session_id, revision_id, second)

    cleared = await service.clear(session_id, revision_id)
    assert cleared.mask_asset_id is None
    assert cleared.history == []
    assert cleared.index == -1
    assert not cleared.can_undo
    assert not cleared.can_redo

    persisted = await service.get(session_id, revision_id)
    assert persisted.mask_asset_id is None


@pytest.mark.asyncio
async def test_selection_is_bound_to_the_current_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Switching revisions resolves that revision's selection or empty."""
    user, session, _, revision_b, db = _api_context()
    service, _ = _service()
    mask = (await MockVisionProvider(step_delay=0.0).generate_image("mask", 64, 64, 1))[
        0
    ]
    monkeypatch.setattr(storage_service, "save_file_bytes", AsyncMock())

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    app.dependency_overrides[get_selection_service] = lambda: service
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            committed = await _post_mask(c, session.id, mask)
            assert committed.status_code == status.HTTP_201_CREATED

            session.current_revision_id = revision_b.id
            switched = await c.get(f"/api/sessions/{session.id}/selection")
            assert switched.json()["mask_asset_id"] is None
            assert switched.json()["history"] == []
    finally:
        app.dependency_overrides.clear()


def test_selection_state_flags() -> None:
    """Undo is available for any active selection; redo needs a newer version."""
    assert SelectionState().can_undo is False
    assert SelectionState(history=[uuid.uuid4()], index=0).can_undo is True
    assert SelectionState(history=[uuid.uuid4()], index=0).can_redo is False
    assert (
        SelectionState(history=[uuid.uuid4(), uuid.uuid4()], index=0).can_redo is True
    )


@pytest.mark.asyncio
async def test_downstream_tool_uses_prompt_selection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An inpaint run without an explicit mask consumes the committed selection."""
    from app.models.asset import Asset
    from app.models.tool_run import ToolRun
    from app.providers.base import TaskResult
    from app.services.storage_svc import StorageService
    from app.worker import worker
    from app.worker.worker import execute_tool_job

    service, redis = _service()
    session_id, revision_id = uuid.uuid4(), uuid.uuid4()
    mask_id = uuid.uuid4()
    await service.commit(session_id, revision_id, mask_id)

    mask_asset = Asset(
        id=mask_id,
        user_id=uuid.uuid4(),
        storage_key="mask.png",
        mime_type="image/png",
        width=8,
        height=8,
        file_size=8,
        has_alpha=False,
    )
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        title="Selection Session",
        current_revision_id=revision_id,
        candidate_asset_ids=[],
    )
    revision = Revision(
        id=revision_id,
        session_id=session_id,
        revision_number=0,
        document={"canvas_width": 8, "canvas_height": 8, "layers": []},
    )
    mask_asset.user_id = session.user_id
    run_id = uuid.uuid4()
    run = ToolRun(
        id=run_id,
        session_id=session_id,
        tool_name="inpaint",
        input_params={"prompt": "fix"},
        status="queued",
        progress=0,
    )
    db = AsyncMock()
    query_result = MagicMock()
    query_result.scalar_one_or_none.return_value = run
    db.execute.return_value = query_result

    def get(entity_cls: type[object], pk: object, **kwargs: object) -> object | None:
        if entity_cls is EditSession:
            return session
        if entity_cls is Revision:
            return revision
        if entity_cls is Asset and pk == mask_id:
            return mask_asset
        return None

    db.get.side_effect = get
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = db
    factory.return_value.__aexit__.return_value = None

    output = (await MockVisionProvider(step_delay=0.0).generate_image("x", 8, 8, 1))[0]
    provider = AsyncMock()
    provider.run_task.return_value = TaskResult(
        output=output, source="cloud:fill/model"
    )
    monkeypatch.setattr(worker, "_get_base_image_bytes", AsyncMock(return_value=output))

    opaque = pyvips.Image.black(8, 8).new_from_image([255]).cast("uchar")
    mask_bytes = bytes(opaque.write_to_buffer(".png"))

    async def read_file_bytes(_self: object, key: str) -> bytes:
        await asyncio.sleep(0)
        assert key == "mask.png"
        return mask_bytes

    async def save_file_bytes(*_args: object, **_kwargs: object) -> None:
        await asyncio.sleep(0)

    monkeypatch.setattr(StorageService, "read_file_bytes", read_file_bytes)
    monkeypatch.setattr(StorageService, "save_file_bytes", save_file_bytes)

    result = await execute_tool_job(
        {
            "redis": cast("Any", redis),
            "db_session_factory": factory,
            "vision_provider": provider,
        },
        str(session_id),
        str(run_id),
        "inpaint",
        {"prompt": "fix"},
    )

    assert result["status"] == "succeeded"
    assert provider.run_task.call_args.kwargs["mask_data"] == mask_bytes


@pytest.mark.asyncio
async def test_plan_dispatcher_injects_active_selection() -> None:
    """Plan steps without a mask receive the active selection before dispatch."""
    from app.schemas.plan import DAGStep
    from app.services.plan_svc import _inject_active_selection

    service, redis = _service()
    session_id, revision_id = uuid.uuid4(), uuid.uuid4()
    mask_id = uuid.uuid4()
    await service.commit(session_id, revision_id, mask_id)
    session = EditSession(
        id=session_id,
        user_id=uuid.uuid4(),
        current_revision_id=revision_id,
    )

    step = DAGStep(step_id="s1", tool_name="inpaint", input_params={"prompt": "fix"})
    await _inject_active_selection(cast("Any", redis), session, step)
    assert step.input_params["mask_asset_id"] == str(mask_id)

    explicit = DAGStep(
        step_id="s2",
        tool_name="inpaint",
        input_params={"mask_asset_id": "explicit-mask"},
    )
    await _inject_active_selection(cast("Any", redis), session, explicit)
    assert explicit.input_params["mask_asset_id"] == "explicit-mask"

    unrelated = DAGStep(
        step_id="s3", tool_name="relight", input_params={"prompt": "warm"}
    )
    await _inject_active_selection(cast("Any", redis), session, unrelated)
    assert "mask_asset_id" not in unrelated.input_params


@pytest.mark.asyncio
async def test_selection_refine_endpoint_integrates_with_undo_redo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /selection/refine persists refined mask and undo restores base."""
    from app.models.asset import Asset

    user, session, _, _, db = _api_context()
    service, _ = _service()
    mask = (await MockVisionProvider(step_delay=0.0).generate_image("mask", 64, 64, 1))[
        0
    ]
    monkeypatch.setattr(storage_service, "save_file_bytes", AsyncMock())

    base_mask_id = uuid.uuid4()
    base_asset = Asset(
        id=base_mask_id,
        user_id=user.id,
        storage_key="base.png",
        mime_type="image/png",
        width=64,
        height=64,
        file_size=len(mask),
        has_alpha=False,
    )
    orig_get = db.get.side_effect

    def get_with_asset(
        entity_cls: type[object], pk: object, **kwargs: object
    ) -> object | None:
        if entity_cls is Asset and pk == base_mask_id:
            return base_asset
        return orig_get(entity_cls, pk, **kwargs)

    db.get.side_effect = get_with_asset

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    app.dependency_overrides[get_selection_service] = lambda: service
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            # Initial SAM2 mask committed
            await service.commit(
                session.id,
                session.current_revision_id or uuid.uuid4(),
                base_mask_id,
            )

            # Refine mask via brush endpoint
            refined = await c.post(
                f"/api/sessions/{session.id}/selection/refine",
                files={"file": ("refined.png", mask, "image/png")},
                data={"base_mask_asset_id": str(base_mask_id)},
            )
            assert refined.status_code == status.HTTP_201_CREATED
            refined_body = refined.json()
            assert refined_body["mask_asset_id"] != str(base_mask_id)
            assert refined_body["history"] == [
                str(base_mask_id),
                refined_body["mask_asset_id"],
            ]
            assert refined_body["can_undo"] is True

            # Undo restores pre-refinement SAM2 mask
            undone = await c.post(f"/api/sessions/{session.id}/selection/undo")
            assert undone.status_code == status.HTTP_200_OK
            assert undone.json()["mask_asset_id"] == str(base_mask_id)

            # Unknown base_mask_asset_id returns 404
            missing = await c.post(
                f"/api/sessions/{session.id}/selection/refine",
                files={"file": ("refined.png", mask, "image/png")},
                data={"base_mask_asset_id": str(uuid.uuid4())},
            )
            assert missing.status_code == status.HTTP_404_NOT_FOUND
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_atomic_lua_concurrent_commits_no_lost_updates() -> None:
    """Concurrent commits execute atomically via Lua with zero lost updates."""
    service, redis = _service()
    session_id, revision_id = uuid.uuid4(), uuid.uuid4()
    mask_ids = [uuid.uuid4() for _ in range(10)]

    await asyncio.gather(
        *(
            service.commit(session_id, revision_id, mid, simulated=(i % 2 == 0))
            for i, mid in enumerate(mask_ids)
        )
    )

    state = await service.get(session_id, revision_id)
    assert len(state.history) == 10
    assert set(state.history) == set(mask_ids)
    assert state.index == 9
    assert redis.eval_calls == 10

    cleared = await service.clear(session_id, revision_id)
    assert cleared.mask_asset_id is None
    assert cleared.history == []
    assert cleared.index == -1
    assert redis.eval_calls == 11
