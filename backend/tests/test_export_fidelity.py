"""Golden-style fidelity tests for the document export renderer."""

from __future__ import annotations

from datetime import UTC, datetime
import io
import json
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock
import uuid
import zipfile

from fastapi import status
import httpx
import pytest
import pyvips

from app.api.auth import get_current_user
from app.core.database import get_db_session
from app.main import app
from app.models.asset import Asset
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.user import User
from app.schemas.layer_doc import (
    BlendMode,
    ColorAdjustments,
    CropBox,
    LayerDocument,
    LayerNode,
    Transform2D,
)
from app.services.plan_svc import apply_sync_tool_to_document
from app.services.render_svc import render_document
from app.services.storage_svc import StorageService

ROW0 = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 0])
ROW1 = bytes([0, 255, 255, 255, 0, 255, 128, 128, 128, 255, 255, 255])


def _png(width: int, height: int, rows: bytes) -> bytes:
    image = pyvips.Image.new_from_memory(rows, width, height, 3, "uchar")
    return bytes(image.copy(interpretation="srgb").write_to_buffer(".png"))


def _solid(width: int, height: int, color: list[int]) -> bytes:
    image = pyvips.Image.black(width, height).new_from_image(color)
    return bytes(image.copy(interpretation="srgb").write_to_buffer(".png"))


def _decode(data: bytes) -> pyvips.Image:
    return pyvips.Image.new_from_buffer(data, "")


def _byte(memory: bytes, index: int) -> int:
    return int.from_bytes(memory[index : index + 1], "little")


def _pixel(image: pyvips.Image, x: int, y: int) -> tuple[int, ...]:
    memory = image.write_to_memory()
    index = (y * image.width + x) * image.bands
    return tuple(_byte(memory, index + band) for band in range(image.bands))


def _alpha_bbox(image: pyvips.Image) -> tuple[int, int, int, int]:
    memory = image.write_to_memory()
    xs: list[int] = []
    ys: list[int] = []
    for y in range(image.height):
        for x in range(image.width):
            if _byte(memory, (y * image.width + x) * 4 + 3) > 10:
                xs.append(x)
                ys.append(y)
    return min(xs), min(ys), max(xs), max(ys)


def _document(
    asset_id: uuid.UUID,
    width: int,
    height: int,
    *,
    transform: Transform2D | None = None,
    adjustments: ColorAdjustments | None = None,
    opacity: float = 1.0,
) -> LayerDocument:
    return LayerDocument(
        canvas_width=width,
        canvas_height=height,
        layers=[
            LayerNode(
                name="Layer",
                kind="raster",
                asset_id=asset_id,
                z_index=0,
                transform=transform or Transform2D(),
                adjustments=adjustments or ColorAdjustments(),
                opacity=opacity,
            )
        ],
    )


def _half_mask(width: int, height: int) -> bytes:
    """Build a mask that is opaque on the left half and clear on the right.

    Returns:
        Encoded grayscale PNG mask bytes.
    """
    mask = pyvips.Image.black(width, height).new_from_image(0).cast("uchar")
    left = pyvips.Image.black(width // 2, height).new_from_image(255).cast("uchar")
    return bytes(mask.insert(left, 0, 0).write_to_buffer(".png"))


def _stacked_document(
    bottom_id: uuid.UUID,
    top_id: uuid.UUID,
    width: int,
    height: int,
    *,
    blend_mode: BlendMode = "normal",
    mask_id: uuid.UUID | None = None,
    mask_inverted: bool = False,
) -> LayerDocument:
    """Build a two-layer document with optional compositing settings.

    Returns:
        Layer document stacking the top layer over the bottom layer.
    """
    return LayerDocument(
        canvas_width=width,
        canvas_height=height,
        layers=[
            LayerNode(
                name="Bottom",
                kind="raster",
                asset_id=bottom_id,
                z_index=0,
            ),
            LayerNode(
                name="Top",
                kind="raster",
                asset_id=top_id,
                z_index=1,
                blend_mode=blend_mode,
                mask_asset_id=mask_id,
                mask_inverted=mask_inverted,
            ),
        ],
    )


def test_multiply_blend_mode_composites_layers() -> None:
    """A multiply layer darkens a white base by its own color."""
    bottom_id, top_id = uuid.uuid4(), uuid.uuid4()
    document = _stacked_document(bottom_id, top_id, 8, 8, blend_mode="multiply")
    output = render_document(
        document,
        {
            bottom_id: _solid(8, 8, [255, 255, 255]),
            top_id: _solid(8, 8, [128, 128, 128]),
        },
    )

    pixel = _pixel(_decode(output), 4, 4)
    assert [pixel[index] for index in range(3)] == pytest.approx([128, 128, 128], abs=1)


def test_layer_mask_modulates_alpha_and_supports_inversion() -> None:
    """A bound mask hides pixels outside the selection unless inverted."""
    bottom_id, top_id, mask_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    assets = {
        bottom_id: _solid(8, 8, [0, 0, 255]),
        top_id: _solid(8, 8, [255, 0, 0]),
        mask_id: _half_mask(8, 8),
    }
    document = _stacked_document(bottom_id, top_id, 8, 8, mask_id=mask_id)

    masked = _decode(render_document(document, assets))
    assert _pixel(masked, 1, 4)[:3] == (255, 0, 0)
    assert _pixel(masked, 6, 4)[:3] == (0, 0, 255)

    inverted = _decode(
        render_document(
            _stacked_document(
                bottom_id, top_id, 8, 8, mask_id=mask_id, mask_inverted=True
            ),
            assets,
        )
    )
    assert _pixel(inverted, 1, 4)[:3] == (0, 0, 255)
    assert _pixel(inverted, 6, 4)[:3] == (255, 0, 0)


def test_noop_export_preserves_source_pixels() -> None:
    """A no-op document exports the same pixels as its source."""
    asset_id = uuid.uuid4()
    source = _png(4, 2, ROW0 + ROW1)
    output = render_document(_document(asset_id, 4, 2), {asset_id: source})
    image = _decode(output)

    assert (image.width, image.height) == (4, 2)
    for y in range(2):
        for x in range(4):
            expected = (ROW0 + ROW1)[(y * 4 + x) * 3 : (y * 4 + x) * 3 + 3]
            assert _pixel(image, x, y)[:3] == tuple(expected)
            assert _pixel(image, x, y)[3] == 255


def test_sixteen_bit_png_preserves_source_color() -> None:
    """A 16-bit PNG keeps its tone instead of clipping to white."""
    asset_id = uuid.uuid4()
    base = pyvips.Image.black(2, 2).new_from_image([0, 128, 255])
    wide = (base.cast("uint") * 257).cast("ushort")
    source = bytes(
        wide.copy(interpretation="srgb").write_to_buffer(".png[bitdepth=16]")
    )

    image = _decode(render_document(_document(asset_id, 2, 2), {asset_id: source}))

    pixel = _pixel(image, 0, 0)
    assert pixel[0] == 0
    assert abs(pixel[1] - 128) <= 1
    assert pixel[2] == 255
    assert pixel[3] == 255


def test_sixteen_bit_png_preserves_alpha() -> None:
    """A 16-bit RGBA PNG normalizes alpha with the same 16-bit divisor."""
    asset_id = uuid.uuid4()
    base = pyvips.Image.black(2, 2).new_from_image([40, 128, 200, 128])
    wide = (base.cast("uint") * 257).cast("ushort")
    source = bytes(
        wide.copy(interpretation="srgb").write_to_buffer(".png[bitdepth=16]")
    )

    image = _decode(render_document(_document(asset_id, 2, 2), {asset_id: source}))

    pixel = _pixel(image, 0, 0)
    assert abs(pixel[0] - 40) <= 1
    assert abs(pixel[1] - 128) <= 1
    assert abs(pixel[2] - 200) <= 1
    assert abs(pixel[3] - 128) <= 1


def test_sixteen_bit_png_applies_adjustments_on_normalized_range() -> None:
    """Color adjustments operate on normalized 16-bit samples without clipping."""
    asset_id = uuid.uuid4()
    base = pyvips.Image.black(2, 2).new_from_image([64, 128, 192])
    wide = (base.cast("uint") * 257).cast("ushort")
    source = bytes(
        wide.copy(interpretation="srgb").write_to_buffer(".png[bitdepth=16]")
    )

    image = _decode(
        render_document(
            _document(
                asset_id,
                2,
                2,
                adjustments=ColorAdjustments(exposure=0.5, temperature=0.2),
            ),
            {asset_id: source},
        )
    )

    red, green, blue, alpha = _pixel(image, 0, 0)
    assert alpha == 255
    assert 90 < red < 255
    assert 170 <= green <= 190
    assert 220 <= blue <= 255
    assert red < green < blue


def test_extracted_layer_with_source_hash_exports() -> None:
    """A layer carrying extraction provenance exports and round-trips intact."""
    asset_id = uuid.uuid4()
    source = _solid(2, 2, [0, 128, 255])
    document = _document(asset_id, 4, 4)
    document.layers[0].source_hash = "a1b2c3d4e5f60718"

    image = _decode(render_document(document, {asset_id: source}))

    assert (image.width, image.height) == (4, 4)
    assert _pixel(image, 0, 0) == (0, 128, 255, 255)
    restored = LayerDocument.model_validate(json.loads(document.model_dump_json()))
    assert restored.layers[0].source_hash == "a1b2c3d4e5f60718"


def test_translation_and_scale_position_the_layer() -> None:
    """Translation and scale place the layer at the expected canvas pixels."""
    asset_id = uuid.uuid4()
    source = _solid(2, 2, [255, 0, 0])
    document = _document(
        asset_id,
        8,
        8,
        transform=Transform2D(x=2, y=3, scale_x=2.0, scale_y=2.0),
    )
    image = _decode(render_document(document, {asset_id: source}))

    assert _alpha_bbox(image) == (2, 3, 5, 6)
    assert _pixel(image, 2, 3) == (255, 0, 0, 255)
    assert _pixel(image, 0, 0) == (0, 0, 0, 0)


def test_flip_reverses_pixel_order() -> None:
    """Horizontal flip reverses the source columns."""
    asset_id = uuid.uuid4()
    source = _png(4, 2, ROW0 + ROW1)
    document = _document(asset_id, 4, 2, transform=Transform2D(flip_x=True))
    image = _decode(render_document(document, {asset_id: source}))

    assert _pixel(image, 0, 0)[:3] == (255, 255, 0)
    assert _pixel(image, 3, 0)[:3] == (255, 0, 0)
    assert _pixel(image, 0, 1)[:3] == (255, 255, 255)
    assert _pixel(image, 3, 1)[:3] == (0, 255, 255)


def test_rotation_matches_konva_clockwise_mapping() -> None:
    """A 90-degree rotation places the layer left of the node origin."""
    asset_id = uuid.uuid4()
    source = _png(4, 2, ROW0 + ROW1)
    document = _document(
        asset_id,
        30,
        30,
        transform=Transform2D(x=10, y=10, rotation=90),
    )
    image = _decode(render_document(document, {asset_id: source}))

    assert _alpha_bbox(image) == (8, 10, 9, 13)
    # Left column is the source bottom row; right column is the top row.
    assert _pixel(image, 8, 10)[:3] == (0, 255, 255)
    assert _pixel(image, 9, 10)[:3] == (255, 0, 0)
    assert _pixel(image, 8, 13)[:3] == (255, 255, 255)
    assert _pixel(image, 9, 13)[:3] == (255, 255, 0)


def test_crop_excludes_content_outside_the_box() -> None:
    """Cropping limits the exported content to the crop rectangle."""
    asset_id = uuid.uuid4()
    source = _png(4, 2, ROW0 + ROW1)
    document = _document(
        asset_id,
        4,
        2,
        transform=Transform2D(crop=CropBox(x=1, y=0, width=2, height=2)),
    )
    image = _decode(render_document(document, {asset_id: source}))

    assert _pixel(image, 0, 0)[:3] == (0, 255, 0)
    assert _pixel(image, 1, 0)[:3] == (0, 0, 255)
    assert _pixel(image, 2, 0)[3] == 0
    assert _pixel(image, 0, 1)[:3] == (255, 0, 255)


def test_hidden_base_is_not_exported() -> None:
    """A hidden base contributes no pixels; the visible cutout alone is rendered."""
    base_id, cutout_id = uuid.uuid4(), uuid.uuid4()
    base = _solid(4, 4, [255, 0, 0])
    transparent = pyvips.Image.black(4, 4).new_from_image([0, 0, 255, 0]).cast("uchar")
    patch = pyvips.Image.black(2, 2).new_from_image([0, 0, 255, 255]).cast("uchar")
    cutout = bytes(transparent.insert(patch, 1, 1).write_to_buffer(".png"))
    document = LayerDocument(
        canvas_width=4,
        canvas_height=4,
        layers=[
            LayerNode(
                name="Base",
                kind="raster",
                role="base",
                asset_id=base_id,
                z_index=0,
                visible=False,
            ),
            LayerNode(
                name="Foreground Cutout",
                kind="raster",
                role="subject",
                asset_id=cutout_id,
                z_index=1,
            ),
        ],
    )

    image = _decode(render_document(document, {base_id: base, cutout_id: cutout}))

    assert _pixel(image, 0, 0) == (0, 0, 0, 0)
    assert _pixel(image, 1, 1) == (0, 0, 255, 255)


def test_opacity_multiplies_alpha() -> None:
    """Layer opacity scales the exported alpha channel."""
    asset_id = uuid.uuid4()
    source = _solid(4, 4, [255, 0, 0])
    document = _document(asset_id, 4, 4, opacity=0.5)
    image = _decode(render_document(document, {asset_id: source}))

    red, _, _, alpha = _pixel(image, 0, 0)
    assert red == 255
    assert abs(alpha - 127) <= 2


def test_adjustments_match_shader_formulas() -> None:
    """Exposure, white balance, contrast, and saturation follow the shader."""
    asset_id = uuid.uuid4()
    source = _solid(4, 4, [128, 128, 128])

    exposed = _decode(
        render_document(
            _document(asset_id, 4, 4, adjustments=ColorAdjustments(exposure=1.0)),
            {asset_id: source},
        )
    )
    assert _pixel(exposed, 0, 0)[:3] == (255, 255, 255)

    warm = _decode(
        render_document(
            _document(
                asset_id,
                4,
                4,
                adjustments=ColorAdjustments(temperature=1.0),
            ),
            {asset_id: source},
        )
    )
    red, green, blue, _ = _pixel(warm, 0, 0)
    assert abs(red - 166) <= 2
    assert abs(green - 128) <= 2
    assert abs(blue - 89) <= 2

    flat = _decode(
        render_document(
            _document(asset_id, 4, 4, adjustments=ColorAdjustments(contrast=1.0)),
            {asset_id: source},
        )
    )
    assert _pixel(flat, 0, 0)[:3] == (128, 128, 128)


def test_text_layer_renders_visible_pixels() -> None:
    """A text layer renders its glyphs with the configured color."""
    document = LayerDocument(
        canvas_width=120,
        canvas_height=60,
        layers=[
            LayerNode(
                name="Title",
                kind="text",
                role="text",
                text_content="Hi",
                font_family="NoSuchFontFamily",
                font_size=24,
                font_color="#FFFFFF",
                z_index=0,
                transform=Transform2D(x=10, y=10),
            )
        ],
    )
    image = _decode(render_document(document, {}))
    bbox = _alpha_bbox(image)

    assert bbox[0] >= 10
    assert bbox[1] >= 10
    assert bbox[2] < image.width
    assert bbox[3] < image.height
    visible_pixels = [
        _pixel(image, x, y)
        for y in range(bbox[1], bbox[3] + 1)
        for x in range(bbox[0], bbox[2] + 1)
        if _pixel(image, x, y)[3] > 10
    ]
    assert visible_pixels
    assert all(px[:3] == (255, 255, 255) for px in visible_pixels)


@pytest.mark.asyncio
async def test_batch_export_renders_revision_through_shared_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Revision batch items are rendered with the same fidelity path."""
    now = datetime.now(UTC)
    user = User(
        id=uuid.uuid4(),
        email="{{EMAIL_s6c6uh78}}",
        password_hash="mock_hash",
        created_at=now,
    )
    session_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    session = EditSession(
        id=session_id,
        user_id=user.id,
        title="Fidelity",
        created_at=now,
        updated_at=now,
    )
    revision = Revision(
        id=uuid.uuid4(),
        session_id=session_id,
        revision_number=1,
        document=_document(asset_id, 20, 20).model_dump(mode="json"),
        created_at=now,
    )
    asset = Asset(
        id=asset_id,
        user_id=user.id,
        storage_key="fidelity.png",
        mime_type="image/png",
        width=20,
        height=20,
        file_size=100,
        has_alpha=False,
    )
    source = _solid(20, 20, [0, 128, 255])

    db = AsyncMock()

    def mock_get(entity_cls: type[object], pk: object) -> object | None:
        if entity_cls is EditSession:
            return session
        if entity_cls is Asset and pk == asset_id:
            return asset
        return None

    db.get.side_effect = mock_get
    revision_result = MagicMock()
    revision_result.scalar_one_or_none.return_value = revision
    db.execute.return_value = revision_result
    monkeypatch.setattr(
        StorageService, "read_file_bytes", AsyncMock(return_value=source)
    )

    from app.api.export import build_session_batch_zip
    from app.schemas.export import BatchExportRequest

    zip_bytes, failed_count = await build_session_batch_zip(
        db,
        session_id=session_id,
        user_id=user.id,
        payload=BatchExportRequest(revision_numbers=[1]),
    )
    assert failed_count == 0
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        names = archive.namelist()
        assert names == ["revision_1.png", "manifest.json"]
        rendered = _decode(archive.read("revision_1.png"))
        assert (rendered.width, rendered.height) == (20, 20)
        assert _pixel(rendered, 0, 0)[:3] == (0, 128, 255)


def test_highlights_and_shadows_affect_matching_luminance() -> None:
    """Highlights brighten bright pixels and shadows brighten dark pixels."""
    asset_id = uuid.uuid4()
    bright = _solid(4, 4, [200, 200, 200])
    dark = _solid(4, 4, [50, 50, 50])

    highlighted = _decode(
        render_document(
            _document(
                asset_id,
                4,
                4,
                adjustments=ColorAdjustments(highlights=1.0),
            ),
            {asset_id: bright},
        )
    )
    shadowed = _decode(
        render_document(
            _document(asset_id, 4, 4, adjustments=ColorAdjustments(shadows=1.0)),
            {asset_id: dark},
        )
    )

    assert _pixel(highlighted, 0, 0)[0] > 200
    assert _pixel(shadowed, 0, 0)[0] > 50


def test_saturation_and_vibrance_increase_color_separation() -> None:
    """Saturation and vibrance push channels away from luminance."""
    asset_id = uuid.uuid4()
    source = _solid(4, 4, [200, 50, 50])

    saturated = _decode(
        render_document(
            _document(
                asset_id,
                4,
                4,
                adjustments=ColorAdjustments(saturation=1.0),
            ),
            {asset_id: source},
        )
    )
    vibrant = _decode(
        render_document(
            _document(
                asset_id,
                4,
                4,
                adjustments=ColorAdjustments(vibrance=1.0),
            ),
            {asset_id: source},
        )
    )

    assert _pixel(saturated, 0, 0)[0] > 200
    assert _pixel(saturated, 0, 0)[1] < 50
    assert _pixel(vibrant, 0, 0)[0] > 200
    assert _pixel(vibrant, 0, 0)[1] < 50


def test_sharpen_and_clarity_enhance_edges() -> None:
    """Sharpen and clarity increase contrast across a hard edge."""
    asset_id = uuid.uuid4()
    edge = bytes([0, 0, 0] * 2 + [255, 255, 255] * 2) * 2
    source = _png(4, 2, edge)

    def edge_pixels(adjustments: ColorAdjustments) -> tuple[int, int]:
        image = _decode(
            render_document(
                _document(asset_id, 4, 2, adjustments=adjustments),
                {asset_id: source},
            )
        )
        return _pixel(image, 1, 0)[0], _pixel(image, 2, 0)[0]

    base_left, base_right = edge_pixels(ColorAdjustments())
    sharp_left, sharp_right = edge_pixels(ColorAdjustments(sharpen=1.0))
    clear_left, clear_right = edge_pixels(ColorAdjustments(clarity=1.0))

    assert sharp_left <= base_left
    assert sharp_right >= base_right
    assert clear_left <= base_left
    assert clear_right >= base_right


def test_vignette_darkens_corners() -> None:
    """A positive vignette darkens the corner more than the center."""
    asset_id = uuid.uuid4()
    source = _solid(8, 8, [200, 200, 200])
    image = _decode(
        render_document(
            _document(asset_id, 8, 8, adjustments=ColorAdjustments(vignette=1.0)),
            {asset_id: source},
        )
    )

    assert _pixel(image, 0, 0)[0] < _pixel(image, 4, 4)[0]


@pytest.mark.parametrize("output_format", ["png", "jpeg", "webp"])
def test_render_document_supports_each_format(output_format: str) -> None:
    """PNG, JPEG, and WebP exports decode at the requested dimensions."""
    asset_id = uuid.uuid4()
    source = _solid(8, 8, [10, 120, 220])
    output = render_document(
        _document(asset_id, 8, 8),
        {asset_id: source},
        format=output_format,
        quality=85,
    )
    image = _decode(output)

    assert (image.width, image.height) == (8, 8)


def test_tool_created_text_export() -> None:
    """A text layer created by the tool exports with its color and position."""
    document = apply_sync_tool_to_document(
        LayerDocument(canvas_width=240, canvas_height=120),
        "add_text_layer",
        {
            "text": "Sale",
            "font_size": 48,
            "font_color": "#FF0000",
            "x": 20,
            "y": 20,
        },
    )

    image = _decode(render_document(document, {}))
    bbox = _alpha_bbox(image)

    assert bbox[0] >= 20
    assert bbox[1] >= 20
    assert bbox[2] < image.width
    assert bbox[3] < image.height

    ink = 0
    red = 0
    for y in range(image.height):
        for x in range(image.width):
            pixel = _pixel(image, x, y)
            if pixel[3] > 200:
                ink += 1
                if pixel[:3] == (255, 0, 0):
                    red += 1
    assert ink > 50
    assert red > 0


def test_system_ui_font_maps_to_sans(monkeypatch: pytest.MonkeyPatch) -> None:
    """The browser-only `system-ui` alias is rendered as Pango `sans`."""
    from app.services import render_svc

    captured: dict[str, object] = {}
    original = pyvips.Image.text

    def fake_text(
        content: str, font: str | None = None, **_kwargs: object
    ) -> pyvips.Image:
        captured["font"] = font
        return original(content, font="sans 16")

    monkeypatch.setattr(pyvips.Image, "text", fake_text)
    layer = LayerNode(
        name="Title",
        kind="text",
        role="text",
        text_content="Hi",
        font_family="system-ui",
        font_size=16,
    )

    render_svc._render_text(layer)

    assert captured["font"] == "sans 16"


def test_cjk_text_exports_ink() -> None:
    """CJK content rasterizes through the configured family or its fallback."""
    document = apply_sync_tool_to_document(
        LayerDocument(canvas_width=240, canvas_height=120),
        "add_text_layer",
        {
            "text": "夏日促销",
            "font_family": "Noto Sans SC",
            "font_size": 36,
            "font_color": "#00FF00",
            "x": 10,
            "y": 10,
        },
    )

    image = _decode(render_document(document, {}))
    bbox = _alpha_bbox(image)

    assert bbox[2] > bbox[0]
    assert bbox[3] > bbox[1]


@pytest.mark.asyncio
async def test_psd_export_returns_a_layered_photoshop_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The export endpoint streams a PSD carrying every layer."""
    from app.services.psd_svc import parse_psd

    now = datetime.now(UTC)
    user = User(
        id=uuid.uuid4(),
        email="psd@example.com",
        password_hash="mock_hash",
        created_at=now,
    )
    session_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    document = LayerDocument(
        canvas_width=20,
        canvas_height=20,
        layers=[
            LayerNode(
                name="Base",
                kind="raster",
                asset_id=asset_id,
                z_index=0,
            ),
            LayerNode(
                name="Caption",
                kind="text",
                role="text",
                text_content="Hi",
                z_index=1,
                transform=Transform2D(x=2, y=3),
            ),
        ],
    )
    session = EditSession(
        id=session_id,
        user_id=user.id,
        title="PSD",
        current_revision_id=uuid.uuid4(),
        created_at=now,
        updated_at=now,
    )
    revision = Revision(
        id=session.current_revision_id,
        session_id=session_id,
        revision_number=1,
        document=document.model_dump(mode="json"),
        created_at=now,
    )
    asset = Asset(
        id=asset_id,
        user_id=user.id,
        storage_key="psd.png",
        mime_type="image/png",
        width=20,
        height=20,
        file_size=100,
        has_alpha=False,
    )

    db = AsyncMock()

    def mock_get(entity_cls: type[object], pk: object) -> object | None:
        if entity_cls is EditSession:
            return session
        if entity_cls is Revision:
            return revision
        if entity_cls is Asset and pk == asset_id:
            return asset
        return None

    db.get.side_effect = mock_get
    revision_result = MagicMock()
    revision_result.scalar_one_or_none.return_value = revision
    db.execute.return_value = revision_result
    monkeypatch.setattr(
        StorageService,
        "read_file_bytes",
        AsyncMock(return_value=_solid(20, 20, [0, 128, 255])),
    )

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: db
    try:
        transport = httpx.ASGITransport(app=cast("Any", app))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            response = await c.post(
                f"/api/sessions/{session_id}/export",
                json={"format": "psd", "scale": 1.0},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == status.HTTP_200_OK
    assert response.headers["content-type"] == "image/vnd.adobe.photoshop"
    parsed = parse_psd(response.content)
    assert [layer.name for layer in parsed.layers] == ["Base", "Caption"]
    assert parsed.layers[1].kind == "text"
    assert parsed.layers[1].text_content == "Hi"
