"""Unit tests for SAM image embedding extraction, Redis caching, and API endpoints."""

from __future__ import annotations

import base64
from datetime import UTC, datetime
import gzip
import struct
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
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
from app.models.user import User
from app.schemas.layer_doc import LayerDocument, LayerNode
from app.services.sam_embedding_svc import (
    SamEmbeddingUnavailableError,
    get_or_compute_sam_embedding,
)
from app.services.storage_svc import StorageService


class _FakeRedis:
    """In-memory async Redis stub for embedding cache tests."""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    async def get(self, key: str) -> str | None:
        return self.store.get(key)

    async def setex(self, key: str, _ttl: int, value: str) -> bool:
        self.store[key] = value
        return True


def _sample_embedding_payload() -> dict[str, Any]:
    raw_f16 = struct.pack("<4e", 0.5, -1.25, 2.0, 0.0)
    compressed = gzip.compress(raw_f16)
    return {
        "embedding_b64": base64.b64encode(compressed).decode("ascii"),
        "embedding_shape": [1, 1, 2, 2],
        "dtype": "float16",
        "compression": "gzip",
        "original_width": 640,
        "original_height": 480,
        "input_width": 1024,
        "input_height": 684,
        "transform_matrix": [[1.425, 0.0, 0.0], [0.0, 1.425, 0.0], [0.0, 0.0, 1.0]],
        "decoder_model_url": "/api/sessions/segmentation/decoder-model",
    }


@pytest.mark.asyncio
async def test_embedding_service_caches_in_redis_after_first_compute() -> None:
    """Second request for identical image bytes hits Redis without recomputing."""
    fake_redis = _FakeRedis()
    sample = _sample_embedding_payload()

    with patch(
        "app.services.sam_embedding_svc._compute_embedding_payload_sync",
        return_value=sample,
    ) as mock_compute:
        first, hit1 = await get_or_compute_sam_embedding(
            b"fake-image-bytes",
            fake_redis,  # type: ignore[arg-type]
        )
        second, hit2 = await get_or_compute_sam_embedding(
            b"fake-image-bytes",
            fake_redis,  # type: ignore[arg-type]
        )

    assert hit1 is False
    assert hit2 is True
    assert first == second == sample
    assert mock_compute.call_count == 1


@pytest.mark.asyncio
async def test_segment_embedding_endpoint_cache_and_503_fallback() -> None:
    """Endpoint returns cached=false/true on repeat calls and 503 when CV is absent."""
    now = datetime.now(UTC)
    user = User(
        id=uuid.uuid4(),
        email="sam-embed@example.test",
        password_hash="hash",
        created_at=now,
    )
    sess_id = uuid.uuid4()
    rev_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    storage = StorageService()
    key = f"sessions/{sess_id}/assets/{asset_id}.png"
    await storage.save_file_bytes(key, b"png-bytes-for-sam", "image/png")

    doc = LayerDocument(
        canvas_width=640,
        canvas_height=480,
        active_layer_id="layer_1",
        layers=[
            LayerNode(
                id="layer_1",
                name="Base",
                kind="raster",
                role="base",
                asset_id=asset_id,
                z_index=0,
            )
        ],
    )
    session_obj = EditSession(
        id=sess_id,
        user_id=user.id,
        title="SAM Session",
        current_revision_id=rev_id,
        created_at=now,
        updated_at=now,
    )
    rev_obj = Revision(
        id=rev_id,
        session_id=sess_id,
        revision_number=0,
        document=doc.model_dump(mode="json"),
        action_summary="Init",
    )
    asset_obj = Asset(
        id=asset_id,
        user_id=user.id,
        storage_key=key,
        mime_type="image/png",
        width=640,
        height=480,
        file_size=17,
        has_alpha=False,
    )

    mock_db = MagicMock()
    mock_db.commit = AsyncMock()

    def _get(model: object, pk: uuid.UUID) -> object | None:
        if model is EditSession and pk == sess_id:
            return session_obj
        if model is Revision and pk == rev_id:
            return rev_obj
        if model is Asset and pk == asset_id:
            return asset_obj
        return None

    mock_db.get = AsyncMock(side_effect=_get)
    fake_redis = _FakeRedis()
    sample = _sample_embedding_payload()

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        with (
            patch(
                "app.api.segmentation.get_cache_redis_client",
                return_value=fake_redis,
            ),
            patch(
                "app.services.sam_embedding_svc._compute_embedding_payload_sync",
                return_value=sample,
            ),
        ):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                r1 = await client.post(
                    f"/api/sessions/{sess_id}/segment-embedding",
                    json={"layer_id": "layer_1"},
                )
                assert r1.status_code == status.HTTP_200_OK
                assert r1.json()["cached"] is False
                assert r1.json()["embedding_shape"] == [1, 1, 2, 2]

                r2 = await client.post(
                    f"/api/sessions/{sess_id}/segment-embedding",
                    json={"layer_id": "layer_1"},
                )
                assert r2.status_code == status.HTTP_200_OK
                assert r2.json()["cached"] is True

        # Unavailable local CV returns 503 segment.provider_unavailable
        with patch(
            "app.api.segmentation.get_or_compute_sam_embedding",
            side_effect=SamEmbeddingUnavailableError("missing cv"),
        ):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                r3 = await client.post(
                    f"/api/sessions/{sess_id}/segment-embedding",
                    json={"layer_id": "layer_1"},
                )
                assert r3.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
                assert r3.json()["error_code"] == "segment.provider_unavailable"
    finally:
        app.dependency_overrides.clear()
        await storage.delete_file(key)
