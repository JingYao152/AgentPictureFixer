"""Revision optimistic-concurrency and asset authorization regression tests."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock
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
from app.schemas.layer_doc import LayerDocument, LayerNode
from app.services.revision_svc import (
    REVERT_SUMMARY_PREFIX,
    NoPriorRevisionError,
    RevisionConflictError,
    RevisionMissingError,
    commit_revision,
    list_revisions,
    revert_to_revision,
)
from app.worker.worker import (
    _commit_new_revision,
    _load_all_asset_bytes,
    _WorkerContext,
)


def _session_with_revision(
    user_id: uuid.UUID,
) -> tuple[EditSession, Revision]:
    """Build a session plus its current revision.

    Returns:
        Session and revision pair.
    """
    session_id = uuid.uuid4()
    revision = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=0,
        document=LayerDocument(canvas_width=64, canvas_height=64).model_dump(
            mode="json"
        ),
        created_at=datetime.now(UTC),
    )
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Revision Session",
        current_revision_id=revision.id,
        candidate_asset_ids=[],
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    return session, revision


@pytest.mark.asyncio
async def test_commit_revision_with_matching_base_advances_session() -> None:
    """A matching base creates exactly one next revision."""
    user_id = uuid.uuid4()
    session, revision = _session_with_revision(user_id)
    db = AsyncMock()
    db.get.side_effect = lambda entity, pk, **kwargs: (
        session if entity is EditSession else revision if entity is Revision else None
    )
    max_result = MagicMock()
    max_result.scalar_one.return_value = revision.revision_number
    db.execute.return_value = max_result
    added: list[Any] = []
    db.add = MagicMock(side_effect=added.append)

    new_revision = await commit_revision(
        db,
        session_id=session.id,
        base_revision_id=revision.id,
        document=LayerDocument(canvas_width=128, canvas_height=64),
        action_summary="Resize",
    )

    assert new_revision.revision_number == 1
    assert new_revision.parent_revision_id == revision.id
    assert session.current_revision_id == new_revision.id
    assert added == [new_revision]


@pytest.mark.asyncio
async def test_commit_revision_with_stale_base_does_not_write() -> None:
    """A stale base is rejected before any revision is added."""
    user_id = uuid.uuid4()
    session, revision = _session_with_revision(user_id)
    newer = Revision(
        id=uuid.uuid4(),
        session_id=session.id,
        revision_number=1,
        parent_revision_id=revision.id,
        document=revision.document,
        created_at=datetime.now(UTC),
    )
    session.current_revision_id = newer.id
    db = AsyncMock()
    db.get.side_effect = lambda entity, pk, **kwargs: (
        session if entity is EditSession else newer if entity is Revision else None
    )
    db.add = MagicMock()

    with pytest.raises(RevisionConflictError) as exc_info:
        await commit_revision(
            db,
            session_id=session.id,
            base_revision_id=revision.id,
            document=LayerDocument(canvas_width=1, canvas_height=1),
            action_summary="Stale write",
        )

    assert exc_info.value.current_revision_id == newer.id
    db.add.assert_not_called()
    assert session.current_revision_id == newer.id


@pytest.mark.asyncio
async def test_patch_session_with_stale_base_returns_conflict() -> None:
    """The API maps a stale document update to 409 with a stable code."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    session, revision = _session_with_revision(user_id)
    newer = Revision(
        id=uuid.uuid4(),
        session_id=session.id,
        revision_number=1,
        parent_revision_id=revision.id,
        document=revision.document,
        created_at=now,
    )
    session.current_revision_id = newer.id
    user = User(
        id=user_id,
        email="{{EMAIL_b7m2q9xk}}",
        password_hash="hash",
        created_at=now,
    )
    db = AsyncMock()
    db.get.side_effect = lambda entity, pk, **kwargs: (
        session if entity is EditSession else newer if entity is Revision else None
    )
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.patch(
                f"/api/sessions/{session.id}",
                json={
                    "document": LayerDocument(
                        canvas_width=10, canvas_height=10
                    ).model_dump(),
                    "base_revision_id": str(revision.id),
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == status.HTTP_409_CONFLICT
    body = response.json()
    assert body["error_code"] == "session.revision_conflict"
    assert body["params"]["current_revision_id"] == str(newer.id)


@pytest.mark.asyncio
async def test_session_asset_endpoint_serves_document_reference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A worker-created asset referenced by the current document is readable."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    session, revision = _session_with_revision(user_id)
    asset_id = uuid.uuid4()
    document = LayerDocument(
        canvas_width=64,
        canvas_height=64,
        layers=[
            LayerNode(
                id="layer_worker",
                name="Worker Layer",
                kind="raster",
                asset_id=asset_id,
                z_index=0,
            )
        ],
    )
    revision.document = document.model_dump(mode="json")
    asset = Asset(
        id=asset_id,
        user_id=user_id,
        storage_key="asset.png",
        mime_type="image/png",
        width=64,
        height=64,
        file_size=4,
        has_alpha=True,
    )

    async def read_file_bytes(_key: str) -> bytes:
        await asyncio.sleep(0)
        return b"png!"

    monkeypatch.setattr(
        "app.api.sessions.storage_service.read_file_bytes", read_file_bytes
    )
    user = User(
        id=user_id,
        email="{{EMAIL_9r4k2m7p}}",
        password_hash="hash",
        created_at=now,
    )
    db = AsyncMock()

    def mock_get(entity: type[object], pk: object, **kwargs: object) -> object | None:
        if entity is EditSession and pk == session.id:
            return session
        if entity is Revision and pk == revision.id:
            return revision
        if entity is Asset and pk == asset_id:
            return asset
        return None

    db.get.side_effect = mock_get
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            found = await client.get(f"/api/sessions/{session.id}/assets/{asset_id}")
            missing = await client.get(
                f"/api/sessions/{session.id}/assets/{uuid.uuid4()}"
            )
    finally:
        app.dependency_overrides.clear()

    assert found.status_code == status.HTTP_200_OK
    assert missing.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.asyncio
async def test_worker_completion_with_stale_base_raises_conflict() -> None:
    """A worker finishing against an advanced document must not write."""
    user_id = uuid.uuid4()
    session, revision = _session_with_revision(user_id)
    newer = Revision(
        id=uuid.uuid4(),
        session_id=session.id,
        revision_number=1,
        parent_revision_id=revision.id,
        document=revision.document,
        created_at=datetime.now(UTC),
    )
    session.current_revision_id = newer.id
    tool_run = ToolRun(
        id=uuid.uuid4(),
        session_id=session.id,
        tool_name="remove_background",
        input_params={},
        status="running",
        progress=50,
    )
    db = AsyncMock()
    db.get.side_effect = lambda entity, pk, **kwargs: (
        session if entity is EditSession else newer if entity is Revision else None
    )
    lock_result = MagicMock()
    lock_result.scalar_one_or_none.return_value = tool_run
    db.execute.return_value = lock_result
    ctx = _WorkerContext(
        db=db,
        storage=cast("Any", AsyncMock()),
        redis=cast("Any", AsyncMock()),
        provider=cast("Any", AsyncMock()),
        session=session,
        doc=LayerDocument(canvas_width=64, canvas_height=64),
        current_rev=revision,
        run_uuid=tool_run.id,
        session_id=str(session.id),
        tool_run_id=str(tool_run.id),
        tool_name="remove_background",
        input_params={},
        tool_run=tool_run,
        started_at=datetime.now(UTC),
    )

    with pytest.raises(RevisionConflictError):
        await _commit_new_revision(ctx, "Remove background")

    assert session.current_revision_id == newer.id


@pytest.mark.asyncio
async def test_worker_asset_loading_rejects_other_owner() -> None:
    """Worker input loading ignores an asset owned by another user."""
    owner_id = uuid.uuid4()
    asset = Asset(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        storage_key="other.png",
        mime_type="image/png",
        width=8,
        height=8,
        file_size=8,
        has_alpha=False,
    )
    document = LayerDocument(
        canvas_width=8,
        canvas_height=8,
        layers=[
            LayerNode(
                id="layer_1",
                name="Other",
                kind="raster",
                asset_id=asset.id,
                z_index=0,
            )
        ],
    )
    db = AsyncMock()
    db.get.return_value = asset
    storage = AsyncMock()

    loaded = await _load_all_asset_bytes(db, storage, document, owner_id)

    assert loaded == {}
    storage.read_file_bytes.assert_not_called()


class _FakeRevisionDB:
    """Minimal in-memory AsyncSession stand-in for revision history tests."""

    def __init__(
        self,
        sessions: list[EditSession],
        revisions: list[Revision],
    ) -> None:
        self.sessions = {s.id: s for s in sessions}
        self.revisions = {r.id: r for r in revisions}

    async def get(
        self, entity: type[object], pk: object, **_kwargs: object
    ) -> object | None:
        await asyncio.sleep(0)
        if not isinstance(pk, uuid.UUID):
            return None
        if entity is EditSession:
            return self.sessions.get(pk)
        if entity is Revision:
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

    async def scalar(self, stmt: object) -> object | None:
        await asyncio.sleep(0)
        params = cast("Any", stmt).compile().params
        session_id = params.get("session_id_1")
        branch_name = params.get("branch_name_1")
        matching = [
            rev
            for rev in self.revisions.values()
            if (session_id is None or rev.session_id == session_id)
            and (branch_name is None or (rev.branch_name or "main") == branch_name)
        ]
        if branch_name is not None:
            return 1 if matching else None
        return matching[0] if matching else None

    async def execute(self, stmt: object) -> MagicMock:
        await asyncio.sleep(0)
        compiled = cast("Any", stmt).compile()
        params = compiled.params
        session_id = params.get("session_id_1")
        matching = [
            rev
            for rev in self.revisions.values()
            if session_id is None or rev.session_id == session_id
        ]
        matching.sort(
            key=lambda rev: (rev.revision_number, rev.created_at), reverse=True
        )
        limit_val = params.get("param_1")
        if isinstance(limit_val, int) and "limit" in str(stmt).lower():
            matching = matching[:limit_val]
        result = MagicMock()
        stmt_sql = str(stmt)
        if "max(" in stmt_sql.lower():
            max_num = max((rev.revision_number for rev in matching), default=-1)
            result.scalar_one.return_value = max_num
        elif "revision_number_1" in params:
            target_num = params["revision_number_1"]
            found = next(
                (rev for rev in matching if rev.revision_number == target_num), None
            )
            result.scalar_one_or_none.return_value = found
        else:
            result.scalars.return_value.all.return_value = matching
        return result


def _build_revision_chain(
    user_id: uuid.UUID,
) -> tuple[EditSession, list[Revision]]:
    """Create a session with R0 -> R1 -> R2 revisions.

    Returns:
        Session and ordered revision list.
    """
    session_id = uuid.uuid4()
    now = datetime.now(UTC)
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
        action_summary="Resize 200",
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
        action_summary="Resize 300",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="History Session",
        current_revision_id=r2.id,
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )
    return session, [r0, r1, r2]


@pytest.mark.asyncio
async def test_list_revisions_orders_newest_first() -> None:
    """list_revisions returns revisions ordered by descending revision_number."""
    session, revs = _build_revision_chain(uuid.uuid4())
    db = cast("Any", _FakeRevisionDB([session], revs))

    listed = await list_revisions(db, session.id)

    assert [rev.revision_number for rev in listed] == [2, 1, 0]


@pytest.mark.asyncio
async def test_revert_consecutive_undo_does_not_ping_pong() -> None:
    """Consecutive undo calls step R2 -> R1 -> R0 without bouncing back to R2."""
    session, revs = _build_revision_chain(uuid.uuid4())
    db = cast("Any", _FakeRevisionDB([session], revs))

    # First undo: R2 -> R1 (creates R3)
    r3 = await revert_to_revision(db, session_id=session.id)
    assert r3.revision_number == 3
    assert r3.parent_revision_id == revs[2].id
    assert r3.action_summary == f"{REVERT_SUMMARY_PREFIX}1"
    assert r3.document["canvas_width"] == 200
    assert session.current_revision_id == r3.id

    # Second undo: R3 -> R0 (creates R4), NOT back to R2
    r4 = await revert_to_revision(db, session_id=session.id)
    assert r4.revision_number == 4
    assert r4.parent_revision_id == r3.id
    assert r4.action_summary == f"{REVERT_SUMMARY_PREFIX}0"
    assert r4.document["canvas_width"] == 100
    assert session.current_revision_id == r4.id

    # Third undo at effective R0 fails cleanly
    with pytest.raises(NoPriorRevisionError, match="initial revision"):
        await revert_to_revision(db, session_id=session.id)


@pytest.mark.asyncio
async def test_revert_by_number_missing_raises() -> None:
    """Reverting to a non-existent revision number raises RevisionMissingError."""
    session, revs = _build_revision_chain(uuid.uuid4())
    db = cast("Any", _FakeRevisionDB([session], revs))

    with pytest.raises(RevisionMissingError):
        await revert_to_revision(db, session_id=session.id, target_revision_number=99)


@pytest.mark.asyncio
async def test_list_and_revert_revisions_endpoints() -> None:
    """GET /revisions lists history and POST /revert appends a forward revision."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    user = User(
        id=user_id,
        email="revisions@example.com",
        password_hash="hash",
        created_at=now,
    )
    session, revs = _build_revision_chain(user_id)
    other_session, other_revs = _build_revision_chain(user_id)
    db = _FakeRevisionDB([session, other_session], [*revs, *other_revs])

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            list_resp = await client.get(f"/api/sessions/{session.id}/revisions")
            assert list_resp.status_code == status.HTTP_200_OK
            items = list_resp.json()
            assert [item["revision_number"] for item in items] == [2, 1, 0]
            assert items[0]["action_summary"] == "Resize 300"

            # Cross-session revision revert must fail with session.revision_missing
            cross_resp = await client.post(
                f"/api/sessions/{session.id}/revisions/{other_revs[0].id}/revert"
            )
            assert cross_resp.status_code == status.HTTP_404_NOT_FOUND
            assert cross_resp.json()["error_code"] == "session.revision_missing"
            assert session.current_revision_id == revs[2].id

            # Valid revert to R0 appends R3 and preserves R0..R2
            revert_resp = await client.post(
                f"/api/sessions/{session.id}/revisions/{revs[0].id}/revert"
            )
            assert revert_resp.status_code == status.HTTP_200_OK
            body = revert_resp.json()
            assert body["current_revision"]["revision_number"] == 3
            assert (
                body["current_revision"]["action_summary"]
                == f"{REVERT_SUMMARY_PREFIX}0"
            )
            assert body["document"]["canvas_width"] == 100
            assert body["original_document"]["canvas_width"] == 100

            after_list = await client.get(f"/api/sessions/{session.id}/revisions")
            assert [item["revision_number"] for item in after_list.json()] == [
                3,
                2,
                1,
                0,
            ]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_revert_endpoint_maps_conflict_to_409(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /revisions/{id}/revert maps RevisionConflictError to HTTP 409."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    user = User(
        id=user_id,
        email="conflict@example.com",
        password_hash="hash",
        created_at=now,
    )
    session, revs = _build_revision_chain(user_id)
    db = _FakeRevisionDB([session], revs)

    async def raise_conflict(*_args: object, **_kwargs: object) -> Revision:
        await asyncio.sleep(0)
        raise RevisionConflictError(revs[1].id, revs[2].id)

    monkeypatch.setattr("app.api.sessions.revert_to_revision", raise_conflict)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session.id}/revisions/{revs[0].id}/revert"
            )
            assert resp.status_code == status.HTTP_409_CONFLICT
            assert resp.json()["error_code"] == "session.revision_conflict"
    finally:
        app.dependency_overrides.clear()
