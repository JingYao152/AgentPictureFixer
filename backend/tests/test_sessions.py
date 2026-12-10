"""Integration tests for edit session API endpoints."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import json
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
from app.services.asset_access_svc import get_session_allowed_asset_ids


@pytest.fixture(autouse=True)
def _admit_session_execution(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep endpoint tests independent of the live session admission gate.

    Args:
        monkeypatch: Pytest patching helper.
    """
    monkeypatch.setattr("app.api.sessions.ensure_session_execution_slot", AsyncMock())


@pytest.mark.asyncio
async def test_health_check_endpoint() -> None:
    """Test health check route."""
    transport = httpx.ASGITransport(app=cast("Any", app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/health")
        assert resp.status_code == status.HTTP_200_OK
        assert resp.json()["message"] == "AI Photo Studio API is healthy"


@pytest.mark.asyncio
async def test_create_and_retrieve_session() -> None:
    """Test session creation with Revision 0 and retrieval."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="{{EMAIL_o19r9m10}}",
        password_hash="mock_hash",
        created_at=now,
    )

    mock_db = AsyncMock()
    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    session_id = uuid.uuid4()
    rev0_id = uuid.uuid4()

    def mock_session_refresh(inst: object) -> None:
        if isinstance(inst, EditSession):
            inst.id = session_id
            inst.created_at = now
            inst.updated_at = now
        elif isinstance(inst, Revision):
            inst.id = rev0_id
            inst.created_at = now

    mock_db.refresh.side_effect = mock_session_refresh

    transport = httpx.ASGITransport(app=cast("Any", app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Create session
        create_resp = await client.post(
            "/api/sessions",
            json={
                "title": "Summer Collection",
                "canvas_width": 1920,
                "canvas_height": 1080,
            },
        )
        assert create_resp.status_code == status.HTTP_201_CREATED
        body = create_resp.json()
        assert body["title"] == "Summer Collection"
        assert body["document"]["canvas_width"] == 1920
        assert body["current_revision"]["revision_number"] == 0

        # 2. List sessions
        mock_list_result = MagicMock()
        mock_session_obj = EditSession(
            id=session_id,
            user_id=user_id,
            title="Summer Collection",
            candidate_asset_ids=[],
            created_at=now,
            updated_at=now,
        )
        mock_list_result.scalars.return_value.all.return_value = [mock_session_obj]
        mock_db.execute.return_value = mock_list_result

        list_resp = await client.get("/api/sessions")
        assert list_resp.status_code == status.HTTP_200_OK
        list_items = list_resp.json()
        assert len(list_items) == 1
        assert list_items[0]["id"] == str(session_id)

        # 3. Get session by ID
        doc = LayerDocument(canvas_width=1920, canvas_height=1080)
        mock_rev_obj = Revision(
            id=rev0_id,
            session_id=session_id,
            revision_number=0,
            document=doc.model_dump(),
            created_at=now,
        )
        mock_list_result.scalar_one_or_none.return_value = mock_rev_obj

        def mock_get(
            entity_cls: type[object], pk: object, **kwargs: object
        ) -> object | None:
            if entity_cls == EditSession and pk == session_id:
                return mock_session_obj
            if entity_cls == Revision and pk == rev0_id:
                return mock_rev_obj
            return None

        mock_session_obj.current_revision_id = rev0_id
        mock_db.get.side_effect = mock_get

        get_resp = await client.get(f"/api/sessions/{session_id}")
        assert get_resp.status_code == status.HTTP_200_OK
        detail = get_resp.json()
        assert detail["id"] == str(session_id)
        assert detail["current_revision"]["revision_number"] == 0
        assert detail["document"]["canvas_width"] == 1920

    # Clean up overrides
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_upload_asset_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test image asset uploading, pyvips metadata extraction, and storage."""
    import pyvips

    from app.models.asset import Asset
    from app.services.storage_svc import storage_service

    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="{{EMAIL_7h36j47n}}",
        password_hash="hash",
        created_at=now,
    )

    mock_db = AsyncMock()
    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    def mock_asset_refresh(inst: object) -> None:
        if isinstance(inst, Asset):
            inst.created_at = now

    mock_db.refresh.side_effect = mock_asset_refresh

    # Generate real small test PNG using pyvips
    test_img = pyvips.Image.black(24, 16, bands=3)
    png_bytes = test_img.write_to_buffer(".png")

    saved_files: dict[str, bytes] = {}

    async def mock_save(key: str, data: bytes, content_type: str) -> None:
        del content_type
        await asyncio.sleep(0)
        saved_files[key] = data

    monkeypatch.setattr(storage_service, "save_file_bytes", mock_save)

    transport = httpx.ASGITransport(app=cast("Any", app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Upload valid image
        files = {"file": ("test.png", png_bytes, "image/png")}
        resp = await client.post("/api/assets/upload", files=files)
        assert resp.status_code == status.HTTP_201_CREATED
        body = resp.json()
        assert body["width"] == 24
        assert body["height"] == 16
        assert body["mime_type"] == "image/png"
        assert body["blurhash"] is not None
        assert len(saved_files) == 1

        # 2. Upload invalid MIME type
        invalid_files = {"file": ("test.txt", b"hello world", "text/plain")}
        err_resp = await client.post("/api/assets/upload", files=invalid_files)
        assert err_resp.status_code == status.HTTP_400_BAD_REQUEST

        # 3. Upload spoofed Content-Type (GIF bytes disguised as image/png)
        gif_bytes = bytes(test_img.write_to_buffer(".gif"))
        spoofed_files = {"file": ("spoofed.png", gif_bytes, "image/png")}
        spoof_resp = await client.post("/api/assets/upload", files=spoofed_files)
        assert spoof_resp.status_code == status.HTTP_400_BAD_REQUEST
        assert spoof_resp.json()["error_code"] == "upload.unsupported_type"
        assert len(saved_files) == 1

        # 4. Upload valid JPEG bytes with mismatched Content-Type: image/png
        jpg_bytes = bytes(test_img.write_to_buffer(".jpg"))
        mismatched_files = {"file": ("photo.png", jpg_bytes, "image/png")}
        mismatch_resp = await client.post("/api/assets/upload", files=mismatched_files)
        assert mismatch_resp.status_code == status.HTTP_201_CREATED
        mismatch_body = mismatch_resp.json()
        assert mismatch_body["mime_type"] == "image/jpeg"
        assert len(saved_files) == 2
        assert any(key.endswith(".jpg") for key in saved_files)

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_patch_and_delete_session() -> None:
    """Test session update (patching title & document snapshot) and deletion."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    rev0_id = uuid.uuid4()

    test_user = User(
        id=user_id,
        email="{{EMAIL_s4wupj17}}",
        password_hash="hash",
        created_at=now,
    )

    mock_session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Initial Title",
        current_revision_id=rev0_id,
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )
    doc0 = LayerDocument(canvas_width=800, canvas_height=600)
    mock_rev0 = Revision(
        id=rev0_id,
        session_id=session_id,
        revision_number=0,
        document=doc0.model_dump(),
        created_at=now,
    )

    mock_db = AsyncMock()
    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    def mock_get(
        entity_cls: type[object], pk: object, **kwargs: object
    ) -> object | None:
        if entity_cls == EditSession and pk == session_id:
            return mock_session
        if entity_cls == Revision and pk == rev0_id:
            return mock_rev0
        return None

    mock_db.get.side_effect = mock_get
    revision_result = MagicMock()
    revision_result.scalar_one_or_none.return_value = mock_rev0
    revision_result.scalar_one.return_value = mock_rev0.revision_number
    mock_db.execute.return_value = revision_result

    transport = httpx.ASGITransport(app=cast("Any", app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Patch session title and document
        updated_doc = LayerDocument(canvas_width=1200, canvas_height=900)
        patch_resp = await client.patch(
            f"/api/sessions/{session_id}",
            json={
                "title": "Renamed Title",
                "document": updated_doc.model_dump(),
                "base_revision_id": str(rev0_id),
                "action_summary": "Adjusted canvas size",
            },
        )
        assert patch_resp.status_code == status.HTTP_200_OK
        data = patch_resp.json()
        assert data["title"] == "Renamed Title"
        assert data["document"]["canvas_width"] == 1200
        assert data["current_revision"]["revision_number"] == 1

        # 2. Delete session
        del_resp = await client.delete(f"/api/sessions/{session_id}")
        assert del_resp.status_code == status.HTTP_204_NO_CONTENT
        mock_db.delete.assert_called_once_with(mock_session)

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_create_session_from_asset_persists_json_safe_document() -> None:
    """Revision 0 must be JSON-serializable when the base layer holds an asset UUID."""
    from app.models.asset import Asset

    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="{{EMAIL_lw8x2vqa}}",
        password_hash="mock_hash",
        created_at=now,
    )
    asset = Asset(
        id=asset_id,
        user_id=user_id,
        storage_key="uploads/base.png",
        mime_type="image/png",
        width=800,
        height=600,
        file_size=1024,
        has_alpha=False,
    )

    session_id = uuid.uuid4()
    rev0_id = uuid.uuid4()

    def mock_refresh(inst: object) -> None:
        if isinstance(inst, EditSession):
            inst.id = session_id
        elif isinstance(inst, Revision):
            inst.id = rev0_id
        for attr in ("created_at", "updated_at"):
            if hasattr(inst, attr):
                setattr(inst, attr, now)

    mock_db = AsyncMock()
    mock_db.get.return_value = asset
    mock_db.refresh.side_effect = mock_refresh
    execute_result = MagicMock()
    execute_result.scalars.return_value.all.return_value = [asset]
    mock_db.execute.return_value = execute_result

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                "/api/sessions",
                json={"title": "From Asset", "source_asset_id": str(asset_id)},
            )
            assert resp.status_code == status.HTTP_201_CREATED

        revision = next(
            call.args[0]
            for call in mock_db.add.call_args_list
            if isinstance(call.args[0], Revision)
        )
        # A raw UUID would raise on the JSONB encoder at commit time.
        assert json.loads(json.dumps(revision.document))
        assert revision.document["layers"][0]["asset_id"] == str(asset_id)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_execute_tool_rejects_unknown_or_sync() -> None:
    """execute_tool must reject unknown tools and SYNC_DOCUMENT tools with 422."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="test_tool@example.com",
        password_hash="hash",
        created_at=now,
    )
    mock_session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Session",
        created_at=now,
        updated_at=now,
    )
    mock_db = AsyncMock()
    mock_db.get.return_value = mock_session

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            # 1. Unknown tool
            resp1 = await client.post(
                f"/api/sessions/{session_id}/execute-tool",
                json={"tool_name": "non_existent_tool", "input_params": {}},
            )
            assert resp1.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
            assert resp1.json()["error_code"] == "request.validation_failed"

            # 2. Synchronous tool (crop_canvas)
            resp2 = await client.post(
                f"/api/sessions/{session_id}/execute-tool",
                json={
                    "tool_name": "crop_canvas",
                    "input_params": {"width": 100, "height": 100},
                },
            )
            assert resp2.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
            assert resp2.json()["error_code"] == "request.validation_failed"

        # Neither created a ToolRun in the database
        mock_db.add.assert_not_called()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_execute_tool_rejects_invalid_params() -> None:
    """execute_tool must reject invalid params against ToolSpec with 422."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="test_tool2@example.com",
        password_hash="hash",
        created_at=now,
    )
    mock_session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Session",
        created_at=now,
        updated_at=now,
    )
    mock_db = AsyncMock()
    mock_db.get.return_value = mock_session

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            # outpaint_and_upscale with target exceeding 8192
            resp = await client.post(
                f"/api/sessions/{session_id}/execute-tool",
                json={
                    "tool_name": "outpaint_and_upscale",
                    "input_params": {
                        "target_width": 5000,
                        "target_height": 2048,
                        "scale": 2.0,
                    },
                },
            )
            assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
            assert resp.json()["error_code"] == "request.validation_failed"

        mock_db.add.assert_not_called()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_execute_tool_enqueues_valid_async_tool() -> None:
    """Valid ASYNC_WORKER tool execution creates ToolRun and returns 202."""
    from unittest.mock import patch

    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="test_tool3@example.com",
        password_hash="hash",
        created_at=now,
    )
    mock_session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Session",
        created_at=now,
        updated_at=now,
    )
    mock_db = AsyncMock()
    mock_db.get.return_value = mock_session
    mock_db.scalar.return_value = 0

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        with patch(
            "app.services.queue_svc.QueueService.enqueue_tool_job",
            new_callable=AsyncMock,
            return_value="mock_job_123",
        ):
            transport = httpx.ASGITransport(app=cast("Any", app))
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                resp = await client.post(
                    f"/api/sessions/{session_id}/execute-tool",
                    json={
                        "tool_name": "remove_background",
                        "input_params": {},
                    },
                )
                assert resp.status_code == status.HTTP_202_ACCEPTED
                assert resp.json()["job_id"] == "mock_job_123"
                assert resp.json()["status"] == "queued"

        mock_db.add.assert_called_once()
        assert isinstance(mock_db.add.call_args[0][0], ToolRun)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_read_revision_snapshot_is_read_only_with_historical_assets() -> None:
    """Reading a historical revision returns its document and owned asset metadata."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    revision_zero_id = uuid.uuid4()
    revision_one_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="revision-reader@example.com",
        password_hash="hash",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Compare Session",
        current_revision_id=revision_one_id,
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )
    historical_doc = LayerDocument(
        canvas_width=640,
        canvas_height=480,
        layers=[
            LayerNode(
                id="layer-removed",
                name="Removed Layer",
                kind="raster",
                role="base",
                asset_id=asset_id,
                z_index=0,
            )
        ],
    )
    historical_revision = Revision(
        id=revision_zero_id,
        session_id=session_id,
        revision_number=0,
        parent_revision_id=None,
        document=historical_doc.model_dump(mode="json"),
        action_summary="Canvas initialized",
        created_at=now,
    )
    current_revision = Revision(
        id=revision_one_id,
        session_id=session_id,
        revision_number=1,
        parent_revision_id=revision_zero_id,
        document=LayerDocument(canvas_width=320, canvas_height=240).model_dump(
            mode="json"
        ),
        action_summary="Cropped canvas",
        created_at=now,
    )
    asset = Asset(
        id=asset_id,
        user_id=user_id,
        storage_key="uploads/removed-layer.png",
        mime_type="image/png",
        width=640,
        height=480,
        file_size=2048,
        has_alpha=False,
        blurhash="LEHV6nWB2yk8pyo0adR*.7kCMdnj",
    )

    mock_db = AsyncMock()

    def mock_get(
        entity_cls: type[object], pk: object, **kwargs: object
    ) -> object | None:
        if entity_cls is EditSession and pk == session_id:
            return session
        if entity_cls is Revision and pk == revision_zero_id:
            return historical_revision
        if entity_cls is Revision and pk == revision_one_id:
            return current_revision
        return None

    mock_db.get.side_effect = mock_get
    asset_result = MagicMock()
    asset_result.scalars.return_value.all.return_value = [asset]
    mock_db.execute.return_value = asset_result
    document_before = dict(historical_revision.document)

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.get(
                f"/api/sessions/{session_id}/revisions/{revision_zero_id}"
            )
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == status.HTTP_200_OK
    body = resp.json()
    assert body["revision"]["id"] == str(revision_zero_id)
    assert body["revision"]["parent_revision_id"] is None
    assert body["document"]["layers"][0]["asset_id"] == str(asset_id)
    assert body["asset_metadata"] == [
        {
            "id": str(asset_id),
            "blurhash": "LEHV6nWB2yk8pyo0adR*.7kCMdnj",
            "width": 640,
            "height": 480,
        }
    ]
    # The read must not advance the session, append revisions, or refresh state.
    mock_db.commit.assert_not_called()
    mock_db.add.assert_not_called()
    mock_db.refresh.assert_not_called()
    assert session.current_revision_id == revision_one_id
    assert historical_revision.document == document_before


@pytest.mark.asyncio
async def test_read_revision_rejects_foreign_or_missing_revision() -> None:
    """A revision outside the requested session is rejected without snapshot data."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    foreign_session_id = uuid.uuid4()
    foreign_revision_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="revision-owner@example.com",
        password_hash="hash",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Owned Session",
        current_revision_id=None,
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )
    foreign_revision = Revision(
        id=foreign_revision_id,
        session_id=foreign_session_id,
        revision_number=3,
        parent_revision_id=None,
        document=LayerDocument().model_dump(mode="json"),
        action_summary="Foreign revision",
        created_at=now,
    )

    mock_db = AsyncMock()

    def mock_get(
        entity_cls: type[object], pk: object, **kwargs: object
    ) -> object | None:
        if entity_cls is EditSession and pk == session_id:
            return session
        if entity_cls is Revision and pk == foreign_revision_id:
            return foreign_revision
        return None

    mock_db.get.side_effect = mock_get

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            foreign_resp = await client.get(
                f"/api/sessions/{session_id}/revisions/{foreign_revision_id}"
            )
            missing_resp = await client.get(
                f"/api/sessions/{session_id}/revisions/{uuid.uuid4()}"
            )
    finally:
        app.dependency_overrides.clear()

    for resp in (foreign_resp, missing_resp):
        assert resp.status_code == status.HTTP_404_NOT_FOUND
        assert resp.json()["error_code"] == "session.revision_missing"
        assert "document" not in resp.json()
        assert "asset_metadata" not in resp.json()
    mock_db.commit.assert_not_called()
    mock_db.add.assert_not_called()
    mock_db.execute.assert_not_called()


@pytest.mark.asyncio
async def test_read_revision_hides_session_from_non_owner() -> None:
    """A caller who does not own the session sees session.not_found."""
    now = datetime.now(UTC)
    owner_id = uuid.uuid4()
    intruder_id = uuid.uuid4()
    session_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    test_user = User(
        id=intruder_id,
        email="intruder@example.com",
        password_hash="hash",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=owner_id,
        title="Private Session",
        current_revision_id=revision_id,
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )
    revision = Revision(
        id=revision_id,
        session_id=session_id,
        revision_number=0,
        parent_revision_id=None,
        document=LayerDocument().model_dump(mode="json"),
        created_at=now,
    )

    mock_db = AsyncMock()

    def mock_get(
        entity_cls: type[object], pk: object, **kwargs: object
    ) -> object | None:
        if entity_cls is EditSession and pk == session_id:
            return session
        if entity_cls is Revision and pk == revision_id:
            return revision
        return None

    mock_db.get.side_effect = mock_get

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.get(
                f"/api/sessions/{session_id}/revisions/{revision_id}"
            )
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == status.HTTP_404_NOT_FOUND
    assert resp.json()["error_code"] == "session.not_found"
    assert "document" not in resp.json()
    mock_db.commit.assert_not_called()
    mock_db.execute.assert_not_called()


@pytest.mark.asyncio
async def test_session_asset_access_includes_scoped_historical_revision() -> None:
    """An owned historical revision can authorize its own referenced assets."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    historical_revision_id = uuid.uuid4()
    foreign_revision_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Asset Scope",
        current_revision_id=None,
        source_asset_id=None,
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )
    historical_doc = LayerDocument(
        canvas_width=100,
        canvas_height=100,
        layers=[
            LayerNode(
                id="layer-old",
                name="Old Layer",
                kind="raster",
                role="base",
                asset_id=asset_id,
                z_index=0,
            )
        ],
    )
    historical_revision = Revision(
        id=historical_revision_id,
        session_id=session_id,
        revision_number=2,
        parent_revision_id=None,
        document=historical_doc.model_dump(mode="json"),
        created_at=now,
    )
    foreign_revision = Revision(
        id=foreign_revision_id,
        session_id=uuid.uuid4(),
        revision_number=1,
        parent_revision_id=None,
        document=historical_doc.model_dump(mode="json"),
        created_at=now,
    )

    mock_db = AsyncMock()

    def mock_get(
        entity_cls: type[object], pk: object, **kwargs: object
    ) -> object | None:
        if entity_cls is Revision and pk == historical_revision_id:
            return historical_revision
        if entity_cls is Revision and pk == foreign_revision_id:
            return foreign_revision
        return None

    mock_db.get.side_effect = mock_get

    allowed = await get_session_allowed_asset_ids(
        mock_db, session, revision_id=historical_revision_id
    )
    foreign_allowed = await get_session_allowed_asset_ids(
        mock_db, session, revision_id=foreign_revision_id
    )

    assert asset_id in allowed
    assert asset_id not in foreign_allowed


@pytest.mark.asyncio
async def test_patch_rejects_foreign_asset_reference() -> None:
    """A document patch referencing another user's asset is rejected."""
    from app.models.asset import Asset

    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    foreign_asset_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="asset-owner@example.com",
        password_hash="hash",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Owned",
        current_revision_id=revision_id,
        source_asset_id=None,
        candidate_asset_ids=[],
        created_at=now,
        updated_at=now,
    )
    current_revision = Revision(
        id=revision_id,
        session_id=session_id,
        revision_number=0,
        document=LayerDocument(canvas_width=100, canvas_height=100).model_dump(
            mode="json"
        ),
        created_at=now,
    )
    foreign_asset = Asset(
        id=foreign_asset_id,
        user_id=uuid.uuid4(),
        storage_key="users/other/asset.png",
        mime_type="image/png",
        width=10,
        height=10,
        file_size=10,
        has_alpha=False,
    )

    mock_db = AsyncMock()

    def mock_get(
        entity_cls: type[object], pk: object, **kwargs: object
    ) -> object | None:
        if entity_cls is EditSession and pk == session_id:
            return session
        if entity_cls is Revision and pk == revision_id:
            return current_revision
        if entity_cls is Asset and pk == foreign_asset_id:
            return foreign_asset
        return None

    mock_db.get.side_effect = mock_get
    original_result = MagicMock()
    original_result.scalar_one_or_none.return_value = current_revision
    mock_db.execute.return_value = original_result

    document = LayerDocument(
        canvas_width=100,
        canvas_height=100,
        layers=[LayerNode(name="Foreign", role="object", asset_id=foreign_asset_id)],
    )

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.patch(
                f"/api/sessions/{session_id}",
                json={
                    "document": document.model_dump(mode="json"),
                    "base_revision_id": str(revision_id),
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == status.HTTP_404_NOT_FOUND
    assert resp.json()["error_code"] == "asset.not_found"
    mock_db.add.assert_not_called()
    assert session.current_revision_id == revision_id


@pytest.mark.asyncio
async def test_select_candidate_insert_layer_preserves_existing_layers() -> None:
    """Inserting a candidate appends a new top layer instead of replacing."""
    from app.models.asset import Asset

    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    candidate_id = uuid.uuid4()
    base_asset_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="candidate-owner@example.com",
        password_hash="hash",
        created_at=now,
    )
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Candidates",
        current_revision_id=revision_id,
        source_asset_id=base_asset_id,
        candidate_asset_ids=[candidate_id],
        created_at=now,
        updated_at=now,
    )
    base_document = LayerDocument(
        canvas_width=200,
        canvas_height=100,
        active_layer_id="base",
        layers=[
            LayerNode(
                id="base",
                name="Base",
                role="base",
                asset_id=base_asset_id,
                z_index=0,
            )
        ],
    )
    current_revision = Revision(
        id=revision_id,
        session_id=session_id,
        revision_number=1,
        parent_revision_id=None,
        document=base_document.model_dump(mode="json"),
        created_at=now,
    )
    candidate = Asset(
        id=candidate_id,
        user_id=user_id,
        storage_key="candidates/one.png",
        mime_type="image/png",
        width=80,
        height=60,
        file_size=10,
        has_alpha=False,
    )

    def mock_refresh(instance: object) -> None:
        for attr, value in (("created_at", now), ("updated_at", now)):
            if hasattr(instance, attr):
                setattr(instance, attr, value)

    mock_db = AsyncMock()
    mock_db.refresh.side_effect = mock_refresh

    def mock_get(
        entity_cls: type[object], pk: object, **kwargs: object
    ) -> object | None:
        if entity_cls is EditSession and pk == session_id:
            return session
        if entity_cls is Revision and pk == revision_id:
            return current_revision
        if entity_cls is Asset and pk == candidate_id:
            return candidate
        return None

    mock_db.get.side_effect = mock_get
    execute_result = MagicMock()
    execute_result.scalar_one_or_none.return_value = current_revision
    execute_result.scalars.return_value.all.return_value = []
    mock_db.execute.return_value = execute_result

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.post(
                f"/api/sessions/{session_id}/select-candidate",
                json={"asset_id": str(candidate_id), "mode": "insert_layer"},
            )
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == status.HTTP_200_OK
    document = resp.json()["document"]
    assert document["canvas_width"] == 200
    assert document["canvas_height"] == 100
    assert len(document["layers"]) == 2
    inserted = document["layers"][1]
    assert inserted["asset_id"] == str(candidate_id)
    assert inserted["role"] == "object"
    assert inserted["z_index"] == 1
    assert document["active_layer_id"] == inserted["id"]
    assert document["layers"][0]["id"] == "base"
    assert session.source_asset_id == base_asset_id
    mock_db.add.assert_called_once()


@pytest.mark.asyncio
async def test_import_psd_creates_a_session_with_parsed_layers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A layered PSD becomes assets, text layers, and Revision 0."""
    import pyvips

    from app.api import sessions as sessions_module
    from app.schemas.layer_doc import Transform2D
    from app.services.psd_svc import export_psd
    from app.services.storage_svc import StorageService

    asset_id = uuid.uuid4()
    source = bytes(
        pyvips.Image.black(8, 8).new_from_image([10, 20, 30]).write_to_buffer(".png")
    )
    document = LayerDocument(
        canvas_width=32,
        canvas_height=32,
        layers=[
            LayerNode(name="Backdrop", asset_id=asset_id, z_index=0),
            LayerNode(
                name="Headline",
                kind="text",
                role="text",
                text_content="Sale",
                z_index=1,
                transform=Transform2D(x=4, y=6),
            ),
        ],
    )
    psd_bytes = export_psd(document, {asset_id: source})

    now = datetime.now(UTC)
    user = User(
        id=uuid.uuid4(),
        email="importer@example.com",
        password_hash="mock_hash",
        created_at=now,
    )
    session_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    db = AsyncMock()
    added: list[object] = []
    db.add = MagicMock(side_effect=lambda obj: added.append(obj))

    def flush() -> None:
        for obj in added:
            if isinstance(obj, EditSession):
                obj.id = session_id
            elif isinstance(obj, Revision):
                obj.id = revision_id

    def refresh(inst: object) -> None:
        if isinstance(inst, EditSession):
            inst.created_at = now
            inst.updated_at = now
        elif isinstance(inst, Revision):
            inst.created_at = now

    db.flush.side_effect = flush
    db.refresh.side_effect = refresh
    metadata_result = MagicMock()
    metadata_result.scalars.return_value.all.return_value = []
    db.execute.return_value = metadata_result
    monkeypatch.setattr(StorageService, "save_file_bytes", AsyncMock(return_value=None))
    assert len(psd_bytes) < sessions_module.MAX_PSD_BYTES

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/sessions/import-psd",
                files={"file": ("banner.psd", psd_bytes, "image/vnd.adobe.photoshop")},
                data={"title": "Imported banner"},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == status.HTTP_201_CREATED
    body = response.json()
    assert body["title"] == "Imported banner"
    layers = body["document"]["layers"]
    assert [layer["name"] for layer in layers] == ["Backdrop", "Headline"]
    assert layers[0]["kind"] == "raster"
    assert layers[1]["kind"] == "text"
    assert layers[1]["text_content"] == "Sale"
    assets = [obj for obj in added if isinstance(obj, Asset)]
    assert len(assets) == 1


@pytest.mark.asyncio
async def test_import_psd_rejects_corrupt_uploads_without_writing_assets() -> None:
    """Corrupt files return a stable upload error and create nothing."""
    user = User(
        id=uuid.uuid4(),
        email="importer2@example.com",
        password_hash="mock_hash",
        created_at=datetime.now(UTC),
    )
    db = AsyncMock()

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/sessions/import-psd",
                files={
                    "file": ("broken.psd", b"not-a-psd", "application/octet-stream")
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["error_code"] == "upload.invalid_psd"
    db.add.assert_not_called()


@pytest.mark.asyncio
async def test_import_psd_rejects_oversized_uploads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Files above the configured limit fail before parsing."""
    from app.api import sessions as sessions_module

    monkeypatch.setattr(sessions_module, "MAX_PSD_BYTES", 10)
    user = User(
        id=uuid.uuid4(),
        email="importer3@example.com",
        password_hash="mock_hash",
        created_at=datetime.now(UTC),
    )
    db = AsyncMock()

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/sessions/import-psd",
                files={
                    "file": (
                        "huge.psd",
                        b"8BPS" + b"\x00" * 7,
                        "application/octet-stream",
                    )
                },
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == status.HTTP_413_CONTENT_TOO_LARGE
    assert response.json()["error_code"] == "upload.too_large"
    db.add.assert_not_called()


@pytest.mark.asyncio
async def test_asset_binary_conditional_get_uses_immutable_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Asset binaries carry immutable cache headers and answer 304 cheaply."""
    from app.services.storage_svc import storage_service

    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="cache-owner@example.com",
        password_hash="hash",
        created_at=now,
    )
    asset = Asset(
        id=asset_id,
        user_id=user_id,
        storage_key=f"users/{user_id}/assets/{asset_id}.png",
        mime_type="image/png",
        width=4,
        height=4,
        file_size=8,
    )
    mock_db = AsyncMock()
    mock_db.get.return_value = asset
    reads = 0

    async def read_bytes(_key: str) -> bytes:
        nonlocal reads
        await asyncio.sleep(0)
        reads += 1
        return b"\x89PNG\r\n\x1a\n"

    monkeypatch.setattr(storage_service, "read_file_bytes", read_bytes)

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            first = await client.get(f"/api/assets/{asset_id}")
            assert first.status_code == status.HTTP_200_OK
            assert (
                first.headers["cache-control"] == "private, max-age=31536000, immutable"
            )
            etag = first.headers["etag"]
            assert etag == f'"{asset_id}"'
            assert reads == 1

            second = await client.get(
                f"/api/assets/{asset_id}",
                headers={"If-None-Match": etag},
            )
            assert second.status_code == status.HTTP_304_NOT_MODIFIED
            assert second.content == b""
            assert reads == 1
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_asset_binary_rejects_foreign_owner_before_cache_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ownership is enforced before any conditional-cache response."""
    from app.services.storage_svc import storage_service

    now = datetime.now(UTC)
    owner_id = uuid.uuid4()
    reader_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    reader = User(
        id=reader_id,
        email="cache-reader@example.com",
        password_hash="hash",
        created_at=now,
    )
    asset = Asset(
        id=asset_id,
        user_id=owner_id,
        storage_key=f"users/{owner_id}/assets/{asset_id}.png",
        mime_type="image/png",
        width=4,
        height=4,
        file_size=8,
    )
    mock_db = AsyncMock()
    mock_db.get.return_value = asset
    reads = 0

    async def read_bytes(_key: str) -> bytes:
        nonlocal reads
        await asyncio.sleep(0)
        reads += 1
        return b""

    monkeypatch.setattr(storage_service, "read_file_bytes", read_bytes)

    app.dependency_overrides[get_current_user] = lambda: reader
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            resp = await client.get(
                f"/api/assets/{asset_id}",
                headers={"If-None-Match": f'"{asset_id}"'},
            )
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == status.HTTP_404_NOT_FOUND
    assert resp.json()["error_code"] == "asset.not_found"
    assert reads == 0
