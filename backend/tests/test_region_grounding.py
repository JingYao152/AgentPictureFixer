"""Tests for vision-language bounding-box grounding."""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING, Any, cast

import pytest
import pyvips

from app.services.region_grounding import (
    bbox_to_points,
    ground_region,
    parse_bbox_response,
)

if TYPE_CHECKING:
    from langchain_core.messages import HumanMessage


def test_parse_bbox_accepts_valid_json() -> None:
    """A compact JSON response yields the normalized box."""
    assert parse_bbox_response('{"bbox": [0.1, 0.2, 0.5, 0.6]}') == (
        0.1,
        0.2,
        0.5,
        0.6,
    )


def test_parse_bbox_accepts_prose_wrapped_json() -> None:
    """Surrounding prose does not hide a valid box."""
    text = 'The target is here: {"bbox": [0.2, 0.3, 0.4, 0.5]} — done.'

    assert parse_bbox_response(text) == (0.2, 0.3, 0.4, 0.5)


def test_parse_bbox_rejects_out_of_range_and_inverted_boxes() -> None:
    """Boxes outside 0..1 or with reversed edges are unusable."""
    assert parse_bbox_response('{"bbox": [0.5, 0.2, 1.2, 0.6]}') is None
    assert parse_bbox_response('{"bbox": [0.5, 0.6, 0.2, 0.1]}') is None


def test_parse_bbox_rejects_degenerate_area() -> None:
    """A zero-area box does not describe a region."""
    assert parse_bbox_response('{"bbox": [0.3, 0.3, 0.3, 0.6]}') is None
    assert parse_bbox_response('{"bbox": [0.3, 0.3, 0.3001, 0.3001]}') is None


def test_parse_bbox_returns_none_for_empty_or_non_json() -> None:
    """Missing targets and unparseable replies return None."""
    assert parse_bbox_response(None) is None
    assert parse_bbox_response("") is None
    assert parse_bbox_response("I cannot find that object.") is None
    assert parse_bbox_response('{"bbox": null}') is None


@pytest.mark.asyncio
async def test_ground_region_uses_injected_model_call() -> None:
    """The grounding call returns the parsed box from the model reply."""
    calls: list[object] = []

    def invoke(messages: list[HumanMessage]) -> str:
        calls.append(messages)
        return '{"bbox": [0.25, 0.25, 0.75, 0.75]}'

    box = await ground_region(b"\x89PNG\r\n\x1a\nfake", "the gold title", invoke=invoke)

    assert box == (0.25, 0.25, 0.75, 0.75)
    assert calls


@pytest.mark.asyncio
async def test_ground_region_returns_none_when_model_cannot_localize() -> None:
    """An empty reply and an empty prompt both fail safely."""
    assert (
        await ground_region(
            b"\x89PNG\r\n\x1a\nfake", "the gold title", invoke=lambda _messages: ""
        )
        is None
    )
    assert await ground_region(b"\x89PNG\r\n\x1a\nfake", "   ") is None


@pytest.mark.asyncio
async def test_ground_region_downsamples_large_image_to_1024_jpeg() -> None:
    """A 4000x3000 PNG is downsampled via pyvips to 1024x768 JPEG Q=80."""
    large_png = bytes(
        cast("Any", pyvips.Image).black(4000, 3000, bands=3).pngsave_buffer()
    )
    captured_urls: list[str] = []

    def invoke(messages: list[HumanMessage]) -> str:
        blocks = cast("list[dict[str, Any]]", messages[0].content)
        captured_urls.append(str(blocks[1]["image_url"]["url"]))
        return '{"bbox": [0.1, 0.2, 0.5, 0.6]}'

    box = await ground_region(large_png, "red coffee mug", invoke=invoke)

    assert box == (0.1, 0.2, 0.5, 0.6)
    assert len(captured_urls) == 1
    assert captured_urls[0].startswith("data:image/jpeg;base64,")
    decoded = base64.b64decode(captured_urls[0].split(",", 1)[1])
    sent_img = cast("Any", pyvips.Image).new_from_buffer(decoded, "")
    assert max(int(sent_img.width), int(sent_img.height)) <= 1024
    assert int(sent_img.width) == 1024
    assert int(sent_img.height) == 768


@pytest.mark.asyncio
async def test_ground_region_preserves_small_image_dimensions() -> None:
    """A 640x480 image is encoded as JPEG without upscaling."""
    small_png = bytes(
        cast("Any", pyvips.Image).black(640, 480, bands=3).pngsave_buffer()
    )
    captured_urls: list[str] = []

    def invoke(messages: list[HumanMessage]) -> str:
        blocks = cast("list[dict[str, Any]]", messages[0].content)
        captured_urls.append(str(blocks[1]["image_url"]["url"]))
        return '{"bbox": [0.2, 0.2, 0.8, 0.8]}'

    box = await ground_region(small_png, "logo", invoke=invoke)

    assert box == (0.2, 0.2, 0.8, 0.8)
    decoded = base64.b64decode(captured_urls[0].split(",", 1)[1])
    sent_img = cast("Any", pyvips.Image).new_from_buffer(decoded, "")
    assert int(sent_img.width) == 640
    assert int(sent_img.height) == 480


def test_bbox_to_points_builds_interior_grid_and_negative_ring() -> None:
    """The box becomes a 3x3 positive grid plus four outside points."""
    points = bbox_to_points((0.25, 0.25, 0.75, 0.75), 100, 100)

    assert len(points) == 13
    assert sum(point["label"] == "foreground" for point in points) == 9
    assert sum(point["label"] == "background" for point in points) == 4
    assert all(0 <= point["x"] <= 99 for point in points)
    assert all(0 <= point["y"] <= 99 for point in points)
    assert {"x": 25.0, "y": 25.0, "label": "foreground"} not in points


@pytest.mark.parametrize("width,height", [(1, 1), (8, 8)])
def test_bbox_to_points_clamps_to_tiny_images(width: int, height: int) -> None:
    """Points stay inside very small images."""
    points = bbox_to_points((0.0, 0.0, 1.0, 1.0), width, height)

    assert all(point["x"] <= width - 1 for point in points)
    assert all(point["y"] <= height - 1 for point in points)
