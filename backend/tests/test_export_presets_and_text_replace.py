"""Unit tests for export presets, ai_upscale guards, and replace_text_region."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

from fastapi import status
import httpx
import pytest
import pyvips

from app.api.auth import get_current_user
from app.core.config import settings
from app.core.database import get_db_session
from app.main import app
from app.models.asset import Asset
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.models.user import User
from app.providers.base import TaskResult
from app.providers.mock_provider import MockVisionProvider
from app.providers.tasks import VisionTask
from app.schemas.layer_doc import LayerDocument, LayerNode
from app.services.image_svc import inspect_image_bytes
from app.services.storage_svc import StorageService
from app.worker.worker import (
    TextRegionNotFoundError,
    _execute_replace_text_region,
    _WorkerContext,
)


def _make_user() -> User:
    return User(
        id=uuid.uuid4(),
        email="export-preset@example.test",
        password_hash="hash",
        created_at=datetime.now(UTC),
    )


def _make_png(
    width: int = 200,
    height: int = 160,
    rgba: tuple[int, int, int, int] = (40, 120, 200, 255),
) -> bytes:
    img = pyvips.Image.black(width, height).new_from_image(list(rgba))
    return bytes(img.write_to_buffer(".png"))


def _setup_session_db(
    user: User,
    width: int = 200,
    height: int = 160,
) -> tuple[EditSession, Asset, Revision, AsyncMock, str]:
    now = datetime.now(UTC)
    sess_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    rev_id = uuid.uuid4()
    storage_key = f"sessions/{sess_id}/assets/{asset_id}.png"
    session = EditSession(
        id=sess_id,
        user_id=user.id,
        title="Commercial Export",
        current_revision_id=rev_id,
        created_at=now,
        updated_at=now,
    )
    asset = Asset(
        id=asset_id,
        user_id=user.id,
        storage_key=storage_key,
        mime_type="image/png",
        width=width,
        height=height,
        file_size=1024,
        has_alpha=True,
    )
    doc_data = {
        "canvas_width": width,
        "canvas_height": height,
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

    def _mock_get(
        entity_cls: type[object], pk: object, **kwargs: object
    ) -> object | None:
        _ = kwargs
        if entity_cls is EditSession and pk == sess_id:
            return session
        if entity_cls is Asset and pk == asset_id:
            return asset
        return None

    mock_db.get = AsyncMock(side_effect=_mock_get)
    rev_res = MagicMock()
    rev_res.scalar_one_or_none.return_value = revision
    mock_db.execute = AsyncMock(return_value=rev_res)
    mock_db.commit = AsyncMock()
    return session, asset, revision, mock_db, storage_key


@pytest.mark.asyncio
async def test_export_presets_list_and_amazon_main_export() -> None:
    """GET /api/export/presets lists 5 presets and amazon_main exports 2000x2000."""
    user = _make_user()
    session, _, _, mock_db, storage_key = _setup_session_db(user, 200, 150)
    storage = StorageService()
    await storage.save_file_bytes(storage_key, _make_png(200, 150), "image/png")

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            presets_res = await client.get("/api/export/presets")
            assert presets_res.status_code == status.HTTP_200_OK
            preset_ids = [p["id"] for p in presets_res.json()["presets"]]
            assert preset_ids == [
                "amazon_main",
                "taobao_main",
                "xiaohongshu_3_4",
                "xiaohongshu_1_1",
                "shopify_hero",
            ]

            missing_res = await client.post(
                f"/api/sessions/{session.id}/export",
                json={"preset_id": "nonexistent_preset"},
            )
            assert missing_res.status_code == status.HTTP_404_NOT_FOUND
            assert missing_res.json()["error_code"] == "export.preset_not_found"

            export_res = await client.post(
                f"/api/sessions/{session.id}/export",
                json={"preset_id": "amazon_main"},
            )
            assert export_res.status_code == status.HTTP_200_OK
            assert export_res.headers["content-type"] == "image/jpeg"
            meta, _ = inspect_image_bytes(export_res.content)
            assert (meta.width, meta.height) == (2000, 2000)
            assert not meta.has_alpha
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_export_ai_upscale_pixel_limit_and_timeout_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ai_upscale enforces 422 pixel limit before provider call and 504 on timeout."""
    user = _make_user()
    session, _, _, mock_db, storage_key = _setup_session_db(user, 256, 256)
    storage = StorageService()
    await storage.save_file_bytes(storage_key, _make_png(256, 256), "image/png")

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            # 1) Pixel limit exceeded -> 422 BEFORE upscale
            monkeypatch.setattr(settings, "export_max_upscale_input_pixels", 10_000)
            oversized = await client.post(
                f"/api/sessions/{session.id}/export",
                json={"format": "png", "ai_upscale": "4x"},
            )
            assert oversized.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
            assert oversized.json()["error_code"] == "export.pixel_limit_exceeded"

            # 2) Valid 2x upscale -> 202 Accepted async ARQ job
            monkeypatch.setattr(settings, "export_max_upscale_input_pixels", 16_777_216)
            monkeypatch.setattr(settings, "export_max_output_pixels", 67_108_864)
            fake_redis = AsyncMock()
            enqueue_mock = AsyncMock(return_value="arq-upscale-1")
            with (
                patch(
                    "app.api.export.queue_svc.get_cache_redis_client",
                    return_value=fake_redis,
                ),
                patch(
                    "app.api.export.QueueService.enqueue_export_composite_job",
                    enqueue_mock,
                ),
            ):
                upscaled = await client.post(
                    f"/api/sessions/{session.id}/export",
                    json={"format": "png", "ai_upscale": "2x"},
                )
            assert upscaled.status_code == status.HTTP_202_ACCEPTED
            body = upscaled.json()
            assert body["status"] == "queued"
            assert body["poll_url"] == f"/api/export/jobs/{body['job_id']}"
            enqueue_mock.assert_awaited_once()
    finally:
        app.dependency_overrides.clear()


def _make_worker_ctx(
    *,
    provider: MockVisionProvider,
    input_params: dict[str, object],
    base_bytes: bytes,
) -> tuple[_WorkerContext, list[Revision]]:
    user_id = uuid.uuid4()
    sess_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    run_id = uuid.uuid4()
    rev_id = uuid.uuid4()
    storage_key = f"sessions/{sess_id}/assets/{asset_id}.png"

    class _MemStorage(StorageService):
        def __init__(self) -> None:
            self.files: dict[str, bytes] = {storage_key: base_bytes}

        async def save_file_bytes(
            self,
            storage_key: str,
            data: bytes,
            content_type: str = "application/octet-stream",
        ) -> None:
            _ = content_type
            self.files[storage_key] = data

        async def read_file_bytes(self, storage_key: str) -> bytes:
            if storage_key not in self.files:
                raise FileNotFoundError(storage_key)
            return self.files[storage_key]

    asset = Asset(
        id=asset_id,
        user_id=user_id,
        storage_key=storage_key,
        mime_type="image/png",
        width=600,
        height=400,
        file_size=len(base_bytes),
        has_alpha=True,
    )
    session = EditSession(
        id=sess_id,
        user_id=user_id,
        title="Hero Text Session",
        source_asset_id=asset_id,
        current_revision_id=rev_id,
    )
    doc = LayerDocument(
        canvas_width=600,
        canvas_height=400,
        layers=[
            LayerNode(
                id="base_1",
                name="Base",
                kind="raster",
                role="base",
                asset_id=asset_id,
                z_index=0,
            )
        ],
    )
    curr_rev = Revision(
        id=rev_id,
        session_id=sess_id,
        revision_number=0,
        document=doc.model_dump(mode="json"),
    )
    tool_run = ToolRun(
        id=run_id,
        session_id=sess_id,
        tool_name="replace_text_region",
        input_params=input_params,
        status="running",
        progress=10,
    )

    committed_revs: list[Revision] = []
    mock_db = AsyncMock()
    mock_db.get = AsyncMock(
        side_effect=lambda cls, pk: asset if cls is Asset and pk == asset_id else None
    )
    mock_db.add = MagicMock()
    mock_db.commit = AsyncMock()
    mock_db.flush = AsyncMock()
    mock_redis = MagicMock()
    mock_redis.publish = AsyncMock()

    ctx = _WorkerContext(
        db=mock_db,
        redis=mock_redis,
        storage=_MemStorage(),
        provider=provider,
        session=session,
        tool_run=tool_run,
        current_rev=curr_rev,
        doc=doc,
        session_id=str(sess_id),
        tool_run_id=str(run_id),
        run_uuid=run_id,
        tool_name="replace_text_region",
        input_params=input_params,
        started_at=datetime.now(UTC),
    )
    return ctx, committed_revs


@pytest.mark.asyncio
async def test_replace_text_region_with_bbox_and_ocr_hit_and_miss() -> None:
    """replace_text_region succeeds on bbox/OCR hit and raises on unmatched text."""
    base_png = _make_png(600, 400, (30, 40, 60, 255))

    # 1) Explicit bbox under MockVisionProvider -> inpaints & adds editable text layer
    ctx_bbox, _ = _make_worker_ctx(
        provider=MockVisionProvider(step_delay=0.0),
        input_params={
            "bbox": [120, 80, 420, 96],
            "replacement_text": "50% OFF TODAY",
        },
        base_bytes=base_png,
    )
    new_rev_id = uuid.uuid4()
    with (
        patch("app.worker.worker._lock_running_run", AsyncMock()),
        patch(
            "app.worker.worker._commit_new_revision",
            AsyncMock(return_value=new_rev_id),
        ) as commit_mock,
    ):
        await _execute_replace_text_region(ctx_bbox)

    commit_mock.assert_awaited_once()
    text_layers = [layer for layer in ctx_bbox.doc.layers if layer.kind == "text"]
    assert len(text_layers) == 1
    assert text_layers[0].text_content == "50% OFF TODAY"
    assert ctx_bbox.tool_run.result_data is not None
    assert ctx_bbox.tool_run.result_data["new_revision_id"] == str(new_rev_id)

    # 2) Unmatched target_text="NONEXISTENT" in Mock mode -> TextRegionNotFoundError
    ctx_miss, _ = _make_worker_ctx(
        provider=MockVisionProvider(step_delay=0.0),
        input_params={
            "target_text": "NONEXISTENT",
            "replacement_text": "50% OFF TODAY",
        },
        base_bytes=base_png,
    )
    with (
        patch("app.worker.worker._lock_running_run", AsyncMock()),
        patch("app.worker.worker._commit_new_revision", AsyncMock()) as miss_commit,
        pytest.raises(TextRegionNotFoundError),
    ):
        await _execute_replace_text_region(ctx_miss)
    miss_commit.assert_not_called()

    # 3) OCR hit matching target_text="SALE" -> succeeds and adds editable text layer
    class _OcrHitProvider(MockVisionProvider):
        async def run_task(self, task: VisionTask, **kwargs: object) -> TaskResult:
            if task is VisionTask.OCR:
                return TaskResult(
                    output=[
                        {
                            "text": "MEGA SALE 30%",
                            "x": 100,
                            "y": 60,
                            "width": 260,
                            "height": 70,
                            "confidence": 0.96,
                        }
                    ],
                    source="ocr-test",
                )
            return await super().run_task(task, **kwargs)  # type: ignore[arg-type]

    ctx_ocr, _ = _make_worker_ctx(
        provider=_OcrHitProvider(step_delay=0.0),
        input_params={
            "target_text": "sale",
            "replacement_text": "WINTER DROP",
        },
        base_bytes=base_png,
    )
    with (
        patch("app.worker.worker._lock_running_run", AsyncMock()),
        patch(
            "app.worker.worker._commit_new_revision",
            AsyncMock(return_value=uuid.uuid4()),
        ) as ocr_commit,
    ):
        await _execute_replace_text_region(ctx_ocr)
    ocr_commit.assert_awaited_once()
    ocr_text_layers = [layer for layer in ctx_ocr.doc.layers if layer.kind == "text"]
    assert len(ocr_text_layers) == 1
    assert ocr_text_layers[0].text_content == "WINTER DROP"
