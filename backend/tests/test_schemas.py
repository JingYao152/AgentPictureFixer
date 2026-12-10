"""Unit tests for non-destructive LayerDocument schemas."""

from __future__ import annotations

import json
import uuid

from pydantic import ValidationError
import pytest

from app.schemas.layer_doc import (
    ColorAdjustments,
    CropBox,
    LayerDocument,
    LayerNode,
    Transform2D,
)


def test_default_layer_document() -> None:
    """Verify default instantiation of LayerDocument."""
    doc = LayerDocument()
    assert doc.schema_version == "1.0"
    assert doc.canvas_width == 1080
    assert doc.canvas_height == 1080
    assert doc.active_layer_id is None
    assert doc.layers == []


def test_color_adjustments_bounds() -> None:
    """Verify validation bounds on 11 color adjustment parameters."""
    valid_adjustments = ColorAdjustments(
        exposure=0.5,
        contrast=-0.2,
        highlights=1.0,
        shadows=-1.0,
        temperature=0.0,
        tint=0.1,
        saturation=0.8,
        vibrance=0.4,
        sharpen=0.5,
        clarity=0.3,
        vignette=-0.1,
    )
    assert valid_adjustments.exposure == pytest.approx(0.5)
    assert valid_adjustments.sharpen == pytest.approx(0.5)

    # Out of range exposure (> 1.0)
    with pytest.raises(ValidationError):
        ColorAdjustments(exposure=1.5)

    # Out of range exposure (< -1.0)
    with pytest.raises(ValidationError):
        ColorAdjustments(exposure=-1.1)

    # Sharpen cannot be negative (ge=0.0)
    with pytest.raises(ValidationError):
        ColorAdjustments(sharpen=-0.1)


def test_transform_and_crop_bounds() -> None:
    """Verify affine transform parameters and crop bounding box."""
    crop = CropBox(x=10.0, y=20.0, width=500.0, height=400.0, aspect_ratio="5:4")
    transform = Transform2D(
        x=50.0,
        y=-30.0,
        scale_x=1.5,
        scale_y=1.5,
        rotation=45.0,
        flip_x=True,
        flip_y=False,
        crop=crop,
    )
    assert transform.scale_x == pytest.approx(1.5)
    assert transform.rotation == pytest.approx(45.0)

    # Invalid rotation (> 180)
    with pytest.raises(ValidationError):
        Transform2D(rotation=181.0)

    # Invalid scale (<= 0.01)
    with pytest.raises(ValidationError):
        Transform2D(scale_x=0.005)

    # Invalid crop width (<= 0)
    with pytest.raises(ValidationError):
        CropBox(width=0.0, height=100.0)


def test_layer_document_serialization_roundtrip() -> None:
    """Verify complete round-trip JSON serialization and deserialization."""
    asset_id = uuid.uuid4()
    raster_layer = LayerNode(
        name="Subject Layer",
        kind="raster",
        role="subject",
        asset_id=asset_id,
        opacity=0.95,
        adjustments=ColorAdjustments(exposure=0.2, saturation=0.3),
        transform=Transform2D(x=10.0, y=20.0),
    )
    text_layer = LayerNode(
        name="Title Text",
        kind="text",
        role="text",
        text_content="Summer Collection",
        font_family="SF Pro Display",
        font_size=48,
        font_color="#FFCC00",
    )

    doc = LayerDocument(
        canvas_width=1920,
        canvas_height=1080,
        active_layer_id=raster_layer.id,
        layers=[raster_layer, text_layer],
    )

    json_str = doc.model_dump_json()
    data = json.loads(json_str)

    restored_doc = LayerDocument.model_validate(data)
    assert restored_doc.canvas_width == 1920
    assert len(restored_doc.layers) == 2
    assert restored_doc.layers[0].asset_id == asset_id
    assert restored_doc.layers[0].adjustments.exposure == pytest.approx(0.2)
    assert restored_doc.layers[1].text_content == "Summer Collection"


def test_source_hash_round_trip() -> None:
    """Verify source_hash field round-trips and is optional."""
    layer = LayerNode(
        name="Extracted Layer",
        role="object",
        source_hash="a1b2c3d4e5f60718",
    )
    doc = LayerDocument(layers=[layer])
    restored = LayerDocument.model_validate(json.loads(doc.model_dump_json()))
    assert restored.layers[0].source_hash == "a1b2c3d4e5f60718"

    # Backward compatibility: document without source_hash is still valid
    doc_without = LayerDocument.model_validate(
        {"canvas_width": 1080, "canvas_height": 1080, "layers": [{"name": "L"}]}
    )
    assert doc_without.layers[0].source_hash is None


def test_blend_mode_and_mask_round_trip() -> None:
    """Verify blend and mask fields round-trip and legacy documents default."""
    mask_id = uuid.uuid4()
    layer = LayerNode(
        name="Masked",
        blend_mode="overlay",
        mask_asset_id=mask_id,
        mask_inverted=True,
    )
    restored = LayerDocument.model_validate(
        json.loads(LayerDocument(layers=[layer]).model_dump_json())
    )
    restored_layer = restored.layers[0]
    assert restored_layer.blend_mode == "overlay"
    assert restored_layer.mask_asset_id == mask_id
    assert restored_layer.mask_inverted is True

    legacy = LayerDocument.model_validate({"layers": [{"name": "Legacy"}]})
    assert legacy.layers[0].blend_mode == "normal"
    assert legacy.layers[0].mask_asset_id is None
    assert legacy.layers[0].mask_inverted is False

    with pytest.raises(ValidationError):
        LayerNode(name="Bad", blend_mode="difference")  # type: ignore[arg-type]


def test_forbid_extra_attributes() -> None:
    """Verify that unexpected extra attributes are rejected."""
    with pytest.raises(ValidationError):
        LayerDocument.model_validate({"canvas_width": 1000, "unrecognized_key": "bad"})


def test_text_layer_round_trip() -> None:
    """Verify every text attribute survives serialization unchanged."""
    layer = LayerNode(
        name="Headline",
        kind="text",
        role="text",
        text_content="Summer Sale 夏日促销",
        font_family="Noto Sans SC",
        font_size=64,
        font_color="rgba(255, 128, 0, 0.8)",
    )
    restored = LayerDocument.model_validate(
        json.loads(LayerDocument(layers=[layer]).model_dump_json())
    )
    text_layer = restored.layers[0]
    assert text_layer.text_content == "Summer Sale 夏日促销"
    assert text_layer.font_family == "Noto Sans SC"
    assert text_layer.font_size == 64
    assert text_layer.font_color == "rgba(255, 128, 0, 0.8)"
    assert text_layer.asset_id is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"font_family": ""},
        {"font_size": 0},
        {"font_size": 1001},
        {"font_color": "red"},
        {"font_color": "#12"},
        {"font_color": "rgba(255, 0, 0, 2)"},
    ],
)
def test_invalid_text_attributes_rejected(overrides: dict[str, object]) -> None:
    """Verify empty fonts, out-of-range sizes, and bad colors are rejected."""
    with pytest.raises(ValidationError):
        LayerNode(name="Bad", kind="text", **overrides)  # type: ignore[arg-type]
