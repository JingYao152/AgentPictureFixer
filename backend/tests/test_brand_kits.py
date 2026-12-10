"""Unit tests for Brand Kit CRUD, ownership, stale filtering, and pipelines."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

from fastapi import status
import httpx
import pytest
import pyvips

from app.api.auth import get_current_user
from app.core.database import get_db_session
from app.main import app
from app.models.asset import Asset
from app.models.batch_job import BatchJob, BatchJobItem
from app.models.brand_kit import BrandKit
from app.models.marketing_template import UserMarketingTemplate
from app.models.revision import Revision
from app.models.user import User
from app.providers.mock_provider import MockVisionProvider
from app.services.batch_svc import run_batch_item_job, run_batch_job
from app.services.brand_kit_svc import resolve_runtime_brand_kit
from app.services.storage_svc import StorageService

if TYPE_CHECKING:
    from pathlib import Path

    from app.providers.tasks import VisionTask


def _make_user(email: str = "brand-test@example.test") -> User:
    return User(
        id=uuid.uuid4(),
        email=email,
        password_hash="hash",
        created_at=datetime.now(UTC),
    )


def _make_png(
    width: int = 128,
    height: int = 128,
    rgb: tuple[int, int, int] = (200, 120, 80),
) -> bytes:
    img = pyvips.Image.black(width, height).new_from_image(list(rgb))
    return bytes(img.write_to_buffer(".png"))


def _make_asset(user_id: uuid.UUID, width: int = 128, height: int = 128) -> Asset:
    aid = uuid.uuid4()
    return Asset(
        id=aid,
        user_id=user_id,
        storage_key=f"users/{user_id}/assets/{aid}.png",
        mime_type="image/png",
        width=width,
        height=height,
        file_size=1024,
        has_alpha=True,
    )


class _InMemoryDB:
    """Minimal async DB double supporting CRUD methods for unit tests."""

    def __init__(self) -> None:
        self.brand_kits: dict[uuid.UUID, BrandKit] = {}
        self.assets: dict[uuid.UUID, Asset] = {}
        self.templates: dict[uuid.UUID, UserMarketingTemplate] = {}
        self.batch_jobs: dict[uuid.UUID, BatchJob] = {}
        self.batch_items: dict[uuid.UUID, BatchJobItem] = {}
        self.added: list[object] = []

    def add(self, obj: object) -> None:
        self.added.append(obj)
        now = datetime.now(UTC)
        if getattr(obj, "id", None) is None and hasattr(obj, "id"):
            obj.id = uuid.uuid4()  # type: ignore[attr-defined]
        if hasattr(obj, "created_at") and getattr(obj, "created_at", None) is None:
            obj.created_at = now  # type: ignore[attr-defined]
        if hasattr(obj, "updated_at") and getattr(obj, "updated_at", None) is None:
            obj.updated_at = now  # type: ignore[attr-defined]
        if isinstance(obj, BrandKit):
            self.brand_kits[obj.id] = obj
        elif isinstance(obj, Asset):
            self.assets[obj.id] = obj
        elif isinstance(obj, UserMarketingTemplate):
            self.templates[obj.id] = obj
        elif isinstance(obj, BatchJob):
            self.batch_jobs[obj.id] = obj
        elif isinstance(obj, BatchJobItem):
            self.batch_items[obj.id] = obj

    async def get(self, model: type[object], ident: uuid.UUID) -> object | None:
        if model is BrandKit:
            return self.brand_kits.get(ident)
        if model is Asset:
            return self.assets.get(ident)
        if model is UserMarketingTemplate:
            return self.templates.get(ident)
        if model is BatchJob:
            return self.batch_jobs.get(ident)
        if model is BatchJobItem:
            return self.batch_items.get(ident)
        return None

    async def delete(self, obj: object) -> None:
        if isinstance(obj, BrandKit):
            self.brand_kits.pop(obj.id, None)
            for tpl in self.templates.values():
                if tpl.brand_kit_id == obj.id:
                    tpl.brand_kit_id = None

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def refresh(self, obj: object) -> None:
        if hasattr(obj, "updated_at"):
            obj.updated_at = datetime.now(UTC)  # type: ignore[attr-defined]

    async def execute(self, stmt: object) -> MagicMock:
        compiled = str(stmt)
        res = MagicMock()
        scalars = MagicMock()
        if "FROM assets" in compiled:
            params = stmt.compile().params  # type: ignore[attr-defined]
            uid = next((v for k, v in params.items() if "user_id" in k), None)
            in_ids = next(
                (v for v in params.values() if isinstance(v, (list, set, tuple))),
                None,
            )
            filtered_assets = [
                a
                for a in self.assets.values()
                if (uid is None or a.user_id == uid)
                and (in_ids is None or a.id in in_ids)
            ]
            selected_cols = list(stmt.selected_columns)  # type: ignore[attr-defined]
            if len(selected_cols) == 1:
                scalars.all.return_value = [a.id for a in filtered_assets]
            else:
                scalars.all.return_value = filtered_assets
        elif "FROM brand_kits" in compiled:
            params = stmt.compile().params  # type: ignore[attr-defined]
            uid = next((v for k, v in params.items() if "user_id" in k), None)
            kits = [
                k for k in self.brand_kits.values() if uid is None or k.user_id == uid
            ]
            scalars.all.return_value = kits
        elif "UPDATE batch_job_items" in compiled:
            item = next(iter(self.batch_items.values()), None)
            if item is not None:
                item.status = "succeeded"
                item.progress = 100
                res.scalar_one_or_none.return_value = item.id
            else:
                res.scalar_one_or_none.return_value = None
        elif "UPDATE batch_jobs" in compiled:
            job = next(iter(self.batch_jobs.values()), None)
            if job is not None and "completed_items" in compiled:
                job.completed_items += 1
                res.one.return_value = (
                    job.total_items,
                    job.completed_items,
                    job.failed_items,
                    job.status,
                )
            elif job is not None:
                job.status = "completed"
                res.scalar_one_or_none.return_value = job.id
            else:
                res.scalar_one_or_none.return_value = None
        elif "FROM batch_job_items" in compiled:
            item = next(iter(self.batch_items.values()), None)
            res.scalar_one_or_none.return_value = item
            scalars.all.return_value = list(self.batch_items.values())
        elif "FROM batch_jobs" in compiled:
            job = next(iter(self.batch_jobs.values()), None)
            res.scalar_one_or_none.return_value = job
            scalars.all.return_value = list(self.batch_jobs.values())
        else:
            scalars.all.return_value = []
        res.scalars.return_value = scalars
        return res


@pytest.mark.asyncio
async def test_brand_kit_crud_and_asset_ownership() -> None:
    """Create, list, update, delete a BrandKit and reject unowned assets with 404."""
    user = _make_user("owner@example.test")
    other = _make_user("other@example.test")
    db = _InMemoryDB()
    owned_logo = _make_asset(user.id)
    owned_ref = _make_asset(user.id)
    foreign_asset = _make_asset(other.id)
    db.add(owned_logo)
    db.add(owned_ref)
    db.add(foreign_asset)

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            # Reject unowned logo
            bad_logo = await client.post(
                "/api/brand-kits",
                json={"name": "Bad", "logo_asset_id": str(foreign_asset.id)},
            )
            assert bad_logo.status_code == status.HTTP_404_NOT_FOUND
            assert bad_logo.json()["error_code"] == "asset.not_found"

            # Reject unowned reference asset
            bad_ref = await client.post(
                "/api/brand-kits",
                json={"name": "BadRef", "reference_asset_ids": [str(foreign_asset.id)]},
            )
            assert bad_ref.status_code == status.HTTP_404_NOT_FOUND
            assert bad_ref.json()["error_code"] == "asset.not_found"

            # Create valid BrandKit
            create_res = await client.post(
                "/api/brand-kits",
                json={
                    "name": "Nordic Studio",
                    "description": "Clean daylight look",
                    "logo_asset_id": str(owned_logo.id),
                    "palette": ["#d9232e", "#111827", "#f8fafc"],
                    "primary_font": "Noto Sans SC",
                    "style_prompt": "minimalist warm studio",
                    "reference_asset_ids": [str(owned_ref.id)],
                },
            )
            assert create_res.status_code == status.HTTP_201_CREATED
            created = create_res.json()
            kit_id = created["id"]
            assert created["palette"] == ["#D9232E", "#111827", "#F8FAFC"]
            assert created["primary_font"] == "Noto Sans SC"

            # List reflects creation
            list_res = await client.get("/api/brand-kits")
            assert list_res.status_code == status.HTTP_200_OK
            assert len(list_res.json()) == 1

            # PATCH rejects foreign asset
            bad_patch = await client.patch(
                f"/api/brand-kits/{kit_id}",
                json={"logo_asset_id": str(foreign_asset.id)},
            )
            assert bad_patch.status_code == status.HTTP_404_NOT_FOUND
            assert bad_patch.json()["error_code"] == "asset.not_found"

            # PATCH updates palette
            patch_res = await client.patch(
                f"/api/brand-kits/{kit_id}",
                json={"palette": ["#0EA5E9", "#0F172A"]},
            )
            assert patch_res.status_code == status.HTTP_200_OK
            assert patch_res.json()["palette"] == ["#0EA5E9", "#0F172A"]

            # DELETE returns 204
            del_res = await client.delete(f"/api/brand-kits/{kit_id}")
            assert del_res.status_code == status.HTTP_204_NO_CONTENT

            list_after = await client.get("/api/brand-kits")
            assert list_after.json() == []
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_runtime_brand_kit_filters_stale_references() -> None:
    """resolve_runtime_brand_kit silently drops deleted reference_asset_ids."""
    user = _make_user()
    db = _InMemoryDB()
    valid_ref = _make_asset(user.id)
    deleted_ref_id = uuid.uuid4()
    db.add(valid_ref)
    kit = BrandKit(
        id=uuid.uuid4(),
        user_id=user.id,
        name="Stale Ref Kit",
        palette=["#D9232E"],
        primary_font="Noto Sans SC",
        style_prompt="warm studio",
        reference_asset_ids=[str(valid_ref.id), str(deleted_ref_id)],
    )
    db.add(kit)

    resolved = await resolve_runtime_brand_kit(db, user.id, kit.id)  # type: ignore[arg-type]
    assert resolved is not None
    assert resolved.valid_reference_asset_ids == (valid_ref.id,)


@pytest.mark.asyncio
async def test_apply_marketing_template_inherits_brand_kit() -> None:
    """Custom template bound to BrandKit injects prompt, font, color, and logo."""
    user = _make_user()
    db = _InMemoryDB()
    logo = _make_asset(user.id, width=200, height=100)
    src = _make_asset(user.id, width=1080, height=1080)
    db.add(logo)
    db.add(src)
    kit = BrandKit(
        id=uuid.uuid4(),
        user_id=user.id,
        name="Brand A",
        logo_asset_id=logo.id,
        palette=["#D9232E", "#FFFFFF"],
        primary_font="Noto Sans SC",
        style_prompt="minimalist warm studio",
        reference_asset_ids=[str(uuid.uuid4())],  # stale ref should be filtered
    )
    db.add(kit)
    tpl = UserMarketingTemplate(
        id=uuid.uuid4(),
        user_id=user.id,
        name="Hero Custom",
        description="Custom hero",
        category="ecommerce_hero",
        aspect_ratio="1:1",
        prompt_template="Studio shot of {subject}",
        default_subject="ceramic mug",
        batch_steps=[],
        default_text_layers=[
            {
                "name": "Headline",
                "text_en": "NEW",
                "text_zh": "新品",
                "x": 64.0,
                "y": 64.0,
                "font_size": 48,
                "font_family": "Inter",
                "font_color": "#FFFFFF",
            }
        ],
        brand_kit_id=kit.id,
        accent_gradient="linear-gradient(135deg, #0ea5e9 0%, #1e293b 100%)",
    )
    db.add(tpl)

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            res = await client.post(
                f"/api/marketing-templates/{tpl.id}/apply",
                json={"source_asset_id": str(src.id), "locale": "zh"},
            )
            assert res.status_code == status.HTTP_201_CREATED
            body = res.json()
            assert "minimalist warm studio" in body["resolved_prompt"]
            revs = [obj for obj in db.added if isinstance(obj, Revision)]
            assert len(revs) == 1
            layers = revs[0].document["layers"]
            text_layers = [layer for layer in layers if layer["kind"] == "text"]
            assert len(text_layers) == 1
            assert text_layers[0]["font_family"] == "Noto Sans SC"
            assert text_layers[0]["font_color"] == "#D9232E"
            logo_layers = [layer for layer in layers if layer["name"] == "Brand Logo"]
            assert len(logo_layers) == 1
            assert logo_layers[0]["asset_id"] == str(logo.id)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_batch_job_rejects_unowned_brand_kit_and_executes_logo_composite(
    tmp_path: Path,
) -> None:
    """Batch creation rejects unowned BrandKit (404) and applies style + logo."""
    user = _make_user()
    other = _make_user("stranger@example.test")
    db = _InMemoryDB()
    src_asset = _make_asset(user.id, width=256, height=256)
    logo_asset = _make_asset(user.id, width=64, height=64)
    db.add(src_asset)
    db.add(logo_asset)
    foreign_kit = BrandKit(
        id=uuid.uuid4(),
        user_id=other.id,
        name="Other Kit",
        palette=[],
        primary_font="Inter",
        style_prompt="",
        reference_asset_ids=[],
    )
    owned_kit = BrandKit(
        id=uuid.uuid4(),
        user_id=user.id,
        name="Nordic Kit",
        logo_asset_id=logo_asset.id,
        palette=["#111827"],
        primary_font="Inter",
        style_prompt="Nordic pastel daylight aesthetic",
        reference_asset_ids=[str(uuid.uuid4())],
    )
    db.add(foreign_kit)
    db.add(owned_kit)

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            bad = await client.post(
                "/api/batch-jobs",
                json={
                    "title": "Bad Kit Batch",
                    "asset_ids": [str(src_asset.id)],
                    "steps": [{"step_type": "remove_background"}],
                    "brand_kit_id": str(foreign_kit.id),
                    "apply_brand_logo": True,
                },
            )
            assert bad.status_code == status.HTTP_404_NOT_FOUND
            assert bad.json()["error_code"] == "brand_kit.not_found"

            with (
                patch("app.api.batch.ensure_batch_queue_slot", AsyncMock()),
                patch("app.api.batch.QueueService.enqueue_batch_job", AsyncMock()),
            ):
                ok = await client.post(
                    "/api/batch-jobs",
                    json={
                        "title": "Branded Batch",
                        "asset_ids": [str(src_asset.id)],
                        "steps": [
                            {
                                "step_type": "replace_background",
                                "prompt": "minimal table",
                            }
                        ],
                        "brand_kit_id": str(owned_kit.id),
                        "apply_brand_logo": True,
                    },
                )
            assert ok.status_code == status.HTTP_202_ACCEPTED
            data = ok.json()
            assert data["brand_kit_id"] == str(owned_kit.id)
            assert data["apply_brand_logo"] is True
    finally:
        app.dependency_overrides.clear()

    # Now execute run_batch_job and verify style prompt injection & logo composite
    class _MemStorage(StorageService):
        def __init__(self) -> None:
            self.files: dict[str, bytes] = {}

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

    _ = tmp_path
    storage = _MemStorage()
    await storage.save_file_bytes(
        src_asset.storage_key, _make_png(256, 256, (100, 120, 140)), "image/png"
    )
    await storage.save_file_bytes(
        logo_asset.storage_key, _make_png(64, 64, (255, 0, 0)), "image/png"
    )

    job = next(iter(db.batch_jobs.values()))
    job.items = list(db.batch_items.values())

    class _SessionCtx:
        async def __aenter__(self) -> _InMemoryDB:
            return db

        async def __aexit__(self, *args: object) -> None:
            return None

    captured_prompts: list[str] = []
    mock_provider = MockVisionProvider()
    orig_run_task = mock_provider.run_task

    async def _spy_run_task(task: VisionTask, **kwargs: object) -> object:
        if kwargs.get("prompt"):
            captured_prompts.append(str(kwargs["prompt"]))
        return await orig_run_task(task, **kwargs)  # type: ignore[arg-type]

    mock_provider.run_task = _spy_run_task  # type: ignore[method-assign]
    fake_redis = MagicMock()
    fake_redis.publish = AsyncMock()
    fake_redis.set = AsyncMock(return_value=True)
    fake_redis.eval = AsyncMock(return_value=1)
    fake_redis.delete = AsyncMock(return_value=1)
    fake_arq = MagicMock()
    fake_arq.enqueue_job = AsyncMock()

    with patch("app.services.batch_svc.load_user_config", AsyncMock(return_value=None)):
        dispatch_summary = await run_batch_job(
            lambda: _SessionCtx(),  # type: ignore[arg-type]
            fake_redis,
            mock_provider,
            job.id,
            storage=storage,
            arq_pool=fake_arq,
        )
        assert dispatch_summary["status"] == "running"
        assert fake_arq.enqueue_job.await_count == 1
        summary = await run_batch_item_job(
            lambda: _SessionCtx(),  # type: ignore[arg-type]
            fake_redis,
            mock_provider,
            job.id,
            job.items[0].id,
            storage=storage,
        )

    assert summary["batch_status"] == "completed"
    assert summary["completed_items"] == 1
    assert any("Nordic pastel daylight aesthetic" in p for p in captured_prompts)
