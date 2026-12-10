"""Unit tests for marketing scene templates catalog and session launch API."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

from fastapi import status
import httpx
import pytest

from app.api.auth import get_current_user
from app.core.database import get_db_session
from app.main import app
from app.models.asset import Asset
from app.models.marketing_template import UserMarketingTemplate
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.models.user import User


def _make_user() -> User:
    now = datetime.now(UTC)
    return User(
        id=uuid.uuid4(),
        email="templates-test@example.test",
        password_hash="hash",
        created_at=now,
    )


def _mock_db_with_custom_rows(rows: list[UserMarketingTemplate]) -> MagicMock:
    mock_db = MagicMock()
    scalars_mock = MagicMock()
    scalars_mock.all.return_value = rows
    exec_result = MagicMock()
    exec_result.scalars.return_value = scalars_mock
    mock_db.execute = AsyncMock(return_value=exec_result)
    return mock_db


@pytest.mark.asyncio
async def test_list_marketing_templates_and_filters() -> None:
    """Catalog lists all built-in templates and supports category & ratio filtering."""
    user = _make_user()
    mock_db = _mock_db_with_custom_rows([])
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            all_res = await client.get("/api/marketing-templates")
            assert all_res.status_code == status.HTTP_200_OK
            templates = all_res.json()["templates"]
            assert len(templates) == 8
            categories = {tpl["category"] for tpl in templates}
            assert categories == {
                "ecommerce_hero",
                "lifestyle_scene",
                "model_showcase",
                "promo_poster",
            }

            filtered_res = await client.get(
                "/api/marketing-templates",
                params={"category": "promo_poster", "aspect_ratio": "9:16"},
            )
            assert filtered_res.status_code == status.HTTP_200_OK
            filtered = filtered_res.json()["templates"]
            assert len(filtered) == 1
            assert filtered[0]["id"] == "poster-vertical-launch"
            assert filtered[0]["canvas_width"] == 1080
            assert filtered[0]["canvas_height"] == 1920
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_apply_marketing_template_text_to_image() -> None:
    """Template apply without source asset creates session and enqueues generation."""
    user = _make_user()
    added_objects: list[object] = []

    mock_db = MagicMock()

    def _add(obj: EditSession | Revision | ToolRun) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        added_objects.append(obj)

    mock_db.add = MagicMock(side_effect=_add)
    mock_db.flush = AsyncMock()
    mock_db.commit = AsyncMock()
    mock_db.get = AsyncMock(return_value=None)

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        with (
            patch(
                "app.api.marketing_templates.ensure_queue_slot",
                new_callable=AsyncMock,
            ),
            patch(
                "app.api.marketing_templates.publish_session_event",
                new_callable=AsyncMock,
            ),
            patch(
                "app.api.marketing_templates.QueueService.enqueue_tool_job",
                new_callable=AsyncMock,
                return_value="job-123",
            ) as mock_enqueue,
        ):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                res = await client.post(
                    "/api/marketing-templates/ecommerce-hero-square/apply",
                    json={
                        "subject_prompt": "matte ceramic coffee mug",
                        "candidate_count": 2,
                        "include_text_overlay": True,
                        "locale": "en",
                    },
                )
        assert res.status_code == status.HTTP_201_CREATED
        body = res.json()
        assert body["template_id"] == "ecommerce-hero-square"
        assert body["canvas_width"] == 1080
        assert body["canvas_height"] == 1080
        assert body["tool_run_id"] is not None
        assert "matte ceramic coffee mug" in body["resolved_prompt"]
        mock_enqueue.assert_awaited_once()

        sessions = [o for o in added_objects if isinstance(o, EditSession)]
        revisions = [o for o in added_objects if isinstance(o, Revision)]
        runs = [o for o in added_objects if isinstance(o, ToolRun)]
        assert len(sessions) == 1
        assert len(revisions) == 1
        assert len(runs) == 1
        assert runs[0].input_params["count"] == 2
        assert len(revisions[0].document["layers"]) == 1
        assert revisions[0].document["layers"][0]["kind"] == "text"
        assert revisions[0].document["layers"][0]["text_content"] == "NEW ARRIVAL"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_apply_marketing_template_with_source_asset() -> None:
    """Template apply with an owned asset mounts it without queueing generation."""
    user = _make_user()
    asset_id = uuid.uuid4()
    owned_asset = Asset(
        id=asset_id,
        user_id=user.id,
        storage_key=f"users/{user.id}/assets/{asset_id}.png",
        mime_type="image/png",
        width=800,
        height=800,
        file_size=1024,
        has_alpha=False,
    )
    added_objects: list[object] = []

    mock_db = MagicMock()

    def _add(obj: EditSession | Revision | ToolRun) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        added_objects.append(obj)

    mock_db.add = MagicMock(side_effect=_add)
    mock_db.flush = AsyncMock()
    mock_db.commit = AsyncMock()
    mock_db.get = AsyncMock(return_value=owned_asset)

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            res = await client.post(
                "/api/marketing-templates/ecommerce-hero-square/apply",
                json={
                    "source_asset_id": str(asset_id),
                    "include_text_overlay": False,
                },
            )
        assert res.status_code == status.HTTP_201_CREATED
        body = res.json()
        assert body["tool_run_id"] is None
        revisions = [o for o in added_objects if isinstance(o, Revision)]
        assert len(revisions) == 1
        assert len(revisions[0].document["layers"]) == 1
        assert revisions[0].document["layers"][0]["kind"] == "raster"
        assert revisions[0].document["layers"][0]["asset_id"] == str(asset_id)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_apply_unknown_marketing_template_returns_404() -> None:
    """Unknown template identifiers return 404 with template.not_found error code."""
    user = _make_user()
    mock_db = MagicMock()
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            res = await client.post(
                "/api/marketing-templates/does-not-exist/apply",
                json={},
            )
        assert res.status_code == status.HTTP_404_NOT_FOUND
        assert res.json()["error_code"] == "template.not_found"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_custom_marketing_template_crud_and_immutable_guard() -> None:
    """Custom templates support create/update/delete; built-ins reject mutation."""
    user = _make_user()
    stored: dict[uuid.UUID, UserMarketingTemplate] = {}

    mock_db = MagicMock()

    def _add(obj: UserMarketingTemplate) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        now = datetime.now(UTC)
        if getattr(obj, "created_at", None) is None:
            obj.created_at = now
        if getattr(obj, "updated_at", None) is None:
            obj.updated_at = now
        stored[obj.id] = obj

    def _get(model: object, pk: uuid.UUID) -> UserMarketingTemplate | None:
        if model is UserMarketingTemplate:
            return stored.get(pk)
        return None

    def _delete(obj: UserMarketingTemplate) -> None:
        stored.pop(obj.id, None)

    def _execute(_stmt: object) -> MagicMock:
        scalars_mock = MagicMock()
        scalars_mock.all.return_value = list(stored.values())
        res = MagicMock()
        res.scalars.return_value = scalars_mock
        return res

    mock_db.add = MagicMock(side_effect=_add)
    mock_db.get = AsyncMock(side_effect=_get)
    mock_db.delete = AsyncMock(side_effect=_delete)
    mock_db.commit = AsyncMock()
    mock_db.refresh = AsyncMock()
    mock_db.execute = AsyncMock(side_effect=_execute)

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            # 1. Create custom template
            create_res = await client.post(
                "/api/marketing-templates",
                json={
                    "name": "Brand Marble Hero",
                    "description": "Marble plinth with soft warm light",
                    "category": "ecommerce_hero",
                    "aspect_ratio": "4:5",
                    "prompt_template": "Studio photo of {subject} on white marble",
                    "default_subject": "ceramic vase",
                },
            )
            assert create_res.status_code == status.HTTP_201_CREATED
            created = create_res.json()
            assert created["is_custom"] is True
            assert created["canvas_width"] == 1080
            assert created["canvas_height"] == 1350
            assert len(created["batch_steps"]) == 3
            tpl_id = created["id"]

            # 2. Listed alongside built-in templates
            list_res = await client.get("/api/marketing-templates")
            assert list_res.status_code == status.HTTP_200_OK
            ids = [t["id"] for t in list_res.json()["templates"]]
            assert tpl_id in ids
            assert len(ids) == 9

            # 3. Update custom template
            patch_res = await client.patch(
                f"/api/marketing-templates/{tpl_id}",
                json={"name": "Brand Marble Hero v2"},
            )
            assert patch_res.status_code == status.HTTP_200_OK
            assert patch_res.json()["name_en"] == "Brand Marble Hero v2"

            # 4. Built-in templates reject PATCH/DELETE with 403 template.immutable
            immutable_patch = await client.patch(
                "/api/marketing-templates/ecommerce-hero-square",
                json={"name": "Hacked"},
            )
            assert immutable_patch.status_code == status.HTTP_403_FORBIDDEN
            assert immutable_patch.json()["error_code"] == "template.immutable"

            immutable_del = await client.delete(
                "/api/marketing-templates/ecommerce-hero-square"
            )
            assert immutable_del.status_code == status.HTTP_403_FORBIDDEN
            assert immutable_del.json()["error_code"] == "template.immutable"

            # 5. Delete custom template
            del_res = await client.delete(f"/api/marketing-templates/{tpl_id}")
            assert del_res.status_code == status.HTTP_204_NO_CONTENT
            assert len(stored) == 0
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_apply_marketing_template_bounds_tall_brand_kit_logo() -> None:
    """Tall vertical Brand Kit logo stays within 12% canvas height bound."""
    from app.models.brand_kit import BrandKit

    user = _make_user()
    logo_id = uuid.uuid4()
    brand_kit_id = uuid.uuid4()
    tall_logo = Asset(
        id=logo_id,
        user_id=user.id,
        storage_key=f"users/{user.id}/assets/{logo_id}.png",
        mime_type="image/png",
        width=100,
        height=400,
        file_size=1024,
        has_alpha=True,
    )
    brand_kit = BrandKit(
        id=brand_kit_id,
        user_id=user.id,
        name="Tall Brand",
        logo_asset_id=logo_id,
        palette=["#112233"],
        primary_font="Inter",
        style_prompt="",
        reference_asset_ids=[],
    )
    added_objects: list[object] = []

    mock_db = MagicMock()

    def _add(obj: EditSession | Revision | ToolRun) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        added_objects.append(obj)

    def _get(model: object, pk: uuid.UUID) -> object | None:
        if model is BrandKit and pk == brand_kit_id:
            return brand_kit
        if model is Asset and pk == logo_id:
            return tall_logo
        return None

    mock_db.add = MagicMock(side_effect=_add)
    mock_db.flush = AsyncMock()
    mock_db.commit = AsyncMock()
    mock_db.get = AsyncMock(side_effect=_get)
    asset_scalars = MagicMock()
    asset_scalars.all.return_value = [tall_logo]
    asset_exec = MagicMock()
    asset_exec.scalars.return_value = asset_scalars
    mock_db.execute = AsyncMock(return_value=asset_exec)

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        with (
            patch(
                "app.api.marketing_templates.ensure_queue_slot",
                new_callable=AsyncMock,
            ),
            patch(
                "app.api.marketing_templates.publish_session_event",
                new_callable=AsyncMock,
            ),
            patch(
                "app.api.marketing_templates.QueueService.enqueue_tool_job",
                new_callable=AsyncMock,
                return_value="job-tall-logo",
            ),
        ):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                res = await client.post(
                    "/api/marketing-templates/ecommerce-hero-square/apply",
                    json={
                        "subject_prompt": "glass perfume bottle",
                        "brand_kit_id": str(brand_kit_id),
                        "include_text_overlay": False,
                    },
                )
        assert res.status_code == status.HTTP_201_CREATED
        revisions = [o for o in added_objects if isinstance(o, Revision)]
        assert len(revisions) == 1
        logo_layers = [
            layer
            for layer in revisions[0].document["layers"]
            if layer["name"] == "Brand Logo"
        ]
        assert len(logo_layers) == 1
        transform = logo_layers[0]["transform"]
        canvas_height = revisions[0].document["canvas_height"]
        rendered_height = tall_logo.height * transform["scale_y"]
        assert transform["scale_x"] == pytest.approx(transform["scale_y"])
        assert rendered_height <= canvas_height * 0.12 + 1e-6
        assert rendered_height == pytest.approx(canvas_height * 0.12)
    finally:
        app.dependency_overrides.clear()
