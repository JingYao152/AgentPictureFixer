"""Tests for multi-branch revision trees, checkout, and lock-safe numbering."""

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
from app.core.errors import ErrorCode
from app.main import app
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.user import User
from app.schemas.layer_doc import LayerDocument
from app.services.revision_svc import (
    NoPriorRevisionError,
    commit_revision,
    fork_revision_branch,
    list_recent_revision_summaries,
    list_revisions_metadata,
    revert_to_revision,
)
from tests.test_revision_sync import _FakeRevisionDB


def _build_five_revision_session(
    user_id: uuid.UUID,
) -> tuple[EditSession, list[Revision]]:
    """Build a session with linear main revisions #0..#4.

    Returns:
        Session and ordered revisions [#0, #1, #2, #3, #4].
    """
    session_id = uuid.uuid4()
    now = datetime.now(UTC)
    revs: list[Revision] = []
    parent_id: uuid.UUID | None = None
    for idx in range(5):
        rev = Revision(
            id=uuid.uuid4(),
            session_id=session_id,
            revision_number=idx,
            parent_revision_id=parent_id,
            branch_name="main",
            is_branch_root=False,
            document=LayerDocument(
                canvas_width=100 + idx * 10, canvas_height=100
            ).model_dump(mode="json"),
            action_summary=f"Step {idx}",
            created_at=now,
        )
        revs.append(rev)
        parent_id = rev.id

    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Branching Session",
        current_revision_id=revs[-1].id,
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )
    return session, revs


@pytest.mark.asyncio
async def test_fork_branch_from_historical_revision_and_commit_without_collision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Forking #1 while main is at #4 creates #5 and subsequent edit allocates #6."""
    now = datetime.now(UTC)
    user = User(
        id=uuid.uuid4(),
        email="branch@example.com",
        password_hash="hash",
        created_at=now,
    )
    session, revs = _build_five_revision_session(user.id)
    db = _FakeRevisionDB([session], revs)
    publish_mock = AsyncMock()
    monkeypatch.setattr("app.api.sessions.publish_revision_updated", publish_mock)

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            fork_resp = await client.post(
                f"/api/sessions/{session.id}/revisions/{revs[1].id}/branch",
                json={"branch_name": "warm-tone"},
            )
            assert fork_resp.status_code == status.HTTP_201_CREATED
            fork_body = fork_resp.json()
            fork_rev = fork_body["current_revision"]
            assert fork_rev["revision_number"] == 5
            assert fork_rev["parent_revision_id"] == str(revs[1].id)
            assert fork_rev["branch_name"] == "warm-tone"
            assert fork_rev["is_branch_root"] is True
            assert fork_body["document"]["canvas_width"] == 110
            assert publish_mock.await_count == 1

            # Subsequent edit on warm-tone allocates #6 without colliding with #2-#4
            next_rev = await commit_revision(
                cast("Any", db),
                session_id=session.id,
                base_revision_id=uuid.UUID(fork_rev["id"]),
                document=LayerDocument(canvas_width=222, canvas_height=100),
                action_summary="Warm tone edit",
            )
            assert next_rev.revision_number == 6
            assert next_rev.branch_name == "warm-tone"
            assert next_rev.is_branch_root is False
            assert next_rev.parent_revision_id == uuid.UUID(fork_rev["id"])

            # Main revisions #2-#4 are preserved intact
            tree_resp = await client.get(f"/api/sessions/{session.id}/revisions/tree")
            assert tree_resp.status_code == status.HTTP_200_OK
            tree = tree_resp.json()
            assert tree["active_branch"] == "warm-tone"
            assert tree["active_revision_id"] == str(next_rev.id)
            assert {b["name"] for b in tree["branches"]} == {"main", "warm-tone"}
            node_nums = [n["revision_number"] for n in tree["nodes"]]
            assert node_nums == [0, 1, 2, 3, 4, 5, 6]
            node_1 = next(n for n in tree["nodes"] if n["revision_number"] == 1)
            assert set(node_1["children_ids"]) == {str(revs[2].id), fork_rev["id"]}
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_fork_branch_rejects_blank_or_whitespace_name() -> None:
    """Blank or whitespace-only branch_name fails with 422 revision.branch_invalid."""
    now = datetime.now(UTC)
    user = User(
        id=uuid.uuid4(),
        email="invalid-branch@example.com",
        password_hash="hash",
        created_at=now,
    )
    session, revs = _build_five_revision_session(user.id)
    db = _FakeRevisionDB([session], revs)

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            for bad_name in ("", "   ", "\t\n"):
                resp = await client.post(
                    f"/api/sessions/{session.id}/revisions/{revs[1].id}/branch",
                    json={"branch_name": bad_name},
                )
                assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
                assert resp.json()["error_code"] == ErrorCode.REVISION_BRANCH_INVALID
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_fork_branch_rejects_control_chars_reserved_main_and_duplicate() -> None:
    """Control chars, reserved 'main', and duplicate names all return 422."""
    now = datetime.now(UTC)
    user = User(
        id=uuid.uuid4(),
        email="branch-validation@example.com",
        password_hash="hash",
        created_at=now,
    )
    session, revs = _build_five_revision_session(user.id)
    db = _FakeRevisionDB([session], revs)

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            for invalid_name in (
                "bad\x00name",
                "bad\x07bell",
                "line\nbreak",
                "main",
                "  main  ",
            ):
                resp = await client.post(
                    f"/api/sessions/{session.id}/revisions/{revs[1].id}/branch",
                    json={"branch_name": invalid_name},
                )
                assert resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
                assert resp.json()["error_code"] == ErrorCode.REVISION_BRANCH_INVALID

            first_ok = await client.post(
                f"/api/sessions/{session.id}/revisions/{revs[1].id}/branch",
                json={"branch_name": "cool-tone"},
            )
            assert first_ok.status_code == status.HTTP_201_CREATED

            dup_resp = await client.post(
                f"/api/sessions/{session.id}/revisions/{revs[2].id}/branch",
                json={"branch_name": "cool-tone"},
            )
            assert dup_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
            assert dup_resp.json()["error_code"] == ErrorCode.REVISION_BRANCH_INVALID
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_implicit_undo_stops_at_branch_root() -> None:
    """Implicit undo stops at is_branch_root=True without reverting onto main."""
    user_id = uuid.uuid4()
    session, revs = _build_five_revision_session(user_id)
    db = cast("Any", _FakeRevisionDB([session], revs))

    branch_root = await fork_revision_branch(
        db,
        session_id=session.id,
        source_revision_id=revs[1].id,
        branch_name="warm-tone",
    )
    assert branch_root.is_branch_root is True

    # At branch root: implicit undo raises NoPriorRevisionError
    with pytest.raises(NoPriorRevisionError, match="branch root"):
        await revert_to_revision(db, session_id=session.id)

    # Commit one edit on warm-tone, then undo once back to branch_root, then stop
    child = await commit_revision(
        db,
        session_id=session.id,
        base_revision_id=branch_root.id,
        document=LayerDocument(canvas_width=333, canvas_height=100),
        action_summary="Warm edit",
    )
    assert child.branch_name == "warm-tone"

    undone = await revert_to_revision(db, session_id=session.id)
    assert undone.branch_name == "warm-tone"
    assert undone.document["canvas_width"] == 110

    with pytest.raises(NoPriorRevisionError, match="branch root"):
        await revert_to_revision(db, session_id=session.id)


@pytest.mark.asyncio
async def test_checkout_and_subsequent_edit_allocates_max_plus_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Checkout keeps #2..#4 and subsequent commit allocates #5 collision-free."""
    now = datetime.now(UTC)
    user = User(
        id=uuid.uuid4(),
        email="checkout@example.com",
        password_hash="hash",
        created_at=now,
    )
    session, revs = _build_five_revision_session(user.id)
    db = _FakeRevisionDB([session], revs)
    publish_mock = AsyncMock()
    monkeypatch.setattr("app.api.sessions.publish_revision_updated", publish_mock)

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            # Optimistic concurrency mismatch returns 409
            conflict_resp = await client.post(
                f"/api/sessions/{session.id}/revisions/{revs[1].id}/checkout",
                json={"expected_revision_id": str(revs[0].id)},
            )
            assert conflict_resp.status_code == status.HTTP_409_CONFLICT
            assert (
                conflict_resp.json()["error_code"]
                == ErrorCode.SESSION_REVISION_CONFLICT
            )

            # Valid checkout to #1
            checkout_resp = await client.post(
                f"/api/sessions/{session.id}/revisions/{revs[1].id}/checkout",
                json={"expected_revision_id": str(revs[4].id)},
            )
            assert checkout_resp.status_code == status.HTTP_200_OK
            assert checkout_resp.json()["current_revision_id"] == str(revs[1].id)
            assert publish_mock.await_count == 1

            # Subsequent commit allocates #5 (not #2!)
            new_rev = await commit_revision(
                cast("Any", db),
                session_id=session.id,
                base_revision_id=revs[1].id,
                document=LayerDocument(canvas_width=555, canvas_height=100),
                action_summary="Edit after checkout",
            )
            assert new_rev.revision_number == 5
            assert new_rev.parent_revision_id == revs[1].id
            # Revisions #2-#4 still exist
            assert {r.revision_number for r in db.revisions.values()} == {
                0,
                1,
                2,
                3,
                4,
                5,
            }
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_explicit_cross_branch_revert_stays_on_active_branch() -> None:
    """Explicit target revert appends onto the active branch."""
    user_id = uuid.uuid4()
    session, revs = _build_five_revision_session(user_id)
    db = cast("Any", _FakeRevisionDB([session], revs))

    branch_root = await fork_revision_branch(
        db,
        session_id=session.id,
        source_revision_id=revs[1].id,
        branch_name="cool-tone",
    )
    reverted = await revert_to_revision(
        db, session_id=session.id, target_revision_id=revs[0].id
    )
    assert reverted.branch_name == "cool-tone"
    assert reverted.is_branch_root is False
    assert reverted.parent_revision_id == branch_root.id
    assert reverted.document["canvas_width"] == 100

    # Implicit undo after cross-branch revert steps back to branch_root
    undone = await revert_to_revision(db, session_id=session.id)
    assert undone.branch_name == "cool-tone"
    assert undone.document["canvas_width"] == 110
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_metadata_and_recent_summaries_defer_document_column() -> None:
    """Metadata list and recent summaries compile SQL without Revision.document."""
    user_id = uuid.uuid4()
    session, revs = _build_five_revision_session(user_id)
    captured_sql: list[str] = []

    class _SpyRevisionDB(_FakeRevisionDB):
        async def execute(self, stmt: object) -> MagicMock:
            captured_sql.append(str(stmt))
            return await super().execute(stmt)

    spy_db = _SpyRevisionDB([session], revs)

    meta = await list_revisions_metadata(cast("Any", spy_db), session.id)
    assert [r.revision_number for r in meta] == [4, 3, 2, 1, 0]
    assert "revisions.document" not in captured_sql[-1]

    recent = await list_recent_revision_summaries(
        cast("Any", spy_db), session.id, limit=2
    )
    assert [r.revision_number for r in recent] == [4, 3]
    assert "revisions.document" not in captured_sql[-1]
    assert "limit" in captured_sql[-1].lower()
