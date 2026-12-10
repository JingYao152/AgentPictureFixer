"""Round-trip tests for layered PSD import and export."""

from __future__ import annotations

import uuid

import pytest
import pyvips

from app.schemas.layer_doc import LayerDocument, LayerNode, Transform2D
from app.services.psd_svc import (
    PsdLayerLimitError,
    PsdParseError,
    export_psd,
    parse_psd,
)


def _solid(width: int, height: int, color: list[int]) -> bytes:
    """Build a solid-color PNG.

    Args:
        width: Image width.
        height: Image height.
        color: RGB color.

    Returns:
        PNG bytes.
    """
    image = pyvips.Image.black(width, height).new_from_image(color)
    return bytes(image.write_to_buffer(".png"))


def _document(asset_id: uuid.UUID) -> LayerDocument:
    """Build a document with raster, text, and hidden reference layers.

    Args:
        asset_id: Pixel asset mounted by raster layers.

    Returns:
        Layered document.
    """
    return LayerDocument(
        canvas_width=64,
        canvas_height=64,
        layers=[
            LayerNode(
                name="Base",
                asset_id=asset_id,
                role="base",
                z_index=0,
            ),
            LayerNode(
                name="Text One",
                kind="text",
                role="text",
                text_content="Hello",
                font_size=18,
                font_color="#00FF00",
                opacity=0.8,
                z_index=1,
                transform=Transform2D(x=5, y=7),
            ),
            LayerNode(
                name="HiddenRef",
                asset_id=asset_id,
                role="reference",
                visible=False,
                z_index=2,
                transform=Transform2D(x=10, y=12),
                blend_mode="multiply",
            ),
        ],
    )


def test_psd_round_trip_preserves_layers_text_and_visibility() -> None:
    """Exported PSDs parse back into the same bottom-to-top layer tree."""
    asset_id = uuid.uuid4()
    document = _document(asset_id)
    data = export_psd(document, {asset_id: _solid(40, 40, [255, 0, 0])})

    assert data.startswith(b"8BPS")
    parsed = parse_psd(data)

    assert (parsed.width, parsed.height) == (64, 64)
    assert [layer.name for layer in parsed.layers] == ["Base", "Text One", "HiddenRef"]

    text = parsed.layers[1]
    assert text.kind == "text"
    assert text.text_content == "Hello"
    assert text.font_size == 18
    assert text.font_color == "#00FF00"
    assert (text.x, text.y) == (5.0, 7.0)
    assert text.opacity == pytest.approx(0.8, abs=0.01)

    hidden = parsed.layers[2]
    assert hidden.kind == "raster"
    assert hidden.visible is False
    assert hidden.blend_mode == "multiply"
    assert (hidden.x, hidden.y) == (10.0, 12.0)
    assert hidden.image_png is not None


def test_psd_rejects_non_psd_and_oversized_payloads() -> None:
    """Invalid uploads fail with typed parse errors, not partial documents."""
    with pytest.raises(PsdParseError):
        parse_psd(b"not a photoshop file")

    with pytest.raises(PsdParseError):
        parse_psd(b"8BPS" + b"\x00" * (50 * 1024 * 1024))


def test_psd_rejects_documents_above_the_layer_limit() -> None:
    """Flat layer counts above 50 are rejected before persistence."""
    asset_id = uuid.uuid4()
    document = LayerDocument(
        canvas_width=8,
        canvas_height=8,
        layers=[
            LayerNode(name=f"Layer {index}", asset_id=asset_id, z_index=index)
            for index in range(51)
        ],
    )
    data = export_psd(document, {asset_id: _solid(4, 4, [0, 0, 255])})

    with pytest.raises(PsdLayerLimitError):
        parse_psd(data)


def test_export_psd_uses_rle_compression_and_zero_png_roundtrips(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Skip PNG round-trips and shrink transparent-margin PSDs by >= 50% via RLE."""
    from app.services import render_svc

    def _forbid_png_render(*_args: object, **_kwargs: object) -> bytes:
        raise AssertionError("export_psd must not call PNG-encoding render_layer_rgba")

    monkeypatch.setattr(render_svc, "render_layer_rgba", _forbid_png_render)

    asset_id = uuid.uuid4()
    # 512x512 canvas with a solid 128x128 badge -> large uniform & transparent runs
    badge = _solid(128, 128, [20, 140, 220])
    document = LayerDocument(
        canvas_width=512,
        canvas_height=512,
        layers=[
            LayerNode(
                name="Background",
                asset_id=asset_id,
                z_index=0,
                transform=Transform2D(x=0, y=0, scale_x=4.0, scale_y=4.0),
            ),
            LayerNode(
                name="Badge",
                asset_id=asset_id,
                z_index=1,
                transform=Transform2D(x=192, y=192),
            ),
        ],
    )
    rle_bytes = export_psd(document, {asset_id: badge})
    # Raw uncompressed size of 512x512*4 + 128x128*4 is > 1.1 MB
    uncompressed_floor = (512 * 512 * 4) + (128 * 128 * 4)
    assert len(rle_bytes) <= uncompressed_floor * 0.5

    parsed = parse_psd(rle_bytes)
    assert (parsed.width, parsed.height) == (512, 512)
    assert [layer.name for layer in parsed.layers] == ["Background", "Badge"]
