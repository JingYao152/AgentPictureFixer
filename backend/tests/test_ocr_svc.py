"""Unit tests for OCR box normalization and text-region image helpers."""

from __future__ import annotations

import io
from typing import Any

import pytest
import pyvips

from app.services.ocr_svc import (
    extract_text_boxes,
    ocr_source_hash,
    punch_alpha,
    sample_text_colors,
    scale_text_boxes,
    sort_text_boxes,
    text_mask_png,
)


def _png(image: Any) -> bytes:  # ruff: ignore[any-type] - Pillow image
    """Encode a Pillow image as PNG bytes.

    Args:
        image: Pillow image.

    Returns:
        PNG bytes.
    """
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_extract_text_boxes_filters_and_normalizes() -> None:
    """Provider payloads become clean source-pixel boxes."""
    payload = {
        "texts": [
            {"text": "Hello", "bbox": [10, 20, 60, 50], "confidence": 0.9},
            {"text": "   ", "bbox": [0, 0, 20, 20], "confidence": 0.9},
            {"text": "tiny", "bbox": [0, 0, 2, 2], "confidence": 0.9},
            {"text": "unsure", "bbox": [0, 0, 20, 20], "confidence": 0.2},
            {"text": "certain", "bbox": [0, 0, 20, 20]},
            {"text": "normalized", "bbox": [0.1, 0.2, 0.5, 0.6]},
        ]
    }

    boxes = extract_text_boxes(payload, 100, 100)

    assert [box["text"] for box in boxes] == ["Hello", "certain", "normalized"]
    assert boxes[0] == {
        "text": "Hello",
        "x": 10,
        "y": 20,
        "width": 50,
        "height": 30,
        "confidence": 0.9,
    }
    assert boxes[2]["x"] == 10
    assert boxes[2]["y"] == 20
    assert boxes[2]["width"] == 40
    assert boxes[2]["height"] == 40


def test_extract_text_boxes_reads_point_quads() -> None:
    """Four-corner point lists are reduced to their bounding rectangle."""
    payload = {
        "results": [
            {
                "text": "Quad",
                "quad": [[5, 5], [25, 7], [24, 20], [4, 18]],
            }
        ]
    }

    boxes = extract_text_boxes(payload, 100, 100)

    assert len(boxes) == 1
    assert boxes[0] == {
        "text": "Quad",
        "x": 4,
        "y": 5,
        "width": 21,
        "height": 15,
    }


def test_extract_text_boxes_accepts_mapping_bbox() -> None:
    """Mapping-shaped boxes with left/top/right/bottom are supported."""
    payload = {
        "text": "Mapping",
        "bbox": {"left": 3, "top": 4, "right": 33, "bottom": 24},
        "confidence": 0.75,
    }

    boxes = extract_text_boxes(payload, 64, 64)

    assert boxes == [
        {
            "text": "Mapping",
            "x": 3,
            "y": 4,
            "width": 30,
            "height": 20,
            "confidence": 0.75,
        }
    ]


def test_extract_text_boxes_returns_empty_for_unknown_payload() -> None:
    """Unknown response shapes yield no boxes instead of raising."""
    assert extract_text_boxes({"unexpected": []}, 100, 100) == []
    assert extract_text_boxes("not json", 100, 100) == []


def test_extract_text_boxes_parses_nvidia_nim_text_detections() -> None:
    """NVIDIA NIM normalized polygon detections parse into pixel boxes."""
    payload = {
        "data": [
            {
                "index": 0,
                "text_detections": [
                    {
                        "text_prediction": {
                            "text": "HELLO WORLD",
                            "confidence": 0.985,
                        },
                        "bounding_box": {
                            "points": [
                                {"x": 0.10, "y": 0.25},
                                {"x": 1.02, "y": 0.25},
                                {"x": 1.02, "y": 0.50},
                                {"x": 0.10, "y": 0.50},
                            ]
                        },
                    },
                    {
                        "text_prediction": {"text": "MALFORMED", "confidence": 0.99},
                        "bounding_box": {"points": [{"x": 0.1}, {"y": 0.2}]},
                    },
                ],
            }
        ]
    }

    boxes = extract_text_boxes(payload, 500, 200)

    assert boxes == [
        {
            "text": "HELLO WORLD",
            "x": 50,
            "y": 50,
            "width": 450,
            "height": 50,
            "confidence": 0.985,
        }
    ]


def test_extract_text_boxes_parses_fal_florence_quad_boxes() -> None:
    """FAL Florence-2 quad_boxes carrying x/y/w/h/label parse cleanly."""
    payload = {
        "results": {
            "quad_boxes": [
                {"x": 12.0, "y": 24.0, "w": 180.0, "h": 42.0, "label": "STUDIO"},
                {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0, "label": "."},
            ]
        }
    }

    boxes = extract_text_boxes(payload, 300, 150)

    assert boxes == [
        {
            "text": "STUDIO",
            "x": 12,
            "y": 24,
            "width": 180,
            "height": 42,
        }
    ]


def test_sort_and_scale_text_boxes() -> None:
    """Boxes sort in reading order and scale to a different canvas."""
    boxes = [
        {"text": "second", "x": 50, "y": 10, "width": 20, "height": 10},
        {"text": "third", "x": 5, "y": 40, "width": 20, "height": 10},
        {"text": "first", "x": 5, "y": 10, "width": 20, "height": 10},
    ]

    ordered = sort_text_boxes(boxes)
    scaled = scale_text_boxes(ordered, 100, 50, 200, 100)

    assert [box["text"] for box in ordered] == ["first", "second", "third"]
    assert scaled[0] == {"text": "first", "x": 10, "y": 20, "width": 40, "height": 20}
    assert scaled[2]["y"] == 80


def test_text_mask_and_punch_alpha() -> None:
    """Masked text regions become transparent while other pixels stay opaque."""
    image = pyvips.Image.black(40, 40).new_from_image([200, 100, 50, 255])
    image = image.cast("uchar")
    source = bytes(image.write_to_buffer(".png"))
    mask = text_mask_png(
        [{"text": "x", "x": 5, "y": 5, "width": 10, "height": 10}],
        40,
        40,
        padding=0,
    )

    punched = punch_alpha(source, mask)
    result = pyvips.Image.new_from_buffer(punched, "")
    alpha = result.extract_band(3)

    assert alpha.getpoint(10, 10)[0] == 0
    assert alpha.getpoint(30, 30)[0] == 255


def test_ocr_source_hash_is_stable_and_prefixed() -> None:
    """The same box and revision produce the same OCR provenance hash."""
    box = {"text": "Title", "x": 1, "y": 2, "width": 30, "height": 10}

    first = ocr_source_hash("rev-1", box, 0)
    second = ocr_source_hash("rev-1", box, 0)
    other = ocr_source_hash("rev-2", box, 0)

    assert first == second
    assert first.startswith("ocr:")
    assert first != other


def test_sample_text_colors_keeps_a_gold_title() -> None:
    """A gold title on a dark box samples gold, not the white default."""
    image_module = pytest.importorskip("PIL.Image")
    draw_module = pytest.importorskip("PIL.ImageDraw")
    image = image_module.new("RGB", (120, 60), (18, 18, 18))
    draw_module.Draw(image).rectangle((8, 26, 112, 34), fill=(212, 175, 55))

    colors = sample_text_colors(
        _png(image),
        [{"text": "GOLD", "x": 0, "y": 0, "width": 120, "height": 60}],
    )

    assert len(colors) == 1
    red, green, blue = (int(colors[0][index : index + 2], 16) for index in (1, 3, 5))
    assert red > 150
    assert green > 120
    assert blue < 120
    assert colors[0] != "#FFFFFF"


def test_sample_text_colors_falls_back_to_contrast_against_background() -> None:
    """A box without contrasting pixels uses black or white by luminance."""
    image_module = pytest.importorskip("PIL.Image")
    white = _png(image_module.new("RGB", (32, 32), (245, 245, 245)))
    black = _png(image_module.new("RGB", (32, 32), (10, 10, 10)))
    box = {"text": "X", "x": 0, "y": 0, "width": 32, "height": 32}

    assert sample_text_colors(white, [box]) == ["#111111"]
    assert sample_text_colors(black, [box]) == ["#FFFFFF"]


def test_ocr_text_layer_uses_sampled_style_and_box_height() -> None:
    """OCR layers keep the sampled color and an 80% box-height font size."""
    from app.schemas.layer_doc import LayerDocument
    from app.worker.worker import _ocr_text_layers

    document = LayerDocument(canvas_width=200, canvas_height=100)
    layers = _ocr_text_layers(
        document,
        [{"text": "GOLD", "x": 0, "y": 0, "width": 100, "height": 50}],
        200,
        100,
        "rev-1",
        ["#D4AF37"],
    )

    assert layers[0].font_color == "#D4AF37"
    assert layers[0].font_family == "Inter"
    assert layers[0].font_size == 40
