"""Tests for the MCP bridge, helper tools, and transport authentication."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, MagicMock
import uuid

from fastapi import status
import httpx
import mcp.types as types
from pydantic import ValidationError
import pytest

from app.core.config import settings
from app.mcp import server as mcp_server
from app.mcp.server import (
    _all_tools,
    _handle_call_tool,
    dispatch_tool,
    mcp_http_app,
    resolve_stdio_user,
)
from app.models.asset import Asset
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.models.user import User
from app.schemas.layer_doc import LayerDocument, LayerNode
from app.services.image_svc import inspect_image_bytes
from app.services.revision_svc import RevisionConflictError, RevisionMissingError

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture(autouse=True)
def _admit_mcp_execution(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep MCP dispatch tests independent of the live session admission gate.

    Args:
        monkeypatch: Pytest patching helper.
    """
    monkeypatch.setattr("app.mcp.server.ensure_session_execution_slot", AsyncMock())


def _owned_session() -> tuple[EditSession, Revision, uuid.UUID]:
    """Build an owned session and its active revision.

    Returns:
        Session, revision, and owner UUID.
    """
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    document = LayerDocument(
        canvas_width=640,
        canvas_height=480,
        active_layer_id="layer_1",
        layers=[LayerNode(id="layer_1", name="Base")],
    )
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="MCP session",
        current_revision_id=revision_id,
        candidate_asset_ids=[],
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    revision = Revision(
        id=revision_id,
        session_id=session_id,
        revision_number=3,
        parent_revision_id=None,
        document=document.model_dump(mode="json"),
        action_summary="Canvas initialized",
        created_at=datetime.now(UTC),
    )
    return session, revision, user_id


def _db_for(session: EditSession, revision: Revision) -> AsyncMock:
    """Build a database double resolving the session and revision.

    Args:
        session: Owned session returned by `db.get`.
        revision: Active revision returned by `db.get`.

    Returns:
        AsyncMock session.
    """
    db = AsyncMock()

    def get(
        model: type[object], key: object, **_kwargs: object
    ) -> EditSession | Revision | None:
        if model is EditSession and key == session.id:
            return session
        if model is Revision and key == revision.id:
            return revision
        return None

    db.get.side_effect = get
    db.add = MagicMock()
    return db


def test_tools_list_maps_every_registry_spec() -> None:
    """Every registered ToolSpec appears with session targeting fields."""
    tools = {tool.name: tool for tool in _all_tools()}
    registry_names = {spec.name for spec in mcp_server.tool_registry.list_all()}

    assert registry_names <= set(tools)
    assert {"list_sessions", "get_session_canvas", "get_selection"} <= set(tools)
    assert {"wait_for_run", "export_session"} <= set(tools)

    color = tools["adjust_color"]
    schema = cast("dict[str, Any]", color.input_schema)
    assert "session_id" in schema["properties"]
    assert "base_revision_id" in schema["properties"]
    assert "session_id" in schema["required"]
    assert color.description


@pytest.mark.asyncio
async def test_sync_tool_commits_new_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A sync tool applies in-process and returns the committed revision."""
    session, revision, user_id = _owned_session()
    db = _db_for(session, revision)
    committed: list[dict[str, object]] = []
    new_revision = Revision(
        id=uuid.uuid4(),
        session_id=session.id,
        revision_number=4,
        parent_revision_id=revision.id,
        document=revision.document,
        action_summary="Apply color adjustments",
        created_at=datetime.now(UTC),
    )

    async def fake_commit(_db: object, **kwargs: object) -> Revision:
        await asyncio.sleep(0)
        committed.append(kwargs)
        return new_revision

    monkeypatch.setattr(mcp_server, "commit_revision", fake_commit)

    payload = await dispatch_tool(
        "adjust_color",
        {
            "session_id": str(session.id),
            "base_revision_id": str(revision.id),
            "layer_id": "layer_1",
            "exposure": 0.25,
        },
        user_id,
        db,
    )

    assert payload["revision_id"] == str(new_revision.id)
    assert payload["revision_number"] == 4
    assert committed[0]["base_revision_id"] == revision.id
    document = cast("LayerDocument", committed[0]["document"])
    assert document.layers[0].adjustments.exposure == pytest.approx(0.25)


@pytest.mark.asyncio
async def test_stale_base_revision_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stale base revision never mutates the session document."""
    session, revision, user_id = _owned_session()
    db = _db_for(session, revision)
    commit_mock = AsyncMock()
    monkeypatch.setattr(mcp_server, "commit_revision", commit_mock)

    with pytest.raises(RevisionConflictError) as exc_info:
        await dispatch_tool(
            "adjust_color",
            {
                "session_id": str(session.id),
                "base_revision_id": str(uuid.uuid4()),
                "layer_id": "layer_1",
                "exposure": 0.1,
            },
            user_id,
            db,
        )

    assert exc_info.value.current_revision_id == revision.id
    commit_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_async_tool_enqueues_tool_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An async tool enqueues a ToolRun and returns its identifiers."""
    session, revision, user_id = _owned_session()
    db = _db_for(session, revision)
    captured: list[ToolRun] = []

    def capture(instance: object) -> None:
        if isinstance(instance, ToolRun):
            captured.append(instance)

    db.add = MagicMock(side_effect=capture)

    async def fake_slot(_db: AsyncSession, _user_id: uuid.UUID) -> None:
        await asyncio.sleep(0)

    async def fake_enqueue(**_kwargs: object) -> str:
        await asyncio.sleep(0)
        return "job-123"

    monkeypatch.setattr(mcp_server, "ensure_queue_slot", fake_slot)
    monkeypatch.setattr(mcp_server.QueueService, "enqueue_tool_job", fake_enqueue)

    payload = await dispatch_tool(
        "remove_background",
        {"session_id": str(session.id), "layer_id": "layer_1"},
        user_id,
        db,
    )

    assert payload["status"] == "queued"
    assert payload["job_id"] == "job-123"
    assert captured[0].tool_name == "remove_background"
    assert captured[0].input_params == {"layer_id": "layer_1"}


@pytest.mark.asyncio
async def test_http_transport_requires_personal_access_token() -> None:
    """The mounted Streamable HTTP endpoint rejects anonymous requests."""
    transport = httpx.ASGITransport(app=mcp_http_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/mcp", json={"jsonrpc": "2.0"})

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json()["error_code"] == "auth.required"


@pytest.mark.asyncio
async def test_http_transport_rejects_revoked_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unknown or revoked bearer token is rejected before MCP dispatch."""

    async def fake_authenticate(_db: object, _token: str) -> None:
        await asyncio.sleep(0)
        return None

    monkeypatch.setattr(mcp_server, "authenticate_token", fake_authenticate)

    transport = httpx.ASGITransport(app=mcp_http_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/mcp",
            json={"jsonrpc": "2.0"},
            headers={"Authorization": "Bearer ast_revoked"},
        )

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json()["error_code"] == "auth.invalid_token"


@pytest.mark.asyncio
async def test_stdio_user_resolution_by_email(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stdio mode resolves the configured local user by email."""
    user = User(
        id=uuid.uuid4(),
        email="{{EMAIL_8n4s6w2c}}",
        created_at=datetime.now(UTC),
        is_active=True,
    )
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = user
    db.execute.return_value = result

    @asynccontextmanager
    async def fake_factory() -> AsyncGenerator[AsyncMock]:
        await asyncio.sleep(0)
        yield db

    monkeypatch.setattr(mcp_server, "async_session_factory", fake_factory)

    resolved = await resolve_stdio_user("{{EMAIL_8n4s6w2c}}")

    assert resolved.id == user.id


@pytest.mark.asyncio
async def test_async_tool_stale_base_revision_conflict_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An async MCP tool rejects stale base_revision_id without enqueueing a run."""
    session, revision, user_id = _owned_session()
    db = _db_for(session, revision)
    enqueue_mock = AsyncMock(return_value="job-never")
    monkeypatch.setattr(mcp_server.QueueService, "enqueue_tool_job", enqueue_mock)

    stale_rev = uuid.uuid4()
    with pytest.raises(RevisionConflictError) as exc_info:
        await dispatch_tool(
            "remove_background",
            {
                "session_id": str(session.id),
                "base_revision_id": str(stale_rev),
                "layer_id": "layer_1",
            },
            user_id,
            db,
        )

    assert exc_info.value.expected_revision_id == stale_rev
    assert exc_info.value.current_revision_id == revision.id
    enqueue_mock.assert_not_awaited()
    db.add.assert_not_called()

    # Also verify _handle_call_tool maps it to structured session.revision_conflict.
    @asynccontextmanager
    async def fake_factory() -> AsyncGenerator[AsyncMock]:
        await asyncio.sleep(0)
        yield db

    monkeypatch.setattr(mcp_server, "async_session_factory", fake_factory)
    token = mcp_server._current_user_id.set(user_id)
    try:
        result = await _handle_call_tool(
            cast("Any", None),
            types.CallToolRequestParams(
                name="remove_background",
                arguments={
                    "session_id": str(session.id),
                    "base_revision_id": str(stale_rev),
                    "layer_id": "layer_1",
                },
            ),
        )
    finally:
        mcp_server._current_user_id.reset(token)

    assert result.is_error is True
    assert result.structured_content is not None
    assert result.structured_content["error_code"] == "session.revision_conflict"
    assert result.structured_content["current_revision_id"] == str(revision.id)


@pytest.mark.asyncio
async def test_async_tool_matching_base_revision_propagates_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Matching base_revision_id enqueues ToolRun with base_revision_id metadata."""
    session, revision, user_id = _owned_session()
    db = _db_for(session, revision)
    captured: list[ToolRun] = []

    def capture(instance: object) -> None:
        if isinstance(instance, ToolRun):
            captured.append(instance)

    db.add = MagicMock(side_effect=capture)
    monkeypatch.setattr(mcp_server, "ensure_queue_slot", AsyncMock())
    monkeypatch.setattr(
        mcp_server.QueueService,
        "enqueue_tool_job",
        AsyncMock(return_value="job-456"),
    )

    payload = await dispatch_tool(
        "remove_background",
        {
            "session_id": str(session.id),
            "base_revision_id": str(revision.id),
            "layer_id": "layer_1",
        },
        user_id,
        db,
    )

    assert payload["status"] == "queued"
    assert payload["base_revision_id"] == str(revision.id)
    assert len(captured) == 1
    assert captured[0].result_data == {"base_revision_id": str(revision.id)}


@pytest.mark.asyncio
async def test_revert_revision_missing_returns_structured_mcp_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing target_revision_number returns structured session.revision_missing."""
    session, revision, user_id = _owned_session()
    db = _db_for(session, revision)

    @asynccontextmanager
    async def fake_factory() -> AsyncGenerator[AsyncMock]:
        await asyncio.sleep(0)
        yield db

    async def fake_revert(*_args: object, **_kwargs: object) -> Revision:
        await asyncio.sleep(0)
        raise RevisionMissingError(session.id, 999)

    monkeypatch.setattr(mcp_server, "async_session_factory", fake_factory)
    monkeypatch.setattr(mcp_server, "revert_to_revision", fake_revert)

    token = mcp_server._current_user_id.set(user_id)
    try:
        result = await _handle_call_tool(
            cast("Any", None),
            types.CallToolRequestParams(
                name="revert_revision",
                arguments={
                    "session_id": str(session.id),
                    "target_revision_number": 999,
                },
            ),
        )
    finally:
        mcp_server._current_user_id.reset(token)

    assert result.is_error is True
    assert result.structured_content is not None
    assert result.structured_content["error_code"] == "session.revision_missing"


@pytest.mark.asyncio
async def test_get_session_canvas_summary_includes_branch_name() -> None:
    """get_session_canvas exposes active revision branch_name in summary."""
    session, revision, user_id = _owned_session()
    revision.branch_name = "warm-grade"
    db = _db_for(session, revision)

    summary = await dispatch_tool(
        "get_session_canvas",
        {"session_id": str(session.id)},
        user_id,
        db,
    )

    assert summary["branch_name"] == "warm-grade"
    assert summary["revision_number"] == 3


@pytest.mark.asyncio
async def test_export_session_supports_commercial_preset_and_psd(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MCP export_session supports commercial presets, PSD, and custom dimensions."""
    session, revision, user_id = _owned_session()
    saved_blobs: dict[str, tuple[bytes, str]] = {}

    class _FakeStorage:
        async def read_file_bytes(self, _key: str) -> bytes:
            await asyncio.sleep(0)
            raise FileNotFoundError

        async def save_file_bytes(
            self, key: str, data: bytes, content_type: str = "application/octet-stream"
        ) -> None:
            await asyncio.sleep(0)
            saved_blobs[key] = (data, content_type)

        async def generate_presigned_download_url(self, key: str) -> str:
            await asyncio.sleep(0)
            return f"https://storage.local/{key}"

    monkeypatch.setattr(mcp_server, "StorageService", _FakeStorage)
    monkeypatch.setattr(settings, "vision_provider_mode", "mock")

    # 1) Commercial preset: taobao_main -> 800x800 JPEG
    db_preset = _db_for(session, revision)
    added_assets: list[Asset] = []
    db_preset.add = MagicMock(
        side_effect=lambda obj: (
            added_assets.append(obj) if isinstance(obj, Asset) else None
        )
    )
    preset_res = await dispatch_tool(
        "export_session",
        {"session_id": str(session.id), "preset_id": "taobao_main"},
        user_id,
        db_preset,
    )
    assert preset_res["format"] == "jpeg"
    assert preset_res["mime_type"] == "image/jpeg"
    assert preset_res["width"] == 800
    assert preset_res["height"] == 800
    blob_bytes, blob_ct = saved_blobs[preset_res["storage_key"]]
    assert blob_ct == "image/jpeg"
    meta, _ = inspect_image_bytes(blob_bytes)
    assert (meta.width, meta.height) == (800, 800)

    # 2) PSD export
    db_psd = _db_for(session, revision)
    psd_res = await dispatch_tool(
        "export_session",
        {"session_id": str(session.id), "format": "psd"},
        user_id,
        db_psd,
    )
    assert psd_res["format"] == "psd"
    assert psd_res["mime_type"] == "image/vnd.adobe.photoshop"
    psd_bytes, _ = saved_blobs[psd_res["storage_key"]]
    assert psd_bytes[:4] == b"8BPS"

    # 3) Paired target_width/target_height + fit_mode + ai_upscale
    db_custom = _db_for(session, revision)
    custom_res = await dispatch_tool(
        "export_session",
        {
            "session_id": str(session.id),
            "format": "webp",
            "target_width": 512,
            "target_height": 512,
            "fit_mode": "cover",
            "ai_upscale": "2x",
        },
        user_id,
        db_custom,
    )
    assert custom_res["format"] == "webp"
    assert custom_res["mime_type"] == "image/webp"
    assert (custom_res["width"], custom_res["height"]) == (512, 512)

    # 4) Unpaired target_width rejected by SingleExportRequest
    with pytest.raises(ValidationError):
        await dispatch_tool(
            "export_session",
            {"session_id": str(session.id), "target_width": 512},
            user_id,
            _db_for(session, revision),
        )


@pytest.mark.asyncio
async def test_load_asset_bytes_batches_and_commits_before_io() -> None:
    """_load_asset_bytes batches Asset query, commits before I/O, filters owner."""
    user_id = uuid.uuid4()
    other_user = uuid.uuid4()
    a1 = uuid.uuid4()
    a2 = uuid.uuid4()
    a_other = uuid.uuid4()
    doc = LayerDocument(
        canvas_width=100,
        canvas_height=100,
        layers=[
            LayerNode(id="l1", name="L1", asset_id=a1, mask_asset_id=a2),
            LayerNode(id="l2", name="L2", asset_id=a_other),
        ],
    )

    events: list[str] = []
    db = AsyncMock()
    exec_result = MagicMock()
    exec_result.all.return_value = [
        (a1, "k1.png", user_id),
        (a2, "k2.png", user_id),
        (a_other, "other.png", other_user),
    ]

    async def _fake_execute(_stmt: object) -> MagicMock:
        await asyncio.sleep(0)
        events.append("execute")
        return exec_result

    async def _fake_commit() -> None:
        await asyncio.sleep(0)
        events.append("commit")

    db.execute.side_effect = _fake_execute
    db.commit.side_effect = _fake_commit

    class _FakeStorage:
        async def read_file_bytes(self, key: str) -> bytes:
            await asyncio.sleep(0)
            events.append(f"read:{key}")
            return f"bytes:{key}".encode()

    loaded = await mcp_server._load_asset_bytes(
        db, cast("Any", _FakeStorage()), doc, user_id
    )

    assert loaded == {a1: b"bytes:k1.png", a2: b"bytes:k2.png"}
    assert a_other not in loaded
    assert db.execute.await_count == 1
    assert events.index("execute") < events.index("commit")
    assert events.index("commit") < events.index("read:k1.png")
    assert events.index("commit") < events.index("read:k2.png")


@pytest.mark.asyncio
async def test_wait_for_run_wakes_on_pubsub_event_and_cleans_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_wait_for_run subscribes to session events, wakes on terminal event, closes."""
    import json

    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    run_id = uuid.uuid4()
    out_rev_id = uuid.uuid4()

    running_run = ToolRun(
        id=run_id,
        session_id=session_id,
        tool_name="remove_background",
        status="running",
        progress=0.4,
    )
    done_run = ToolRun(
        id=run_id,
        session_id=session_id,
        tool_name="remove_background",
        status="succeeded",
        progress=1.0,
        output_revision_id=out_rev_id,
        result_data={"ok": True},
    )

    # Initial check (running) -> post-subscribe check (running) -> wake (succeeded)
    run_states = [running_run, running_run, done_run]
    db = AsyncMock()

    async def _fake_execute(_stmt: object) -> MagicMock:
        await asyncio.sleep(0)
        res = MagicMock()
        res.scalar_one_or_none.return_value = (
            run_states.pop(0) if run_states else done_run
        )
        return res

    db.execute.side_effect = _fake_execute

    pubsub_events: list[str] = []

    class _FakePubSub:
        async def subscribe(self, channel: str) -> None:
            await asyncio.sleep(0)
            pubsub_events.append(f"sub:{channel}")

        async def get_message(
            self, *, ignore_subscribe_messages: bool = True, timeout: float = 1.0
        ) -> dict[str, Any]:
            _ = ignore_subscribe_messages, timeout
            await asyncio.sleep(0)
            return {
                "type": "message",
                "data": json.dumps(
                    {"event_type": "step_completed", "tool_run_id": str(run_id)}
                ).encode("utf-8"),
            }

        async def unsubscribe(self, channel: str) -> None:
            await asyncio.sleep(0)
            pubsub_events.append(f"unsub:{channel}")

        async def aclose(self) -> None:
            await asyncio.sleep(0)
            pubsub_events.append("closed")

    fake_redis = MagicMock()
    fake_redis.pubsub.return_value = _FakePubSub()
    monkeypatch.setattr(mcp_server, "get_redis_client", lambda: fake_redis)

    payload = await mcp_server._wait_for_run(
        db, user_id, {"run_id": str(run_id), "timeout_seconds": 10}
    )

    assert payload["status"] == "succeeded"
    assert payload["timed_out"] is False
    assert payload["new_revision_id"] == str(out_rev_id)
    assert f"sub:session:{session_id}:events" in pubsub_events
    assert f"unsub:session:{session_id}:events" in pubsub_events
    assert "closed" in pubsub_events


@pytest.mark.asyncio
async def test_wait_for_run_falls_back_when_pubsub_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_wait_for_run falls back to coarse polling when Redis Pub/Sub fails."""
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    run_id = uuid.uuid4()

    running_run = ToolRun(
        id=run_id,
        session_id=session_id,
        tool_name="upscale",
        status="running",
        progress=0.5,
    )
    done_run = ToolRun(
        id=run_id,
        session_id=session_id,
        tool_name="upscale",
        status="succeeded",
        progress=1.0,
    )
    states = [running_run, done_run]
    db = AsyncMock()

    async def _fake_execute(_stmt: object) -> MagicMock:
        await asyncio.sleep(0)
        res = MagicMock()
        res.scalar_one_or_none.return_value = states.pop(0) if states else done_run
        return res

    db.execute.side_effect = _fake_execute
    monkeypatch.setattr(
        mcp_server,
        "get_redis_client",
        MagicMock(side_effect=RuntimeError("redis offline")),
    )
    sleep_calls: list[float] = []
    monkeypatch.setattr(
        mcp_server.asyncio,
        "sleep",
        AsyncMock(side_effect=sleep_calls.append),
    )

    payload = await mcp_server._wait_for_run(
        db, user_id, {"run_id": str(run_id), "timeout_seconds": 10}
    )
    assert payload["status"] == "succeeded"
    assert payload["timed_out"] is False
    assert [delay for delay in sleep_calls if delay > 0] == [2.0]


@pytest.mark.asyncio
async def test_wait_for_run_falls_back_when_pubsub_disconnects_mid_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_wait_for_run cleans up pubsub and falls back to polling on mid-wait error."""
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    run_id = uuid.uuid4()

    running_run = ToolRun(
        id=run_id,
        session_id=session_id,
        tool_name="upscale",
        status="running",
        progress=0.5,
    )
    done_run = ToolRun(
        id=run_id,
        session_id=session_id,
        tool_name="upscale",
        status="succeeded",
        progress=1.0,
    )
    states = [running_run, running_run, done_run]
    db = AsyncMock()

    async def _fake_execute(_stmt: object) -> MagicMock:
        await asyncio.sleep(0)
        res = MagicMock()
        res.scalar_one_or_none.return_value = states.pop(0) if states else done_run
        return res

    db.execute.side_effect = _fake_execute

    pubsub_events: list[str] = []

    class _DroppingPubSub:
        async def subscribe(self, channel: str) -> None:
            pubsub_events.append(f"sub:{channel}")

        async def get_message(
            self,
            *,
            ignore_subscribe_messages: bool = True,
            timeout: float = 0.0,
        ) -> dict[str, object] | None:
            _ = ignore_subscribe_messages, timeout
            pubsub_events.append("get_message_error")
            raise ConnectionError("redis connection dropped mid-wait")

        async def unsubscribe(self, channel: str) -> None:
            pubsub_events.append(f"unsub:{channel}")

        async def aclose(self) -> None:
            pubsub_events.append("closed")

    fake_redis = MagicMock()
    fake_redis.pubsub.return_value = _DroppingPubSub()
    monkeypatch.setattr(mcp_server, "get_redis_client", lambda: fake_redis)

    sleep_calls: list[float] = []
    monkeypatch.setattr(
        mcp_server.asyncio,
        "sleep",
        AsyncMock(side_effect=sleep_calls.append),
    )

    payload = await mcp_server._wait_for_run(
        db, user_id, {"run_id": str(run_id), "timeout_seconds": 10}
    )
    assert payload["status"] == "succeeded"
    assert payload["timed_out"] is False
    assert f"sub:session:{session_id}:events" in pubsub_events
    assert "get_message_error" in pubsub_events
    assert f"unsub:session:{session_id}:events" in pubsub_events
    assert "closed" in pubsub_events
    assert [delay for delay in sleep_calls if delay > 0] == [2.0]


@pytest.mark.asyncio
async def test_pat_auth_caches_locally_and_in_redis_and_invalidates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PatAuthASGI caches PAT in local+Redis (60s), throttles touch, and evicts."""
    from app.services.token_svc import hash_token

    mcp_server.clear_pat_cache()
    user_id = uuid.uuid4()
    raw_token = "ast_cached_test_token_123"
    token_hash = hash_token(raw_token)
    user = User(
        id=user_id,
        email="pat-cache@example.com",
        created_at=datetime.now(UTC),
        is_active=True,
    )

    store: dict[str, str] = {}
    ttls: dict[str, int] = {}

    class _FakeCacheRedis:
        async def get(self, key: str) -> bytes | None:
            await asyncio.sleep(0)
            val = store.get(key)
            return val.encode("utf-8") if val is not None else None

        async def set(
            self, key: str, value: str, *, nx: bool = False, ex: int = 0
        ) -> bool:
            await asyncio.sleep(0)
            if nx and key in store:
                return False
            store[key] = value
            ttls[key] = ex
            return True

        async def delete(self, key: str) -> int:
            await asyncio.sleep(0)
            return 1 if store.pop(key, None) is not None else 0

    auth_calls = 0

    async def _fake_authenticate(_db: object, token: str) -> User | None:
        nonlocal auth_calls
        await asyncio.sleep(0)
        auth_calls += 1
        return user if token == raw_token else None

    @asynccontextmanager
    async def _fake_session_factory() -> AsyncGenerator[AsyncMock]:
        await asyncio.sleep(0)
        yield AsyncMock()

    monkeypatch.setattr(
        mcp_server, "_get_cache_redis_client", lambda: _FakeCacheRedis()
    )
    monkeypatch.setattr(mcp_server, "authenticate_token", _fake_authenticate)
    monkeypatch.setattr(mcp_server, "async_session_factory", _fake_session_factory)

    async def _ok_downstream(_scope: object, _receive: object, send: object) -> None:
        send_fn = cast("Any", send)
        await send_fn({"type": "http.response.start", "status": 200, "headers": []})
        await send_fn({"type": "http.response.body", "body": b"ok"})

    authed_app = mcp_server.PatAuthASGI(_ok_downstream)
    transport = httpx.ASGITransport(app=authed_app)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost"
        ) as client:
            r1 = await client.post(
                "/mcp", headers={"Authorization": f"Bearer {raw_token}"}
            )
            r2 = await client.post(
                "/mcp", headers={"Authorization": f"Bearer {raw_token}"}
            )
            assert r1.status_code == 200
            assert r2.status_code == 200
            assert auth_calls == 1
            assert store[f"auth:pat:{token_hash}"] == str(user_id)
            assert ttls[f"auth:pat:{token_hash}"] == 60
            assert ttls[f"auth:pat_touch:{token_hash}"] == 300

            await mcp_server.invalidate_pat_cache(token_hash)
            assert f"auth:pat:{token_hash}" not in store
            r3 = await client.post(
                "/mcp", headers={"Authorization": f"Bearer {raw_token}"}
            )
            assert r3.status_code == 200
            assert auth_calls == 2
    finally:
        mcp_server.clear_pat_cache()


@pytest.mark.asyncio
async def test_mcp_security_dns_rebinding_protection_and_standalone_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Standalone MCP ASGI app exposes /health and enforces DNS rebinding allowlist."""
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "mcp.internal:*,localhost:*")
    app = mcp_server.create_mcp_asgi_app()
    manager = app.state.mcp_session_manager
    sec = manager.security_settings
    assert sec is not None
    assert sec.enable_dns_rebinding_protection is True
    assert sec.allowed_hosts == ["mcp.internal:*", "localhost:*"]

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://localhost"
    ) as client:
        health = await client.get("/health")
        assert health.status_code == status.HTTP_200_OK
        assert health.json()["status"] == "ok"

        unauth = await client.post("/mcp/", json={"jsonrpc": "2.0"})
        assert unauth.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.asyncio
async def test_pat_revocation_via_redis_eviction_immediately_rejects_mcp(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Evicting auth:pat:<hash> in Redis immediately rejects revoked MCP PATs."""
    from app.services.token_svc import hash_token

    mcp_server.clear_pat_cache()
    user_id = uuid.uuid4()
    raw_token = "ast_revoke_immediate_test_456"
    token_hash = hash_token(raw_token)
    user = User(
        id=user_id,
        email="pat-revoke@example.com",
        created_at=datetime.now(UTC),
        is_active=True,
    )
    revoked = False
    store: dict[str, str] = {}

    class _FakeCacheRedis:
        async def get(self, key: str) -> bytes | None:
            await asyncio.sleep(0)
            val = store.get(key)
            return val.encode("utf-8") if val is not None else None

        async def set(
            self, key: str, value: str, *, nx: bool = False, ex: int = 0
        ) -> bool:
            _ = ex
            await asyncio.sleep(0)
            if nx and key in store:
                return False
            store[key] = value
            return True

        async def delete(self, key: str) -> int:
            await asyncio.sleep(0)
            return 1 if store.pop(key, None) is not None else 0

    async def _fake_authenticate(_db: object, token: str) -> User | None:
        await asyncio.sleep(0)
        if revoked or token != raw_token:
            return None
        return user

    @asynccontextmanager
    async def _fake_session_factory() -> AsyncGenerator[AsyncMock]:
        await asyncio.sleep(0)
        yield AsyncMock()

    monkeypatch.setattr(
        mcp_server, "_get_cache_redis_client", lambda: _FakeCacheRedis()
    )
    monkeypatch.setattr(mcp_server, "authenticate_token", _fake_authenticate)
    monkeypatch.setattr(mcp_server, "async_session_factory", _fake_session_factory)

    async def _ok_downstream(_scope: object, _receive: object, send: object) -> None:
        send_fn = cast("Any", send)
        await send_fn({"type": "http.response.start", "status": 200, "headers": []})
        await send_fn({"type": "http.response.body", "body": b"ok"})

    authed_app = mcp_server.PatAuthASGI(_ok_downstream)
    transport = httpx.ASGITransport(app=authed_app)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost"
        ) as client:
            r1 = await client.post(
                "/mcp", headers={"Authorization": f"Bearer {raw_token}"}
            )
            assert r1.status_code == status.HTTP_200_OK

            # Simulate DELETE /api/auth/tokens/{id}: mark revoked in DB and
            # delete only the Redis key (without local cache eviction).
            revoked = True
            store.pop(f"auth:pat:{token_hash}", None)

            r2 = await client.post(
                "/mcp", headers={"Authorization": f"Bearer {raw_token}"}
            )
            assert r2.status_code == status.HTTP_401_UNAUTHORIZED
            assert r2.json()["error_code"] == "auth.invalid_token"
    finally:
        mcp_server.clear_pat_cache()


def test_format_terminal_run_payload_falls_back_to_result_data_revision() -> None:
    """wait_for_run falls back to result_data['new_revision_id'] when unset."""
    rev_id = str(uuid.uuid4())
    run = ToolRun(
        id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        tool_name="decompose_layers",
        status="succeeded",
        progress=100,
        output_revision_id=None,
        result_data={"new_revision_id": rev_id, "text_count": 1},
    )
    payload = mcp_server._format_terminal_run_payload(run)
    assert payload["new_revision_id"] == rev_id
    assert payload["status"] == "succeeded"
    assert payload["timed_out"] is False
