"""Unit tests for storage service abstraction and pyvips BlurHash extraction."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock

from botocore.exceptions import ClientError
import pytest
import pyvips

from app.core.config import settings
from app.services.image_svc import compute_blurhash, inspect_image_bytes
from app.services.storage_svc import (
    _S3_BOTOCORE_CONFIG,
    StorageService,
    ensure_production_storage_configured,
)

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from pathlib import Path


@pytest.mark.asyncio
async def test_local_storage_crud(tmp_path: Path) -> None:
    """Test saving, reading, and deleting files on local storage."""
    svc = StorageService(local_root=tmp_path)
    key = "uploads/test_asset.txt"
    payload = b"Hello AI Photo Studio!"

    # Save
    await svc.save_file_bytes(key, payload, "text/plain")
    assert (tmp_path / key).is_file()

    # Read
    read_back = await svc.read_file_bytes(key)
    assert read_back == payload

    # Presigned URLs for local
    put_url = await svc.generate_presigned_upload_url(key, "text/plain")
    get_url = await svc.generate_presigned_download_url(key)
    assert key in put_url
    assert key in get_url

    # Delete
    await svc.delete_file(key)
    assert not (tmp_path / key).exists()

    with pytest.raises(FileNotFoundError):
        await svc.read_file_bytes(key)


def test_image_metadata_and_blurhash_computation() -> None:
    """Test image dimension extraction and BlurHash generation via pyvips."""
    # Create a 120x80 test image with 3 bands (RGB)
    img = pyvips.Image.black(120, 80, bands=3)
    # Add colored rectangle
    img = img.draw_rect([200, 100, 50], 10, 10, 50, 40, fill=True)
    png_bytes: bytes = img.write_to_buffer(".png")

    meta, b_hash = inspect_image_bytes(png_bytes)
    assert meta.width == 120
    assert meta.height == 80
    assert isinstance(b_hash, str)
    assert len(b_hash) >= 6

    # Test direct compute_blurhash
    direct_hash = compute_blurhash(img, x_comp=3, y_comp=3)
    assert isinstance(direct_hash, str)
    assert len(direct_hash) >= 6


@pytest.mark.asyncio
async def test_local_head_object_and_async_fs_calls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Local head_object returns metadata/None and avoids blocking pathlib checks."""
    svc = StorageService(local_root=tmp_path)
    svc.provider = "local"

    makedirs_calls: list[Path] = []
    isfile_calls: list[Path] = []

    orig_makedirs = __import__("aiofiles.os", fromlist=["makedirs"]).makedirs
    orig_isfile = __import__("aiofiles.os", fromlist=["path"]).path.isfile

    async def _spy_makedirs(path: Path, *, exist_ok: bool = False) -> None:
        makedirs_calls.append(path)
        await orig_makedirs(path, exist_ok=exist_ok)

    async def _spy_isfile(path: Path) -> bool:
        isfile_calls.append(path)
        return bool(await orig_isfile(path))

    monkeypatch.setattr("app.services.storage_svc.aiofiles.os.makedirs", _spy_makedirs)
    monkeypatch.setattr("app.services.storage_svc.aiofiles.os.path.isfile", _spy_isfile)

    key = "nested/dir/photo.png"
    assert await svc.head_object(key) is None

    payload = b"\x89PNG\r\n\x1a\n1234"
    await svc.save_file_bytes(key, payload, "image/png")
    assert len(makedirs_calls) == 1

    meta = await svc.head_object(key)
    assert meta == {"content_length": len(payload), "content_type": "image/png"}

    assert await svc.read_file_bytes(key) == payload
    await svc.delete_file(key)
    assert len(isfile_calls) == 2
    assert await svc.head_object(key) is None


@pytest.mark.asyncio
async def test_s3_singleton_lifecycle_config_and_head_object(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S3 mode reuses one process-level client with adaptive botocore pooling."""
    svc = StorageService(local_root=tmp_path)
    svc.provider = "s3"
    svc.bucket = "test-bucket"

    enter_count = 0
    exit_count = 0
    captured_configs: list[Any] = []

    fake_body = AsyncMock()
    fake_body.__aenter__.return_value = fake_body
    fake_body.__aexit__.return_value = None
    fake_body.read = AsyncMock(return_value=b"s3-bytes")

    fake_s3 = AsyncMock()
    fake_s3.generate_presigned_url = AsyncMock(return_value="https://s3.example/signed")
    fake_s3.put_object = AsyncMock(return_value={})
    fake_s3.get_object = AsyncMock(return_value={"Body": fake_body})
    fake_s3.delete_object = AsyncMock(return_value={})
    fake_s3.head_object = AsyncMock(
        side_effect=[
            {"ContentLength": 42, "ContentType": "image/webp"},
            ClientError(
                {
                    "Error": {"Code": "404", "Message": "Not Found"},
                    "ResponseMetadata": {"HTTPStatusCode": 404},
                },
                "HeadObject",
            ),
        ]
    )

    @asynccontextmanager
    async def _fake_client_cm(*_args: object, **kwargs: object) -> AsyncGenerator[Any]:
        nonlocal enter_count, exit_count
        enter_count += 1
        captured_configs.append(kwargs.get("config"))
        try:
            yield fake_s3
        finally:
            exit_count += 1

    monkeypatch.setattr(svc._session, "client", _fake_client_cm)

    # Idempotent startup
    await svc.startup()
    await svc.startup()
    assert enter_count == 1
    assert captured_configs[0] is _S3_BOTOCORE_CONFIG
    cfg = cast("Any", _S3_BOTOCORE_CONFIG)
    assert cfg.max_pool_connections == 100
    assert cfg.retries == {
        "max_attempts": 3,
        "mode": "adaptive",
    }
    assert cfg.connect_timeout == 5
    assert cfg.read_timeout == 30

    # Concurrent calls reuse the exact same singleton client
    results = await asyncio.gather(
        svc.generate_presigned_upload_url("k1", "image/png"),
        svc.generate_presigned_download_url("k1"),
        svc.save_file_bytes("k1", b"abc", "image/png"),
        svc.read_file_bytes("k1"),
        svc.delete_file("k1"),
    )
    assert results[0] == "https://s3.example/signed"
    assert results[3] == b"s3-bytes"
    assert enter_count == 1

    # head_object returns metadata when present and None on 404
    assert await svc.head_object("k1") == {
        "content_length": 42,
        "content_type": "image/webp",
    }
    assert await svc.head_object("missing") is None
    assert enter_count == 1

    # Shutdown closes the AsyncExitStack cleanly; next call lazily re-initializes
    await svc.shutdown()
    assert exit_count == 1
    assert (
        await svc.generate_presigned_download_url("k2") == "https://s3.example/signed"
    )
    assert enter_count == 2
    await svc.shutdown()
    assert exit_count == 2


def test_ensure_production_storage_configured_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Production mode refuses local storage and permits S3-compatible providers."""
    svc = StorageService(local_root=tmp_path)
    svc.provider = "local"

    monkeypatch.setattr(settings, "env", "development")
    svc.ensure_production_storage_configured()
    ensure_production_storage_configured(svc)

    monkeypatch.setattr(settings, "env", "production")
    with pytest.raises(RuntimeError, match="Local filesystem storage"):
        ensure_production_storage_configured(svc)

    svc.provider = "s3"
    ensure_production_storage_configured(svc)


def test_collect_document_asset_ids_fast_dict_and_model_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Extract asset UUIDs directly without calling LayerDocument.model_validate."""
    import uuid

    from app.schemas.layer_doc import LayerDocument, LayerNode
    from app.services.asset_access_svc import collect_document_asset_ids

    a1 = uuid.uuid4()
    a2 = uuid.uuid4()
    a3 = uuid.uuid4()

    def _forbid_validate(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("LayerDocument.model_validate must not be called")

    monkeypatch.setattr(LayerDocument, "model_validate", classmethod(_forbid_validate))

    raw_doc: dict[str, Any] = {
        "canvas_width": 512,
        "canvas_height": 512,
        "layers": [
            {"asset_id": str(a1), "mask_asset_id": str(a2)},
            {"asset_id": a3, "mask_asset_id": "not-a-uuid"},
            {"asset_id": 12345, "mask_asset_id": None},
            "malformed-layer-entry",
        ],
    }
    assert collect_document_asset_ids(raw_doc) == {a1, a2, a3}
    assert collect_document_asset_ids(None) == set()
    assert collect_document_asset_ids({"layers": "invalid"}) == set()
    assert collect_document_asset_ids({}) == set()

    doc_model = LayerDocument(
        canvas_width=64,
        canvas_height=64,
        layers=[
            LayerNode(name="Base", asset_id=a1, mask_asset_id=a2, z_index=0),
        ],
    )
    assert collect_document_asset_ids(doc_model) == {a1, a2}


@pytest.mark.asyncio
async def test_local_path_traversal_rejected_and_head_object_dir_returns_none(
    tmp_path: Path,
) -> None:
    """Path traversal keys raise ValueError and head_object returns None on dirs."""
    svc = StorageService(local_root=tmp_path)
    svc.provider = "local"

    for bad_key in ("../outside.txt", "nested/../../outside.txt", "/../../etc/passwd"):
        with pytest.raises(ValueError, match="outside local root"):
            svc._get_local_path(bad_key)
        with pytest.raises(ValueError, match="outside local root"):
            await svc.head_object(bad_key)
        with pytest.raises(ValueError, match="outside local root"):
            await svc.read_file_bytes(bad_key)
        with pytest.raises(ValueError, match="outside local root"):
            await svc.save_file_bytes(bad_key, b"x", "text/plain")
        with pytest.raises(ValueError, match="outside local root"):
            await svc.delete_file(bad_key)

    (tmp_path / "nested_dir").mkdir()
    assert await svc.head_object("nested_dir") is None
    assert await svc.head_object("") is None
