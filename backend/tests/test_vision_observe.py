"""Unit tests for canvas thumbnail observation and pyvips image diagnostics."""

from __future__ import annotations

import asyncio
import base64
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock
import uuid

import pytest
import pyvips

from app.models.asset import Asset
from app.models.revision import Revision
from app.models.session import EditSession
from app.schemas.layer_doc import LayerDocument, LayerNode, Transform2D
from app.services.storage_svc import StorageService
from app.services.vision_observe_svc import (
    analyze_image_diagnostics,
    observe_canvas,
    render_observation_thumbnail,
)

if TYPE_CHECKING:
    from pathlib import Path


def _solid_png(width: int, height: int, rgb: list[int]) -> bytes:
    """Create an opaque solid-color PNG image buffer.

    Args:
        width: Image width in pixels.
        height: Image height in pixels.
        rgb: Three-element RGB color in 0..255.

    Returns:
        Encoded PNG bytes.
    """
    img = (
        pyvips.Image.black(width, height)
        .new_from_image(rgb)
        .copy(interpretation="srgb")
    )
    return bytes(img.write_to_buffer(".png"))


class _FakeRedis:
    """Minimal async Redis stub recording keys, values, and TTLs."""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int | None] = {}
        self.hashes: dict[str, dict[str, str]] = {}

    async def get(self, key: str) -> str | None:
        return self.store.get(key)

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self.store[key] = value
        self.ttls[key] = ex
        return True

    async def hgetall(self, key: str) -> dict[str, str]:
        return dict(self.hashes.get(key, {}))


@pytest.mark.asyncio
async def test_thumbnail_empty_document_skips_rendering() -> None:
    """Empty documents with zero layers skip thumbnail rendering."""
    doc = LayerDocument(canvas_width=1024, canvas_height=1024, layers=[])
    result = await render_observation_thumbnail(doc, {})
    assert result is None


@pytest.mark.asyncio
async def test_thumbnail_bounded_768_jpeg_and_redis_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """2048x1024 document renders <=768px JPEG and hits Redis cache on repeat."""
    asset_id = uuid.uuid4()
    rev_id = uuid.uuid4()
    png_bytes = _solid_png(2048, 1024, [60, 120, 180])
    doc = LayerDocument(
        canvas_width=2048,
        canvas_height=1024,
        layers=[
            LayerNode(
                id="layer_base",
                name="Base",
                kind="raster",
                role="base",
                asset_id=asset_id,
            )
        ],
    )
    redis = _FakeRedis()

    first = await render_observation_thumbnail(
        doc,
        {asset_id: png_bytes},
        revision_id=rev_id,
        redis_client=redis,  # type: ignore[arg-type]
    )
    assert first is not None
    assert first.cached is False
    assert first.mime_type == "image/jpeg"
    assert first.width == 768
    assert first.height == 384
    assert first.thumbnail_b64 is not None

    decoded = pyvips.Image.new_from_buffer(base64.b64decode(first.thumbnail_b64), "")
    assert max(decoded.width, decoded.height) == 768
    assert decoded.width == 768
    assert decoded.height == 384

    cache_key = f"vision_thumb:{rev_id}:none"
    assert cache_key in redis.store
    assert redis.ttls[cache_key] == 1800

    def _fail_render(*_args: object, **_kwargs: object) -> bytes:
        raise AssertionError("render_document should not run on cache hit")

    monkeypatch.setattr("app.services.vision_observe_svc.render_document", _fail_render)
    second = await render_observation_thumbnail(
        doc,
        {asset_id: png_bytes},
        revision_id=rev_id,
        redis_client=redis,  # type: ignore[arg-type]
    )
    assert second is not None
    assert second.cached is True
    assert second.thumbnail_b64 == first.thumbnail_b64
    assert second.width == 768
    assert second.height == 384


@pytest.mark.asyncio
async def test_thumbnail_selection_overlay_highlights_mask() -> None:
    """Active selection overlays magenta fill and white border when enabled."""
    asset_id = uuid.uuid4()
    mask_id = uuid.uuid4()
    rev_id = uuid.uuid4()
    base_png = _solid_png(400, 200, [100, 100, 100])

    mask_alpha = pyvips.Image.black(400, 200).draw_rect(
        [255.0], 100, 50, 200, 100, fill=True
    )
    mask_rgba = (
        pyvips.Image.black(400, 200)
        .new_from_image([255, 255, 255])
        .bandjoin(mask_alpha)
        .copy(interpretation="srgb")
    )
    mask_bytes = bytes(mask_rgba.write_to_buffer(".png"))

    doc = LayerDocument(
        canvas_width=400,
        canvas_height=200,
        layers=[
            LayerNode(
                id="layer_base",
                name="Base",
                kind="raster",
                role="base",
                asset_id=asset_id,
            )
        ],
    )
    redis = _FakeRedis()

    plain = await render_observation_thumbnail(
        doc,
        {asset_id: base_png},
        revision_id=rev_id,
        mask_asset_id=mask_id,
        mask_bytes=mask_bytes,
        include_selection=False,
        redis_client=redis,  # type: ignore[arg-type]
    )
    highlighted = await render_observation_thumbnail(
        doc,
        {asset_id: base_png},
        revision_id=rev_id,
        mask_asset_id=mask_id,
        mask_bytes=mask_bytes,
        include_selection=True,
        redis_client=redis,  # type: ignore[arg-type]
    )

    assert plain is not None
    assert highlighted is not None
    assert plain.mask_asset_id is None
    assert highlighted.mask_asset_id == mask_id
    assert plain.thumbnail_b64 != highlighted.thumbnail_b64
    assert f"vision_thumb:{rev_id}:{mask_id}" in redis.store

    assert highlighted.thumbnail_b64 is not None
    img = pyvips.Image.new_from_buffer(base64.b64decode(highlighted.thumbnail_b64), "")
    outside = img.getpoint(20, 20)
    inside = img.getpoint(200, 100)
    border = img.getpoint(99, 100)
    assert outside[0] == pytest.approx(100.0, abs=3.0)
    assert inside[0] > inside[1] + 50.0
    assert min(border[:3]) > 230.0


@pytest.mark.asyncio
async def test_thumbnail_observe_canvas_loads_assets_and_caches(
    tmp_path: Path,
) -> None:
    """observe_canvas loads assets, commits before render, and caches."""
    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    rev_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    mask_id = uuid.uuid4()

    storage = StorageService(local_root=tmp_path)
    asset_key = f"sessions/{session_id}/assets/{asset_id}.png"
    mask_key = f"sessions/{session_id}/masks/{mask_id}.png"
    base_png = _solid_png(1024, 512, [120, 120, 120])
    mask_alpha = pyvips.Image.black(1024, 512).draw_rect(
        [255.0], 200, 100, 300, 200, fill=True
    )
    mask_png = bytes(
        pyvips.Image.black(1024, 512)
        .new_from_image([255, 255, 255])
        .bandjoin(mask_alpha)
        .copy(interpretation="srgb")
        .write_to_buffer(".png")
    )
    await storage.save_file_bytes(asset_key, base_png, "image/png")
    await storage.save_file_bytes(mask_key, mask_png, "image/png")

    doc = LayerDocument(
        canvas_width=1024,
        canvas_height=512,
        layers=[
            LayerNode(
                id="layer_base",
                name="Base",
                kind="raster",
                role="base",
                asset_id=asset_id,
            )
        ],
    )
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Observe Test",
        current_revision_id=rev_id,
        created_at=now,
        updated_at=now,
    )
    revision = Revision(
        id=rev_id,
        session_id=session_id,
        revision_number=1,
        document=doc.model_dump(mode="json"),
        created_at=now,
    )
    asset = Asset(
        id=asset_id,
        user_id=user_id,
        storage_key=asset_key,
        mime_type="image/png",
        width=1024,
        height=512,
        file_size=len(base_png),
    )
    mask_asset = Asset(
        id=mask_id,
        user_id=user_id,
        storage_key=mask_key,
        mime_type="image/png",
        width=1024,
        height=512,
        file_size=len(mask_png),
        has_alpha=True,
    )

    mock_db = AsyncMock()

    def _mock_get(entity_cls: type[object], pk: object, **_kwargs: object) -> object:
        if entity_cls is Revision and pk == rev_id:
            return revision
        if entity_cls is Asset and pk == asset_id:
            return asset
        if entity_cls is Asset and pk == mask_id:
            return mask_asset
        return None

    mock_db.get.side_effect = _mock_get

    redis = _FakeRedis()
    redis.hashes[f"selection:{session_id}:{rev_id}"] = {
        "mask_asset_id": str(mask_id),
        "history": f'["{mask_id}"]',
        "simulated_history": "[false]",
        "index": "0",
    }

    obs1 = await observe_canvas(
        mock_db,
        session=session,
        include_selection=True,
        redis_client=redis,  # type: ignore[arg-type]
        storage=storage,
    )
    assert mock_db.commit.await_count == 1
    assert obs1.cached is False
    assert obs1.width == 768
    assert obs1.height == 384
    assert obs1.mask_asset_id == mask_id
    assert obs1.diagnostics is not None
    # Diagnostics must reflect the clean image, not the magenta selection overlay.
    r_mean, g_mean, b_mean = obs1.diagnostics.channel_means
    assert r_mean == pytest.approx(g_mean, abs=0.02)
    assert g_mean == pytest.approx(b_mean, abs=0.02)

    obs2 = await observe_canvas(
        mock_db,
        session=session,
        include_selection=True,
        redis_client=redis,  # type: ignore[arg-type]
        storage=storage,
    )
    assert obs2.cached is True
    assert obs2.thumbnail_b64 == obs1.thumbnail_b64
    assert obs2.diagnostics is not None


def test_diagnostics_empty_document() -> None:
    """Empty document returns zeroed diagnostics cleanly."""
    doc = LayerDocument(canvas_width=512, canvas_height=512, layers=[])
    diag = analyze_image_diagnostics(doc, {})
    assert diag.mean_luma == pytest.approx(0.0)
    assert diag.highlight_clip_pct == pytest.approx(0.0)
    assert diag.shadow_clip_pct == pytest.approx(0.0)
    assert diag.channel_means == (0.0, 0.0, 0.0)
    assert diag.text_layout_issues == []
    assert "Image diagnostics:" in diag.to_summary()


def test_diagnostics_overexposed_dark_and_color_cast() -> None:
    """Diagnostics detect highlight clipping, shadow clipping, and RGB cast."""
    asset_id = uuid.uuid4()
    doc = LayerDocument(
        canvas_width=200,
        canvas_height=200,
        layers=[
            LayerNode(
                id="layer_base",
                name="Base",
                kind="raster",
                role="base",
                asset_id=asset_id,
            )
        ],
    )

    # 25% pure white strip on mid-gray background -> 25% highlight clipping.
    mid = (
        pyvips.Image.black(200, 200)
        .new_from_image([128, 128, 128])
        .copy(interpretation="srgb")
    )
    white_strip = (
        pyvips.Image.black(50, 200)
        .new_from_image([255, 255, 255])
        .copy(interpretation="srgb")
    )
    overexposed_png = bytes(mid.insert(white_strip, 0, 0).write_to_buffer(".png"))
    over_diag = analyze_image_diagnostics(doc, {asset_id: overexposed_png})
    assert over_diag.highlight_clip_pct > 15.0
    assert over_diag.highlight_clip_pct == pytest.approx(25.0, abs=0.5)
    assert over_diag.shadow_clip_pct == pytest.approx(0.0)

    # 30% pure black strip on mid-gray background -> 30% shadow clipping.
    black_strip = (
        pyvips.Image.black(60, 200)
        .new_from_image([0, 0, 0])
        .copy(interpretation="srgb")
    )
    dark_png = bytes(mid.insert(black_strip, 0, 0).write_to_buffer(".png"))
    dark_diag = analyze_image_diagnostics(doc, {asset_id: dark_png})
    assert dark_diag.shadow_clip_pct > 20.0
    assert dark_diag.shadow_clip_pct == pytest.approx(30.0, abs=0.5)

    # Warm red color cast -> R channel mean significantly exceeds G and B.
    warm_png = _solid_png(200, 200, [220, 110, 60])
    warm_diag = analyze_image_diagnostics(doc, {asset_id: warm_png})
    r_mean, g_mean, b_mean = warm_diag.channel_means
    assert r_mean > g_mean + 0.3
    assert g_mean > b_mean + 0.1
    assert warm_diag.sharpness_score == pytest.approx(0.0, abs=1e-5)
    assert over_diag.sharpness_score > warm_diag.sharpness_score


def test_diagnostics_rotated_and_shifted_text_out_of_bounds() -> None:
    """Shifted or rotated text extending outside canvas is flagged out_of_bounds."""
    asset_id = uuid.uuid4()
    bg_png = _solid_png(400, 400, [20, 20, 20])
    doc = LayerDocument(
        canvas_width=400,
        canvas_height=400,
        layers=[
            LayerNode(
                id="layer_bg",
                name="Background",
                kind="raster",
                role="base",
                asset_id=asset_id,
            ),
            LayerNode(
                id="layer_shifted",
                name="Shifted Title",
                kind="text",
                role="text",
                text_content="Summer Sale Banner",
                font_size=36,
                font_color="#FFFFFF",
                transform=Transform2D(x=340.0, y=100.0),
            ),
            LayerNode(
                id="layer_rotated",
                name="Rotated Badge",
                kind="text",
                role="text",
                text_content="Limited Offer",
                font_size=32,
                font_color="#FFFFFF",
                transform=Transform2D(x=20.0, y=20.0, rotation=-45.0),
            ),
        ],
    )

    diag = analyze_image_diagnostics(doc, {asset_id: bg_png})
    oob_issues = [
        issue
        for issue in diag.text_layout_issues
        if issue.issue_type == "out_of_bounds"
    ]
    flagged_ids = {issue.layer_id for issue in oob_issues}
    assert "layer_shifted" in flagged_ids
    assert "layer_rotated" in flagged_ids
    assert "Text layout issues:" in diag.to_summary()


def test_diagnostics_low_contrast_text() -> None:
    """Light gray text on white background reports low_contrast < 2.5."""
    asset_id = uuid.uuid4()
    white_bg = _solid_png(400, 200, [255, 255, 255])
    doc = LayerDocument(
        canvas_width=400,
        canvas_height=200,
        layers=[
            LayerNode(
                id="layer_bg",
                name="White BG",
                kind="raster",
                role="base",
                asset_id=asset_id,
            ),
            LayerNode(
                id="layer_low",
                name="Faint Caption",
                kind="text",
                role="text",
                text_content="Hard to read",
                font_size=28,
                font_color="#E0E0E0",
                transform=Transform2D(x=20.0, y=20.0),
            ),
            LayerNode(
                id="layer_high",
                name="Crisp Title",
                kind="text",
                role="text",
                text_content="Easy to read",
                font_size=28,
                font_color="#111111",
                transform=Transform2D(x=20.0, y=100.0),
            ),
        ],
    )

    diag = analyze_image_diagnostics(doc, {asset_id: white_bg})
    low_issues = [
        issue for issue in diag.text_layout_issues if issue.issue_type == "low_contrast"
    ]
    assert len(low_issues) == 1
    assert low_issues[0].layer_id == "layer_low"
    assert low_issues[0].layer_name == "Faint Caption"
    assert low_issues[0].contrast_ratio is not None
    assert low_issues[0].contrast_ratio < 2.5


def test_diagnostics_1x1_canvas_and_transparent_or_short_hex_text() -> None:
    """1x1 canvas avoids deviate error; opacity=0 skips issues; #RGB/rgba work."""
    tiny_asset = uuid.uuid4()
    tiny_png = _solid_png(1, 1, [128, 128, 128])
    tiny_doc = LayerDocument(
        canvas_width=1,
        canvas_height=1,
        layers=[
            LayerNode(
                id="layer_tiny",
                name="Tiny",
                kind="raster",
                role="base",
                asset_id=tiny_asset,
            )
        ],
    )
    tiny_diag = analyze_image_diagnostics(tiny_doc, {tiny_asset: tiny_png})
    assert tiny_diag.luma_std == pytest.approx(0.0)
    assert tiny_diag.sharpness_score == pytest.approx(0.0)

    bg_asset = uuid.uuid4()
    white_bg = _solid_png(400, 200, [255, 255, 255])
    text_doc = LayerDocument(
        canvas_width=400,
        canvas_height=200,
        layers=[
            LayerNode(
                id="layer_bg",
                name="White BG",
                kind="raster",
                role="base",
                asset_id=bg_asset,
            ),
            LayerNode(
                id="layer_hidden_oob",
                name="Invisible OOB",
                kind="text",
                role="text",
                text_content="Hidden outside",
                font_size=28,
                font_color="#000000",
                opacity=0.0,
                transform=Transform2D(x=380.0, y=20.0),
            ),
            LayerNode(
                id="layer_short_hex",
                name="Short Hex White",
                kind="text",
                role="text",
                text_content="White short hex",
                font_size=28,
                font_color="#FFF",
                transform=Transform2D(x=20.0, y=20.0),
            ),
            LayerNode(
                id="layer_rgba_faint",
                name="Faint RGBA",
                kind="text",
                role="text",
                text_content="Faint alpha",
                font_size=28,
                font_color="rgba(0, 0, 0, 0.1)",
                transform=Transform2D(x=20.0, y=100.0),
            ),
        ],
    )
    diag = analyze_image_diagnostics(text_doc, {bg_asset: white_bg})
    assert not any(
        issue.layer_id == "layer_hidden_oob" for issue in diag.text_layout_issues
    )
    low_ids = {
        issue.layer_id
        for issue in diag.text_layout_issues
        if issue.issue_type == "low_contrast"
    }
    assert low_ids == {"layer_short_hex", "layer_rgba_faint"}


@pytest.mark.asyncio
async def test_load_planner_canvas_context_commits_before_storage_io(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """load_planner_canvas_context commits DB transaction before storage reads."""
    from app.services.plan_svc import load_planner_canvas_context

    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    rev_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    storage = StorageService(local_root=tmp_path)
    asset_key = f"sessions/{session_id}/assets/{asset_id}.png"
    png_bytes = _solid_png(128, 128, [90, 140, 190])
    await storage.save_file_bytes(asset_key, png_bytes, "image/png")

    doc = LayerDocument(
        canvas_width=128,
        canvas_height=128,
        layers=[
            LayerNode(
                id="l1",
                name="Base",
                kind="raster",
                role="base",
                asset_id=asset_id,
            )
        ],
    )
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Commit Order",
        current_revision_id=rev_id,
        created_at=now,
        updated_at=now,
    )
    revision = Revision(
        id=rev_id,
        session_id=session_id,
        revision_number=0,
        document=doc.model_dump(mode="json"),
        created_at=now,
    )
    asset = Asset(
        id=asset_id,
        user_id=user_id,
        storage_key=asset_key,
        mime_type="image/png",
        width=128,
        height=128,
        file_size=len(png_bytes),
    )

    events: list[str] = []
    mock_db = AsyncMock()

    def _mock_get(entity_cls: type[object], pk: object, **_kwargs: object) -> object:
        if entity_cls is Revision and pk == rev_id:
            return revision
        if entity_cls is Asset and pk == asset_id:
            return asset
        return None

    async def _mock_commit() -> None:
        await asyncio.sleep(0)
        events.append("commit")

    async def _spy_read(self: StorageService, key: str) -> bytes:
        events.append("storage_read")
        return await StorageService.read_file_bytes(self, key)

    mock_db.get.side_effect = _mock_get
    mock_db.commit.side_effect = _mock_commit
    redis = _FakeRedis()
    monkeypatch.setattr("app.services.plan_svc.get_redis_client", lambda: redis)
    monkeypatch.setattr(
        "app.services.vision_observe_svc.StorageService",
        lambda: storage,
    )
    monkeypatch.setattr(storage, "read_file_bytes", _spy_read.__get__(storage))

    _, _, obs = await load_planner_canvas_context(
        mock_db, session, rev_id, include_selection=False
    )
    assert obs is not None
    assert "commit" in events
    assert "storage_read" in events
    assert events.index("commit") < events.index("storage_read")


@pytest.mark.asyncio
async def test_observe_canvas_cocaches_diagnostics_and_short_circuits_on_hit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Co-cached diagnostics short-circuit DB, storage, and pyvips on cache hit."""
    import json

    now = datetime.now(UTC)
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    rev_id = uuid.uuid4()
    asset_id = uuid.uuid4()

    storage = StorageService(local_root=tmp_path)
    asset_key = f"sessions/{session_id}/assets/{asset_id}.png"
    png_bytes = _solid_png(256, 256, [140, 140, 140])
    await storage.save_file_bytes(asset_key, png_bytes, "image/png")

    doc = LayerDocument(
        canvas_width=256,
        canvas_height=256,
        layers=[
            LayerNode(
                id="base",
                name="Base",
                kind="raster",
                role="base",
                asset_id=asset_id,
            )
        ],
    )
    session = EditSession(
        id=session_id,
        user_id=user_id,
        title="Co-Cache Test",
        current_revision_id=rev_id,
        created_at=now,
        updated_at=now,
    )
    revision = Revision(
        id=rev_id,
        session_id=session_id,
        revision_number=1,
        document=doc.model_dump(mode="json"),
        created_at=now,
    )
    asset = Asset(
        id=asset_id,
        user_id=user_id,
        storage_key=asset_key,
        mime_type="image/png",
        width=256,
        height=256,
        file_size=len(png_bytes),
    )

    mock_db = AsyncMock()
    mock_db.get.side_effect = lambda cls, pk, **_kw: (
        revision
        if cls is Revision and pk == rev_id
        else (asset if cls is Asset and pk == asset_id else None)
    )
    redis = _FakeRedis()

    obs1 = await observe_canvas(
        mock_db,
        session=session,
        include_selection=False,
        redis_client=redis,  # type: ignore[arg-type]
        storage=storage,
    )
    assert obs1.cached is False
    assert obs1.diagnostics is not None
    cache_key = f"vision_thumb:{rev_id}:none"
    cached_raw = redis.store[cache_key]
    cached_json = json.loads(
        cached_raw.decode("utf-8") if isinstance(cached_raw, bytes) else str(cached_raw)
    )
    assert "diagnostics" in cached_json

    async def _forbid_storage(_key: str) -> bytes:
        await asyncio.sleep(0)
        raise AssertionError("Cache hit must not read storage")

    def _forbid_diag(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("Cache hit must not re-run analyze_image_diagnostics")

    monkeypatch.setattr(storage, "read_file_bytes", _forbid_storage)
    monkeypatch.setattr(
        "app.services.vision_observe_svc.analyze_image_diagnostics", _forbid_diag
    )

    obs2 = await observe_canvas(
        mock_db,
        session=session,
        include_selection=False,
        redis_client=redis,  # type: ignore[arg-type]
        storage=storage,
    )
    assert obs2.cached is True
    assert obs2.diagnostics is not None
    assert obs2.diagnostics.mean_luma == pytest.approx(
        obs1.diagnostics.mean_luma, abs=1e-4
    )
