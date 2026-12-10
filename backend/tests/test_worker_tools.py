"""Worker tests for loading and forwarding reference layer pixels."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock
import uuid

import pytest

from app.models.asset import Asset
from app.providers.base import TaskResult
from app.schemas.layer_doc import LayerDocument, LayerNode
from app.worker import worker


@pytest.mark.asyncio
async def test_hidden_reference_layers_are_loaded() -> None:
    """Hidden reference layers still supply their pixels."""
    asset_id = uuid.uuid4()
    user_id = uuid.uuid4()
    document = LayerDocument(
        layers=[
            LayerNode(
                id="layer_ref",
                name="Style",
                role="reference",
                visible=False,
                asset_id=asset_id,
            )
        ]
    )
    db = MagicMock()
    db.get = AsyncMock(
        return_value=Asset(
            id=asset_id,
            user_id=user_id,
            storage_key="ref.png",
            mime_type="image/png",
            width=8,
            height=8,
            file_size=4,
        )
    )
    storage = MagicMock()
    storage.read_file_bytes = AsyncMock(return_value=b"reference-bytes")
    ctx = SimpleNamespace(
        doc=document,
        db=db,
        storage=storage,
        session=SimpleNamespace(user_id=user_id),
    )

    images = await worker._load_reference_images(cast("Any", ctx), ["layer_ref"])

    assert images == [b"reference-bytes"]
    db.get.assert_awaited_once_with(Asset, asset_id)


@pytest.mark.asyncio
async def test_unknown_reference_layer_fails_instead_of_dropping() -> None:
    """A missing reference layer is an explicit failure."""
    ctx = SimpleNamespace(doc=LayerDocument(), db=AsyncMock(), storage=MagicMock())

    with pytest.raises(ValueError):
        await worker._load_reference_images(cast("Any", ctx), ["missing"])


@pytest.mark.asyncio
async def test_generate_image_forwards_reference_images(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The generation handler passes loaded references to the provider."""
    ctx = MagicMock()
    ctx.input_params = {
        "prompt": "scene",
        "count": 1,
        "width": 64,
        "height": 64,
        "reference_layer_ids": ["layer_ref"],
    }
    ctx.session.candidate_asset_ids = []
    ctx.run_provider = AsyncMock(
        return_value=TaskResult(output=[b"generated"], source="mock")
    )
    monkeypatch.setattr(worker, "_update_progress", AsyncMock())
    monkeypatch.setattr(worker, "_lock_running_run", AsyncMock())
    monkeypatch.setattr(
        worker,
        "_save_asset",
        AsyncMock(return_value=SimpleNamespace(id=uuid.uuid4())),
    )
    monkeypatch.setattr(
        worker, "_load_reference_images", AsyncMock(return_value=[b"reference"])
    )

    await worker._run_generate_image(ctx)

    assert ctx.run_provider.await_args.kwargs["reference_images"] == [b"reference"]
