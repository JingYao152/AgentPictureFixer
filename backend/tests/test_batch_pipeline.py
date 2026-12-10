"""Unit tests for multi-image batch processing pipeline API and execution service."""

from __future__ import annotations

from datetime import UTC, datetime
import io
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
import uuid
import zipfile

from fastapi import status
import httpx
import pytest

from app.api.auth import get_current_user
from app.core.database import get_db_session
from app.main import app
from app.models.asset import Asset
from app.models.batch_job import BatchJob, BatchJobItem
from app.models.user import User
from app.providers.mock_provider import MockVisionProvider
from app.schemas.batch import BatchStepSpec
from app.services.batch_svc import _resize_aspect_bytes, apply_batch_step
from app.services.image_svc import inspect_image_bytes
from app.services.quota_svc import QueueFullError
from app.services.storage_svc import StorageService


def _make_user() -> User:
    now = datetime.now(UTC)
    return User(
        id=uuid.uuid4(),
        email="batch-test@example.test",
        password_hash="hash",
        created_at=now,
    )


@pytest.mark.asyncio
async def test_create_batch_rejects_empty_and_over_limit() -> None:
    """Batch creation rejects 0 items (batch.empty) and >20 items (batch.too_large)."""
    user = _make_user()
    mock_db = MagicMock()
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            empty_res = await client.post(
                "/api/batch-jobs",
                json={
                    "title": "Empty",
                    "asset_ids": [],
                    "steps": [{"step_type": "remove_background"}],
                },
            )
            assert empty_res.status_code == status.HTTP_400_BAD_REQUEST
            assert empty_res.json()["error_code"] == "batch.empty"

            too_large_res = await client.post(
                "/api/batch-jobs",
                json={
                    "title": "Too Large",
                    "asset_ids": [str(uuid.uuid4()) for _ in range(21)],
                    "steps": [{"step_type": "remove_background"}],
                },
            )
            assert too_large_res.status_code == status.HTTP_400_BAD_REQUEST
            assert too_large_res.json()["error_code"] == "batch.too_large"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_create_batch_job_valid_enqueues_worker() -> None:
    """Valid batch request persists BatchJob + items and enqueues ARQ job."""
    user = _make_user()
    now = datetime.now(UTC)
    asset_ids = [uuid.uuid4(), uuid.uuid4()]
    owned_assets = [
        Asset(
            id=aid,
            user_id=user.id,
            storage_key=f"users/{user.id}/assets/{aid}.png",
            mime_type="image/png",
            width=400,
            height=400,
            file_size=512,
            has_alpha=False,
        )
        for aid in asset_ids
    ]

    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = owned_assets

    added: list[Any] = []
    mock_db = MagicMock()
    mock_db.execute = AsyncMock(return_value=mock_result)

    def _add(obj: BatchJob | BatchJobItem) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        if isinstance(obj, BatchJob):
            obj.created_at = now
            obj.updated_at = now
        added.append(obj)

    mock_db.add = MagicMock(side_effect=_add)
    mock_db.flush = AsyncMock()
    mock_db.commit = AsyncMock()
    mock_db.refresh = AsyncMock()

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        with (
            patch(
                "app.api.batch.ensure_batch_queue_slot",
                new_callable=AsyncMock,
            ) as mock_quota,
            patch(
                "app.api.batch.QueueService.enqueue_batch_job",
                new_callable=AsyncMock,
                return_value="batch:test",
            ) as mock_enqueue,
        ):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                res = await client.post(
                    "/api/batch-jobs",
                    json={
                        "title": "Spring Catalog",
                        "asset_ids": [str(aid) for aid in asset_ids],
                        "steps": [
                            {"step_type": "remove_background"},
                            {
                                "step_type": "apply_style_preset",
                                "preset_id": "japanese-fresh",
                            },
                        ],
                        "filenames": {str(asset_ids[0]): r"..\..\evil\mug.png"},
                    },
                )
        assert res.status_code == status.HTTP_202_ACCEPTED
        body = res.json()
        assert body["title"] == "Spring Catalog"
        assert body["total_items"] == 2
        assert len(body["items"]) == 2
        assert body["items"][0]["source_filename"] == "mug.png"
        assert body["items"][1]["source_filename"] == "image_02.png"
        mock_quota.assert_awaited_once()
        mock_enqueue.assert_awaited_once()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_create_batch_job_enforces_queue_quota() -> None:
    """Batch creation returns 429 job.queue_full when active batch quota is reached."""
    user = _make_user()
    asset_id = uuid.uuid4()
    owned_asset = Asset(
        id=asset_id,
        user_id=user.id,
        storage_key=f"users/{user.id}/assets/{asset_id}.png",
        mime_type="image/png",
        width=400,
        height=400,
        file_size=512,
        has_alpha=False,
    )
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [owned_asset]
    mock_db = MagicMock()
    mock_db.execute = AsyncMock(return_value=mock_result)

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        with patch(
            "app.api.batch.ensure_batch_queue_slot",
            new_callable=AsyncMock,
            side_effect=QueueFullError(10),
        ):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                res = await client.post(
                    "/api/batch-jobs",
                    json={
                        "title": "Over Quota",
                        "asset_ids": [str(asset_id)],
                        "steps": [{"step_type": "remove_background"}],
                    },
                )
        assert res.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert res.json()["error_code"] == "job.queue_full"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_resize_aspect_bytes_handles_odd_dimensions() -> None:
    """Odd-sized source images resize and smartcrop cleanly without rounding errors."""
    provider = MockVisionProvider(step_delay=0.0)
    odd_bytes = (
        await provider.generate_image("Odd", width=173, height=111, count=1)
    )[0]
    for target_w, target_h in ((1080, 1350), (1080, 1920), (1920, 1080)):
        out = _resize_aspect_bytes(odd_bytes, target_w, target_h)
        meta, _ = inspect_image_bytes(out)
        assert meta.width == target_w
        assert meta.height == target_h


@pytest.mark.asyncio
async def test_apply_batch_steps_pipeline_transforms_image() -> None:
    """Pipeline steps (preset, resize_aspect, remove_bg) produce valid PNGs."""
    provider = MockVisionProvider(step_delay=0.0)
    user_id = uuid.uuid4()
    sample_bytes = (
        await provider.generate_image("Batch sample", width=240, height=180, count=1)
    )[0]

    after_preset = await apply_batch_step(
        sample_bytes,
        BatchStepSpec(step_type="apply_style_preset", preset_id="cinematic"),
        provider=provider,
        user_id=user_id,
    )
    meta_preset, _ = inspect_image_bytes(after_preset)
    assert meta_preset.width == 240
    assert meta_preset.height == 180

    after_resize = await apply_batch_step(
        after_preset,
        BatchStepSpec(step_type="resize_aspect", aspect_ratio="1:1"),
        provider=provider,
        user_id=user_id,
    )
    meta_resize, _ = inspect_image_bytes(after_resize)
    assert meta_resize.width == 1080
    assert meta_resize.height == 1080

    after_bg = await apply_batch_step(
        sample_bytes,
        BatchStepSpec(step_type="remove_background"),
        provider=provider,
        user_id=user_id,
    )
    meta_bg, _ = inspect_image_bytes(after_bg)
    assert bool(meta_bg.has_alpha) is True


@pytest.mark.asyncio
async def test_export_batch_zip_includes_outputs_and_manifest() -> None:
    """ZIP export bundles succeeded outputs and records failures in manifest.json."""
    user = _make_user()
    now = datetime.now(UTC)
    batch_id = uuid.uuid4()
    src_id_1 = uuid.uuid4()
    out_id_1 = uuid.uuid4()
    src_id_2 = uuid.uuid4()

    provider = MockVisionProvider(step_delay=0.0)
    sample_png = (
        await provider.generate_image("Output", width=128, height=128, count=1)
    )[0]
    storage = StorageService()
    out_key = f"users/{user.id}/batches/{batch_id}/{out_id_1}.png"
    await storage.save_file_bytes(out_key, sample_png, "image/png")

    out_asset = Asset(
        id=out_id_1,
        user_id=user.id,
        storage_key=out_key,
        mime_type="image/png",
        width=128,
        height=128,
        file_size=len(sample_png),
        has_alpha=False,
    )
    job = BatchJob(
        id=batch_id,
        user_id=user.id,
        title="Export Test",
        status="partial_failed",
        pipeline_steps=[{"step_type": "remove_background"}],
        total_items=2,
        completed_items=1,
        failed_items=1,
        created_at=now,
        updated_at=now,
    )
    job.items = [
        BatchJobItem(
            id=uuid.uuid4(),
            batch_job_id=batch_id,
            item_index=0,
            source_asset_id=src_id_1,
            output_asset_id=out_id_1,
            source_filename="product-a.jpg",
            status="succeeded",
            progress=100,
        ),
        BatchJobItem(
            id=uuid.uuid4(),
            batch_job_id=batch_id,
            item_index=1,
            source_asset_id=src_id_2,
            output_asset_id=None,
            source_filename="product-b.jpg",
            status="failed",
            progress=10,
            error_code="task.execution_failed",
            error_message="Provider timeout",
        ),
    ]

    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = job
    mock_db = MagicMock()
    mock_db.execute = AsyncMock(return_value=mock_result)
    mock_db.get = AsyncMock(return_value=out_asset)

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            res = await client.get(f"/api/batch-jobs/{batch_id}/export-zip")
        assert res.status_code == status.HTTP_200_OK
        assert res.headers["content-type"] == "application/zip"
        assert res.headers["x-batch-exported-count"] == "1"
        assert res.headers["x-batch-failed-count"] == "1"

        with zipfile.ZipFile(io.BytesIO(res.content), "r") as zf:
            names = set(zf.namelist())
            assert "01_product-a.png" in names
            assert "manifest.json" in names
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            assert manifest["exported_count"] == 1
            assert manifest["failed_count"] == 1
            assert manifest["items"][1]["error_message"] == "Provider timeout"
    finally:
        app.dependency_overrides.clear()
        await storage.delete_file(out_key)


@pytest.mark.asyncio
async def test_create_batch_job_marks_failed_when_enqueue_fails() -> None:
    """Enqueue failure marks the committed BatchJob and items failed and returns 503."""
    user = _make_user()
    now = datetime.now(UTC)
    asset_id = uuid.uuid4()
    owned_asset = Asset(
        id=asset_id,
        user_id=user.id,
        storage_key=f"users/{user.id}/assets/{asset_id}.png",
        mime_type="image/png",
        width=400,
        height=400,
        file_size=512,
        has_alpha=False,
    )
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [owned_asset]

    added: list[Any] = []
    mock_db = MagicMock()
    mock_db.execute = AsyncMock(return_value=mock_result)

    def _add(obj: BatchJob | BatchJobItem) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        if isinstance(obj, BatchJob):
            obj.created_at = now
            obj.updated_at = now
        added.append(obj)

    mock_db.add = MagicMock(side_effect=_add)
    mock_db.flush = AsyncMock()
    mock_db.commit = AsyncMock()
    mock_db.refresh = AsyncMock()

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        with (
            patch(
                "app.api.batch.ensure_batch_queue_slot",
                new_callable=AsyncMock,
            ),
            patch(
                "app.api.batch.QueueService.enqueue_batch_job",
                new_callable=AsyncMock,
                side_effect=RuntimeError("Redis unavailable"),
            ),
        ):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                res = await client.post(
                    "/api/batch-jobs",
                    json={
                        "title": "Redis Down",
                        "asset_ids": [str(asset_id)],
                        "steps": [{"step_type": "remove_background"}],
                    },
                )
        assert res.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert res.json()["error_code"] == "task.execution_failed"
        jobs = [obj for obj in added if isinstance(obj, BatchJob)]
        items = [obj for obj in added if isinstance(obj, BatchJobItem)]
        assert jobs[0].status == "failed"
        assert jobs[0].failed_items == 1
        assert items[0].status == "failed"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_export_batch_zip_caps_long_filenames() -> None:
    """ZIP export truncates long stems so archive member names stay <= 255 chars."""
    user = _make_user()
    now = datetime.now(UTC)
    batch_id = uuid.uuid4()
    src_id = uuid.uuid4()
    out_id = uuid.uuid4()

    provider = MockVisionProvider(step_delay=0.0)
    sample_png = (
        await provider.generate_image("Long", width=64, height=64, count=1)
    )[0]
    storage = StorageService()
    out_key = f"users/{user.id}/batches/{batch_id}/{out_id}.png"
    await storage.save_file_bytes(out_key, sample_png, "image/png")

    out_asset = Asset(
        id=out_id,
        user_id=user.id,
        storage_key=out_key,
        mime_type="image/png",
        width=64,
        height=64,
        file_size=len(sample_png),
        has_alpha=False,
    )
    job = BatchJob(
        id=batch_id,
        user_id=user.id,
        title="Long Name",
        status="completed",
        pipeline_steps=[{"step_type": "remove_background"}],
        total_items=1,
        completed_items=1,
        failed_items=0,
        created_at=now,
        updated_at=now,
    )
    job.items = [
        BatchJobItem(
            id=uuid.uuid4(),
            batch_job_id=batch_id,
            item_index=0,
            source_asset_id=src_id,
            output_asset_id=out_id,
            source_filename=f"{'a' * 251}.png",
            status="succeeded",
            progress=100,
        )
    ]

    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = job
    mock_db = MagicMock()
    mock_db.execute = AsyncMock(return_value=mock_result)
    mock_db.get = AsyncMock(return_value=out_asset)

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            res = await client.get(f"/api/batch-jobs/{batch_id}/export-zip")
        assert res.status_code == status.HTTP_200_OK
        with zipfile.ZipFile(io.BytesIO(res.content), "r") as zf:
            png_names = [n for n in zf.namelist() if n.endswith(".png")]
            assert len(png_names) == 1
            assert len(png_names[0]) <= 255
    finally:
        app.dependency_overrides.clear()
        await storage.delete_file(out_key)
