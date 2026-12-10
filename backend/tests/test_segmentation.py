"""Integration tests for point-click object segmentation endpoint."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock
import uuid

from fastapi import status
import httpx
import pytest

from app.api.auth import get_current_user
from app.api.segmentation import get_segmentation_provider
from app.api.selection import get_selection_service
from app.core.database import get_db_session
from app.main import app
from app.models.asset import Asset
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.user import User
from app.providers.base import TaskResult
from app.providers.cloud_provider import ProviderUnavailableError
from app.providers.mock_provider import MockVisionProvider
from app.services.selection_svc import SelectionState
from app.services.storage_svc import StorageService


def _build_context(
    width: int = 200, height: int = 200
) -> tuple[User, uuid.UUID, uuid.UUID, uuid.UUID, AsyncMock]:
    """Build the owned session, asset, revision, and mocked database.

    Returns:
        The user, session id, asset id, revision id, and mocked database.
    """
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    user = User(
        id=user_id,
        email="{{EMAIL_s6c6uh78}}",
        password_hash="mock_hash",
        created_at=now,
    )
    sess_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    rev_id = uuid.uuid4()

    session = EditSession(
        id=sess_id,
        user_id=user_id,
        title="Segment Session",
        current_revision_id=rev_id,
        created_at=now,
        updated_at=now,
    )
    asset = Asset(
        id=asset_id,
        user_id=user_id,
        storage_key="test_img.png",
        mime_type="image/png",
        width=width,
        height=height,
        file_size=1024,
        has_alpha=False,
        blurhash="L6PZfSi_.AyE",
    )
    revision = Revision(
        id=rev_id,
        session_id=sess_id,
        revision_number=1,
        document={
            "canvas_width": width,
            "canvas_height": height,
            "layers": [
                {
                    "id": "layer_subject",
                    "name": "Subject",
                    "kind": "raster",
                    "role": "subject",
                    "asset_id": str(asset_id),
                }
            ],
        },
        created_at=now,
    )

    db = AsyncMock()

    def mock_get(entity_cls: type[object], pk: object) -> object | None:
        if entity_cls is EditSession:
            return session
        if entity_cls is Asset and pk == asset_id:
            return asset
        return None

    db.get.side_effect = mock_get
    db.add = MagicMock()
    rev_res = MagicMock()
    rev_res.scalar_one_or_none.return_value = revision
    db.execute.return_value = rev_res
    return user, sess_id, asset_id, rev_id, db


def _override_dependencies(
    user: User,
    db: AsyncMock,
    provider: object,
    selection: object,
) -> None:
    """Install request dependency overrides for one test."""
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    app.dependency_overrides[get_segmentation_provider] = lambda: provider
    app.dependency_overrides[get_selection_service] = lambda: selection


@pytest.mark.asyncio
async def test_segment_point_success(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify a valid point click persists a normalized mask asset."""
    user, sess_id, _, _, db = _build_context()
    image = (await MockVisionProvider(step_delay=0.0).generate_image("x", 200, 200, 1))[
        0
    ]
    monkeypatch.setattr(
        StorageService, "read_file_bytes", AsyncMock(return_value=image)
    )
    monkeypatch.setattr(StorageService, "save_file_bytes", AsyncMock())
    selection = MagicMock()
    selection.commit = AsyncMock(return_value=SelectionState())

    _override_dependencies(user, db, MockVisionProvider(step_delay=0.0), selection)
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/sessions/{sess_id}/segment-point",
                json={"layer_id": "layer_subject", "x": 100.0, "y": 100.0},
            )
            assert resp.status_code == status.HTTP_200_OK
            data = resp.json()
            assert "mask_asset_id" in data
            assert data["width"] == 200
            assert data["height"] == 200
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_segment_point_forwards_all_refinement_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Multi-point payloads take precedence and reach the provider unchanged."""
    user, sess_id, _, _, db = _build_context()
    image = (await MockVisionProvider(step_delay=0.0).generate_image("x", 200, 200, 1))[
        0
    ]
    mask = await MockVisionProvider(step_delay=0.0).segment(
        image, [{"x": 100, "y": 100}]
    )
    monkeypatch.setattr(
        StorageService, "read_file_bytes", AsyncMock(return_value=image)
    )
    monkeypatch.setattr(StorageService, "save_file_bytes", AsyncMock())
    provider = MagicMock()
    provider.run_task = AsyncMock(
        return_value=TaskResult(output=mask, source="cloud:sam/sam2")
    )
    selection = MagicMock()
    selection.commit = AsyncMock(return_value=SelectionState())

    _override_dependencies(user, db, provider, selection)
    points = [
        {"x": 100.0, "y": 100.0, "label": "foreground"},
        {"x": 10.0, "y": 10.0, "label": "background"},
    ]
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/sessions/{sess_id}/segment-point",
                json={"layer_id": "layer_subject", "x": 0, "y": 0, "points": points},
            )
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == status.HTTP_200_OK
    assert provider.run_task.call_args.kwargs["points"] == points


@pytest.mark.asyncio
async def test_segment_point_provider_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No real segmentation provider returns a stable error, not a placeholder."""
    user, sess_id, _, _, db = _build_context()
    monkeypatch.setattr(
        StorageService, "read_file_bytes", AsyncMock(return_value=b"image")
    )
    provider = MagicMock()
    provider.run_task = AsyncMock(
        side_effect=ProviderUnavailableError("No provider declares this task")
    )
    selection = MagicMock()

    _override_dependencies(user, db, provider, selection)
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/sessions/{sess_id}/segment-point",
                json={"layer_id": "layer_subject", "x": 100.0, "y": 100.0},
            )
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert resp.json()["error_code"] == "segment.provider_unavailable"
    selection.commit.assert_not_called()


@pytest.mark.asyncio
async def test_segment_point_out_of_bounds() -> None:
    """Verify clicking outside layer boundaries raises 400 Bad Request."""
    user, sess_id, _, _, db = _build_context(width=100, height=100)
    _override_dependencies(user, db, MagicMock(), MagicMock())
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/sessions/{sess_id}/segment-point",
                json={"layer_id": "layer_subject", "x": 150.0, "y": 50.0},
            )
            assert resp.status_code == status.HTTP_400_BAD_REQUEST
            assert "exceed layer bounds" in resp.json()["detail"]
    finally:
        app.dependency_overrides.clear()
