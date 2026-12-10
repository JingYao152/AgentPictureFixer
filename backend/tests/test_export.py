"""Integration tests for single composite and batch ZIP export endpoints."""

from __future__ import annotations

from datetime import UTC, datetime
import io
import json
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, MagicMock
import uuid
import zipfile

from fastapi import status
import httpx
import pytest

from app.api.auth import get_current_user
from app.core.database import get_db_session
from app.main import app
from app.models.asset import Asset
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.user import User
from app.providers.mock_provider import MockVisionProvider
from app.services.image_svc import inspect_image_bytes
from app.services.storage_svc import StorageService

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    pass


@pytest.mark.asyncio
async def test_single_export_png() -> None:
    """Verify single composite export returns rendered PNG bytes."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="{{EMAIL_l87h1i9a}}",
        password_hash="mock_hash",
        created_at=now,
    )
    sess_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    rev_id = uuid.uuid4()

    provider = MockVisionProvider(step_delay=0.0)
    mock_imgs = await provider.generate_image(
        "Export sample", width=120, height=120, count=1
    )
    storage = StorageService()
    storage_key = f"sessions/{sess_id}/assets/{asset_id}.png"
    await storage.save_file_bytes(storage_key, mock_imgs[0], "image/png")

    session = EditSession(
        id=sess_id,
        user_id=user_id,
        title="Export Session",
        current_revision_id=rev_id,
        created_at=now,
        updated_at=now,
    )
    asset = Asset(
        id=asset_id,
        user_id=user_id,
        storage_key=storage_key,
        mime_type="image/png",
        width=120,
        height=120,
        file_size=len(mock_imgs[0]),
        has_alpha=False,
    )
    doc_data = {
        "canvas_width": 120,
        "canvas_height": 120,
        "layers": [
            {
                "id": "l_base",
                "name": "Base",
                "kind": "raster",
                "asset_id": str(asset_id),
                "visible": True,
                "z_index": 0,
                "transform": {"x": 0, "y": 0, "scale_x": 1.0, "scale_y": 1.0},
            }
        ],
    }
    revision = Revision(
        id=rev_id,
        session_id=sess_id,
        revision_number=1,
        document=doc_data,
        created_at=now,
    )

    mock_db = AsyncMock()

    def mock_get(
        entity_cls: type[object], pk: object, **kwargs: object
    ) -> object | None:
        if entity_cls is EditSession:
            return session
        if entity_cls is Asset and pk == asset_id:
            return asset
        return None

    mock_db.get.side_effect = mock_get

    rev_res = MagicMock()
    rev_res.scalar_one_or_none.return_value = revision
    mock_db.execute.return_value = rev_res

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/sessions/{sess_id}/export",
                json={"format": "png", "scale": 1.0},
            )
            assert resp.status_code == status.HTTP_200_OK
            assert resp.headers["content-type"] == "image/png"
            meta, _ = inspect_image_bytes(resp.content)
            assert meta.width == 120
            assert meta.height == 120
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_batch_export_zip() -> None:
    """Verify batch ZIP export streams compressed archive with requested files."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="{{EMAIL_s6c6uh78}}",
        password_hash="mock_hash",
        created_at=now,
    )
    sess_id = uuid.uuid4()
    asset1_id = uuid.uuid4()
    asset2_id = uuid.uuid4()

    provider = MockVisionProvider(step_delay=0.0)
    mock_imgs = await provider.generate_image(
        "Batch test", width=64, height=64, count=2
    )
    storage = StorageService()

    key1 = f"sessions/{sess_id}/assets/{asset1_id}.png"
    key2 = f"sessions/{sess_id}/assets/{asset2_id}.png"
    await storage.save_file_bytes(key1, mock_imgs[0], "image/png")
    await storage.save_file_bytes(key2, mock_imgs[1], "image/png")

    session = EditSession(
        id=sess_id,
        user_id=user_id,
        title="Batch Session",
        candidate_asset_ids=[asset1_id, asset2_id],
        created_at=now,
        updated_at=now,
    )
    asset1 = Asset(
        id=asset1_id,
        user_id=user_id,
        storage_key=key1,
        mime_type="image/png",
        width=64,
        height=64,
        file_size=len(mock_imgs[0]),
    )
    asset2 = Asset(
        id=asset2_id,
        user_id=user_id,
        storage_key=key2,
        mime_type="image/png",
        width=64,
        height=64,
        file_size=len(mock_imgs[1]),
    )

    mock_db = AsyncMock()

    def mock_get(
        entity_cls: type[object], pk: object, **kwargs: object
    ) -> object | None:
        if entity_cls is EditSession:
            return session
        if entity_cls is Asset:
            if pk == asset1_id:
                return asset1
            if pk == asset2_id:
                return asset2
        return None

    mock_db.get.side_effect = mock_get

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    from unittest.mock import patch

    from app.api.export import build_session_batch_zip
    from app.schemas.export import BatchExportRequest

    fake_redis = AsyncMock()
    enqueue_mock = AsyncMock(return_value="arq-job-1")
    try:
        with (
            patch(
                "app.api.export.queue_svc.get_cache_redis_client",
                return_value=fake_redis,
            ),
            patch(
                "app.api.export.QueueService.enqueue_export_batch_zip_job",
                enqueue_mock,
            ),
        ):
            transport = httpx.ASGITransport(app=cast("Any", app))
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as c:
                resp = await c.post(
                    f"/api/sessions/{sess_id}/export-batch",
                    json={"asset_ids": [str(asset1_id), str(asset2_id)]},
                )
                assert resp.status_code == status.HTTP_202_ACCEPTED
                accepted = resp.json()
                assert accepted["status"] == "queued"
                assert accepted["poll_url"] == f"/api/export/jobs/{accepted['job_id']}"
                enqueue_mock.assert_awaited_once()

        zip_bytes, failed_count = await build_session_batch_zip(
            mock_db,
            session_id=sess_id,
            user_id=test_user.id,
            payload=BatchExportRequest(asset_ids=[asset1_id, asset2_id]),
        )
        assert failed_count == 0
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            namelist = zf.namelist()
            assert len(namelist) == 3
            assert any(asset1_id.hex[:8] in name for name in namelist)
            assert any(asset2_id.hex[:8] in name for name in namelist)
            assert all(
                info.compress_type == zipfile.ZIP_STORED for info in zf.infolist()
            )
            manifest = json.loads(zf.read("manifest.json"))
            assert manifest["packaged_count"] == 2
            assert manifest["failed_count"] == 0
            assert {item["status"] for item in manifest["items"]} == {"packaged"}
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_batch_export_limit_exceeded() -> None:
    """Verify requesting > 20 items in batch export raises 400 Bad Request."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="{{EMAIL_s6c6uh78}}",
        password_hash="mock_hash",
        created_at=now,
    )
    sess_id = uuid.uuid4()

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db_session] = lambda: AsyncMock()

    too_many_ids = [str(uuid.uuid4()) for _ in range(21)]

    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/sessions/{sess_id}/export-batch",
                json={"asset_ids": too_many_ids},
            )
            expected_statuses = (
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                status.HTTP_400_BAD_REQUEST,
            )
            assert resp.status_code in expected_statuses
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_batch_export_with_text_layer() -> None:
    """Batch revision export renders tool-created text through the shared path."""
    import pyvips

    from app.schemas.layer_doc import LayerDocument
    from app.services.plan_svc import apply_sync_tool_to_document

    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="{{EMAIL_s6c6uh78}}",
        password_hash="mock_hash",
        created_at=now,
    )
    sess_id = uuid.uuid4()
    rev_id = uuid.uuid4()
    session = EditSession(
        id=sess_id,
        user_id=user_id,
        title="Text Batch Session",
        current_revision_id=rev_id,
        created_at=now,
        updated_at=now,
    )
    document = apply_sync_tool_to_document(
        LayerDocument(canvas_width=120, canvas_height=60),
        "add_text_layer",
        {
            "text": "Hi",
            "font_size": 24,
            "font_color": "#FFFFFF",
            "x": 10,
            "y": 10,
        },
    )
    revision = Revision(
        id=rev_id,
        session_id=sess_id,
        revision_number=1,
        document=document.model_dump(mode="json"),
        created_at=now,
    )
    mock_db = AsyncMock()

    def get(entity_cls: type[object], pk: object, **kwargs: object) -> object | None:
        if entity_cls is EditSession:
            return session
        return None

    mock_db.get.side_effect = get
    revision_result = MagicMock()
    revision_result.scalar_one_or_none.return_value = revision
    mock_db.execute.return_value = revision_result

    from app.api.export import build_session_batch_zip
    from app.schemas.export import BatchExportRequest

    zip_bytes, failed_count = await build_session_batch_zip(
        mock_db,
        session_id=sess_id,
        user_id=test_user.id,
        payload=BatchExportRequest(revision_numbers=[1]),
    )
    assert failed_count == 0
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        assert "revision_1.png" in zf.namelist()
        rendered = pyvips.Image.new_from_buffer(zf.read("revision_1.png"), "")

    assert rendered.width == 120
    assert rendered.height == 60
    alpha = rendered.extract_band(rendered.bands - 1)
    assert cast("float", alpha.max()) > 0


def _batch_session_fixture() -> tuple[
    uuid.UUID, uuid.UUID, User, EditSession, Asset, AsyncMock
]:
    """Build a minimal owned session with one packaged candidate asset.

    Returns:
        Session id, asset id, user, session, asset, and mocked database.
    """
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    sess_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    test_user = User(
        id=user_id,
        email="batch-partial@example.com",
        password_hash="mock_hash",
        created_at=now,
    )
    session = EditSession(
        id=sess_id,
        user_id=user_id,
        title="Partial Batch Session",
        candidate_asset_ids=[asset_id],
        created_at=now,
        updated_at=now,
    )
    asset = Asset(
        id=asset_id,
        user_id=user_id,
        storage_key=f"sessions/{sess_id}/assets/{asset_id}.png",
        mime_type="image/png",
        width=48,
        height=48,
        file_size=0,
    )
    mock_db = AsyncMock()

    def mock_get(
        entity_cls: type[object], pk: object, **kwargs: object
    ) -> object | None:
        if entity_cls is EditSession and pk == sess_id:
            return session
        if entity_cls is Asset and pk == asset_id:
            return asset
        return None

    mock_db.get.side_effect = mock_get
    return sess_id, asset_id, test_user, session, asset, mock_db


@pytest.mark.asyncio
async def test_batch_export_reports_partial_failure_in_manifest() -> None:
    """A requested item that cannot render is named in the manifest and header."""
    sess_id, asset_id, test_user, _session, asset, mock_db = _batch_session_fixture()

    provider = MockVisionProvider(step_delay=0.0)
    images = await provider.generate_image(
        "Partial batch", width=48, height=48, count=1
    )
    storage = StorageService()
    await storage.save_file_bytes(asset.storage_key, images[0], "image/png")
    asset.file_size = len(images[0])
    missing_id = uuid.uuid4()

    from app.api.export import build_session_batch_zip
    from app.schemas.export import BatchExportRequest

    zip_bytes, failed_count = await build_session_batch_zip(
        mock_db,
        session_id=sess_id,
        user_id=test_user.id,
        payload=BatchExportRequest(asset_ids=[asset_id, missing_id]),
    )
    assert failed_count == 1
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        assert len(zf.namelist()) == 2
    assert manifest["packaged_count"] == 1
    assert manifest["failed_count"] == 1
    assert manifest["items"] == [
        {
            "type": "asset",
            "id": str(asset_id),
            "status": "packaged",
            "filename": f"asset_1_{asset_id.hex[:8]}.png",
        },
        {
            "type": "asset",
            "id": str(missing_id),
            "status": "failed",
            "reason": "asset_not_available",
        },
    ]


@pytest.mark.asyncio
async def test_batch_export_total_failure_returns_no_archive() -> None:
    """When every requested item fails the builder raises the stable error."""
    from app.api.export import build_session_batch_zip
    from app.core.errors import AppError
    from app.schemas.export import BatchExportRequest

    sess_id, _asset_id, test_user, _session, _asset, mock_db = _batch_session_fixture()
    missing_id = uuid.uuid4()

    with pytest.raises(AppError) as exc_info:
        await build_session_batch_zip(
            mock_db,
            session_id=sess_id,
            user_id=test_user.id,
            payload=BatchExportRequest(asset_ids=[missing_id]),
        )

    assert exc_info.value.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
    assert str(exc_info.value.error_code) == "export.render_failed"


@pytest.mark.asyncio
async def test_worker_session_batch_zip_and_download_failed_count_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Worker handles session export-batch options and download emits failed header."""
    from contextlib import asynccontextmanager

    from app.api import export as export_api
    from app.worker import worker as worker_mod

    sess_id, asset_id, test_user, _session, asset, mock_db = _batch_session_fixture()
    provider = MockVisionProvider(step_delay=0.0)
    images = await provider.generate_image("Worker zip", width=32, height=32, count=1)
    storage = StorageService()
    await storage.save_file_bytes(asset.storage_key, images[0], "image/png")
    asset.file_size = len(images[0])
    missing_id = uuid.uuid4()

    class _FakeRedis:
        def __init__(self) -> None:
            self.kv: dict[str, str] = {}
            self.published: list[tuple[str, str]] = []

        async def set(self, key: str, value: str, ex: int | None = None) -> bool:
            self.kv[key] = value
            return True

        async def get(self, key: str) -> str | None:
            return self.kv.get(key)

        async def publish(self, channel: str, message: str) -> int:
            self.published.append((channel, message))
            return 1

        async def xadd(
            self,
            name: str,
            fields: dict[str, str],
            *,
            maxlen: int | None = None,
            approximate: bool = True,
        ) -> str:
            self.published.append((name, json.dumps(fields)))
            return "1-0"

        async def expire(self, name: str, time: int) -> bool:
            return True

    fake_redis = _FakeRedis()

    @asynccontextmanager
    async def _fake_session_factory() -> AsyncGenerator[AsyncMock]:
        yield mock_db

    monkeypatch.setattr(
        export_api.queue_svc, "get_cache_redis_client", lambda: fake_redis
    )
    monkeypatch.setattr(export_api, "storage_service", storage)

    job_id = str(uuid.uuid4())
    result = await worker_mod.execute_export_batch_zip_job(
        {
            "redis": fake_redis,
            "cache_redis": fake_redis,
            "db_session_factory": _fake_session_factory,
            "storage": storage,
        },
        job_id,
        str(test_user.id),
        str(sess_id),
        {"asset_ids": [str(asset_id), str(missing_id)]},
    )
    assert result["status"] == "completed"
    assert result["failed_count"] == 1
    meta = json.loads(fake_redis.kv[f"export:job:{job_id}"])
    assert meta["failed_count"] == 1
    assert any(ch == f"session:{sess_id}:events" for ch, _ in fake_redis.published)

    # Verify stored ZIP uses ZIP_STORED (zero recompression) and download header
    raw_zip = await storage.read_file_bytes(meta["storage_key"])
    with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
        for info in zf.infolist():
            assert info.compress_type == zipfile.ZIP_STORED

    resp = await export_api.download_export_job_artifact(
        job_id=job_id,
        current_user=test_user,
    )
    assert resp.headers["X-Batch-Failed-Count"] == "1"
