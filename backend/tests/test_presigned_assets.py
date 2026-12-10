"""Tests for presigned asset upload, chunked spooling, and redirect serving."""

from __future__ import annotations

from datetime import UTC, datetime
from io import BytesIO
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock
import uuid

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app.api import assets as assets_api
from app.api.auth import get_current_user
from app.core.database import get_db_session
from app.main import app
from app.models.asset import Asset

if TYPE_CHECKING:
    from pathlib import Path


class _FakeCacheRedis:
    """In-memory async Redis stub for upload intent tests."""

    def __init__(self) -> None:
        self.store: dict[str, tuple[str, int | None]] = {}

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self.store[key] = (value, ex)
        return True

    async def get(self, key: str) -> str | None:
        entry = self.store.get(key)
        return entry[0] if entry is not None else None

    async def delete(self, key: str) -> int:
        return 1 if self.store.pop(key, None) is not None else 0


def _make_png_bytes(width: int = 8, height: int = 6) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (width, height), color=(12, 34, 56)).save(buf, format="PNG")
    return buf.getvalue()


def _make_user() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        email="presign@example.com",
        is_active=True,
    )


def test_presign_and_complete_cloud_happy_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cloud mode issues a presigned PUT URL and /complete persists Asset."""
    user = _make_user()
    fake_redis = _FakeCacheRedis()
    png_bytes = _make_png_bytes(16, 12)

    saved_assets: list[Asset] = []

    def _fake_refresh(obj: Asset) -> None:
        if obj.created_at is None:
            obj.created_at = datetime.now(UTC)

    mock_db = SimpleNamespace(
        add=lambda obj: saved_assets.append(obj),
        commit=AsyncMock(),
        refresh=AsyncMock(side_effect=_fake_refresh),
    )

    monkeypatch.setattr(
        assets_api.queue_svc, "get_cache_redis_client", lambda: fake_redis
    )
    monkeypatch.setattr(assets_api.storage_service, "provider", "s3")
    monkeypatch.setattr(
        assets_api.storage_service,
        "generate_presigned_upload_url",
        AsyncMock(return_value="https://r2.example.com/presigned-put"),
    )
    monkeypatch.setattr(
        assets_api.storage_service,
        "head_object",
        AsyncMock(
            return_value={"content_length": len(png_bytes), "content_type": "image/png"}
        ),
    )
    monkeypatch.setattr(
        assets_api.storage_service,
        "read_file_bytes",
        AsyncMock(return_value=png_bytes),
    )

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        client = TestClient(app)
        presign_resp = client.post(
            "/api/assets/presign",
            json={
                "content_type": "image/png",
                "file_size": len(png_bytes),
                "filename": "photo.png",
            },
        )
        assert presign_resp.status_code == 200
        body = presign_resp.json()
        assert body["upload_url"] == "https://r2.example.com/presigned-put"
        assert body["method"] == "PUT"
        assert body["fallback_direct_upload"] is False
        assert body["expires_in"] == 900

        intent_key = f"upload:intent:{body['asset_id']}"
        assert intent_key in fake_redis.store
        assert fake_redis.store[intent_key][1] == 900

        complete_resp = client.post(
            "/api/assets/complete",
            json={"asset_id": body["asset_id"]},
        )
        assert complete_resp.status_code == 201
        asset_body = complete_resp.json()
        assert asset_body["id"] == body["asset_id"]
        assert asset_body["width"] == 16
        assert asset_body["height"] == 12
        assert asset_body["mime_type"] == "image/png"
        assert intent_key not in fake_redis.store
        assert len(saved_assets) == 1
        mock_db.commit.assert_awaited_once()
    finally:
        app.dependency_overrides.clear()


def test_presign_local_fallback_and_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Local mode sets fallback_direct_upload=True and rejects bad MIME/size."""
    user = _make_user()
    fake_redis = _FakeCacheRedis()
    monkeypatch.setattr(
        assets_api.queue_svc, "get_cache_redis_client", lambda: fake_redis
    )
    monkeypatch.setattr(assets_api.storage_service, "provider", "local")

    app.dependency_overrides[get_current_user] = lambda: user
    try:
        client = TestClient(app)
        ok_resp = client.post(
            "/api/assets/presign",
            json={"content_type": "image/jpeg", "file_size": 1024},
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["fallback_direct_upload"] is True
        assert ok_resp.json()["upload_url"] == "/api/assets/upload"

        bad_mime = client.post(
            "/api/assets/presign",
            json={"content_type": "application/pdf", "file_size": 1024},
        )
        assert bad_mime.status_code == 400

        too_big = client.post(
            "/api/assets/presign",
            json={
                "content_type": "image/png",
                "file_size": assets_api.MAX_FILE_SIZE + 1,
            },
        )
        assert too_big.status_code == 413
    finally:
        app.dependency_overrides.clear()


def test_complete_rejects_foreign_user_and_deletes_orphan_on_db_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Foreign user gets 404; DB commit failure triggers compensating object delete."""
    owner = _make_user()
    other_user = _make_user()
    fake_redis = _FakeCacheRedis()
    png_bytes = _make_png_bytes(10, 10)
    delete_mock = AsyncMock()

    monkeypatch.setattr(
        assets_api.queue_svc, "get_cache_redis_client", lambda: fake_redis
    )
    monkeypatch.setattr(assets_api.storage_service, "provider", "s3")
    monkeypatch.setattr(
        assets_api.storage_service,
        "generate_presigned_upload_url",
        AsyncMock(return_value="https://r2.example.com/put"),
    )
    monkeypatch.setattr(
        assets_api.storage_service,
        "head_object",
        AsyncMock(return_value={"content_length": len(png_bytes)}),
    )
    monkeypatch.setattr(
        assets_api.storage_service,
        "read_file_bytes",
        AsyncMock(return_value=png_bytes),
    )
    monkeypatch.setattr(assets_api.storage_service, "delete_file", delete_mock)

    app.dependency_overrides[get_current_user] = lambda: owner
    try:
        client = TestClient(app)
        presign_body = client.post(
            "/api/assets/presign",
            json={"content_type": "image/png", "file_size": len(png_bytes)},
        ).json()

        # Foreign user cannot complete owner's intent
        app.dependency_overrides[get_current_user] = lambda: other_user
        foreign_resp = client.post(
            "/api/assets/complete",
            json={"asset_id": presign_body["asset_id"]},
        )
        assert foreign_resp.status_code == 404

        # DB failure triggers compensating delete
        failing_db = SimpleNamespace(
            add=lambda _obj: None,
            commit=AsyncMock(side_effect=RuntimeError("db down")),
            refresh=AsyncMock(),
        )
        app.dependency_overrides[get_current_user] = lambda: owner
        app.dependency_overrides[get_db_session] = lambda: failing_db
        with pytest.raises(RuntimeError, match="db down"):
            client.post(
                "/api/assets/complete",
                json={"asset_id": presign_body["asset_id"]},
            )
        delete_mock.assert_awaited_once_with(presign_body["storage_key"])
    finally:
        app.dependency_overrides.clear()


def test_direct_upload_enforces_chunked_limit_and_orphan_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /api/assets/upload enforces 413 on overflow and cleans orphans."""
    user = _make_user()
    png_bytes = _make_png_bytes(8, 8)
    delete_mock = AsyncMock()
    save_mock = AsyncMock(return_value="ignored")

    monkeypatch.setattr(assets_api.storage_service, "save_file_bytes", save_mock)
    monkeypatch.setattr(assets_api.storage_service, "delete_file", delete_mock)

    app.dependency_overrides[get_current_user] = lambda: user
    try:
        client = TestClient(app)

        # Tighten MAX_FILE_SIZE to verify 413 early abort without 20MB alloc
        monkeypatch.setattr(assets_api, "MAX_FILE_SIZE", 32)
        oversized = client.post(
            "/api/assets/upload",
            files={"file": ("big.png", b"x" * 64, "image/png")},
        )
        assert oversized.status_code == 413
        save_mock.assert_not_awaited()

        # Restore limit and simulate DB failure after storage write
        monkeypatch.setattr(assets_api, "MAX_FILE_SIZE", 20 * 1024 * 1024)
        failing_db = SimpleNamespace(
            add=lambda _obj: None,
            commit=AsyncMock(side_effect=RuntimeError("commit failed")),
            refresh=AsyncMock(),
        )
        app.dependency_overrides[get_db_session] = lambda: failing_db
        with pytest.raises(RuntimeError, match="commit failed"):
            client.post(
                "/api/assets/upload",
                files={"file": ("ok.png", png_bytes, "image/png")},
            )
        save_mock.assert_awaited_once()
        delete_mock.assert_awaited_once()
    finally:
        app.dependency_overrides.clear()


def test_get_asset_cloud_redirect_local_accel_and_file_response(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """GET /api/assets/{id} handles ETag 304, cloud 302, accel, and FileResponse."""
    user = _make_user()
    asset_id = uuid.uuid4()
    storage_key = f"users/{user.id}/assets/{asset_id}.png"
    png_bytes = _make_png_bytes(6, 6)
    asset = Asset(
        id=asset_id,
        user_id=user.id,
        storage_key=storage_key,
        mime_type="image/png",
        width=6,
        height=6,
        file_size=len(png_bytes),
        has_alpha=False,
    )
    mock_db = SimpleNamespace(get=AsyncMock(return_value=asset))

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        client = TestClient(app)

        # 304 Not Modified on matching ETag
        not_mod = client.get(
            f"/api/assets/{asset_id}",
            headers={"If-None-Match": f'"{asset_id}"'},
        )
        assert not_mod.status_code == 304

        # Cloud 302 redirect
        monkeypatch.setattr(assets_api.storage_service, "provider", "s3")
        monkeypatch.setattr(
            assets_api.storage_service,
            "generate_presigned_download_url",
            AsyncMock(return_value="https://cdn.example.com/signed-get"),
        )
        redir = client.get(f"/api/assets/{asset_id}", follow_redirects=False)
        assert redir.status_code == 302
        assert redir.headers["location"] == "https://cdn.example.com/signed-get"

        # Local X-Accel-Redirect
        monkeypatch.setattr(assets_api.storage_service, "provider", "local")
        monkeypatch.setattr(
            assets_api.settings, "local_accel_redirect_prefix", "/internal-media"
        )
        accel = client.get(f"/api/assets/{asset_id}")
        assert accel.status_code == 200
        assert accel.headers["x-accel-redirect"] == f"/internal-media/{storage_key}"

        # Local FileResponse streaming
        monkeypatch.setattr(assets_api.settings, "local_accel_redirect_prefix", None)
        local_file = tmp_path / f"{asset_id}.png"
        local_file.write_bytes(png_bytes)
        monkeypatch.setattr(
            assets_api.storage_service,
            "_get_local_path",
            lambda _key: local_file,
        )
        streamed = client.get(f"/api/assets/{asset_id}")
        assert streamed.status_code == 200
        assert streamed.content == png_bytes
    finally:
        app.dependency_overrides.clear()
