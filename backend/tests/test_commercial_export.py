"""Unit tests for commercial export pixel guards and 8-bit sRGB normalization."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

from fastapi import status
import httpx
import pytest
import pyvips

from app.api.auth import get_current_user
from app.api.export import _finalize_raster_export
from app.core.config import settings
from app.core.database import get_db_session
from app.main import app
from app.models.asset import Asset
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.user import User


def _make_user() -> User:
    return User(
        id=uuid.uuid4(),
        email="commercial-export@example.test",
        password_hash="hash",
        created_at=datetime.now(UTC),
    )


def _setup_large_session_db(
    user: User,
    width: int = 4000,
    height: int = 4000,
) -> tuple[EditSession, AsyncMock]:
    now = datetime.now(UTC)
    sess_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    rev_id = uuid.uuid4()
    session = EditSession(
        id=sess_id,
        user_id=user.id,
        title="Oversized Commercial Export",
        current_revision_id=rev_id,
        created_at=now,
        updated_at=now,
    )
    asset = Asset(
        id=asset_id,
        user_id=user.id,
        storage_key=f"sessions/{sess_id}/assets/{asset_id}.png",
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
    return session, mock_db


@pytest.mark.asyncio
async def test_export_rejects_oversized_intermediate_render_before_downscale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Intermediate render_w * render_h > max_output_pixels rejects before render."""
    user = _make_user()
    session, mock_db = _setup_large_session_db(user, 4000, 4000)
    monkeypatch.setattr(settings, "export_max_output_pixels", 67_108_864)

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        with patch("app.api.export.render_document") as mock_render:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                res = await client.post(
                    f"/api/sessions/{session.id}/export",
                    json={
                        "scale": 4.0,
                        "ai_upscale": "none",
                        "preset_id": "taobao_main",
                    },
                )
        assert res.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert res.json()["error_code"] == "export.pixel_limit_exceeded"
        mock_render.assert_not_called()
    finally:
        app.dependency_overrides.clear()


def test_finalize_raster_export_normalizes_16bit_and_grayscale_to_8bit_srgb() -> None:
    """_finalize_raster_export handles 16-bit RGB and 1-band grayscale buffers."""
    img_16bit = (
        pyvips.Image.black(64, 48)
        .new_from_image([32768, 16384, 49152])
        .copy(interpretation="rgb16")
        .cast("ushort")
    )
    png_16bit = bytes(img_16bit.write_to_buffer(".png"))

    out_contain = _finalize_raster_export(
        png_16bit,
        fmt="png",
        quality=90,
        target_width=100,
        target_height=100,
        fit_mode="contain",
        background_color=None,
    )
    decoded_contain = pyvips.Image.new_from_buffer(out_contain, "")
    assert (decoded_contain.width, decoded_contain.height) == (100, 100)
    assert decoded_contain.interpretation == "srgb"
    assert decoded_contain.format == "uchar"

    img_gray = (
        pyvips.Image.black(64, 48)
        .new_from_image([128])
        .copy(interpretation="b-w")
        .cast("uchar")
    )
    png_gray = bytes(img_gray.write_to_buffer(".png"))

    out_jpeg = _finalize_raster_export(
        png_gray,
        fmt="jpeg",
        quality=85,
        target_width=80,
        target_height=80,
        fit_mode="contain",
        background_color=None,
    )
    decoded_jpeg = pyvips.Image.new_from_buffer(out_jpeg, "")
    assert (decoded_jpeg.width, decoded_jpeg.height) == (80, 80)
    assert decoded_jpeg.interpretation == "srgb"
    assert decoded_jpeg.format == "uchar"
    assert decoded_jpeg.bands == 3
