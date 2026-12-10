"""Environment-gated live acceptance for the repaired edit chains."""

from __future__ import annotations

import asyncio
import os
from typing import Any, cast
from unittest.mock import AsyncMock
import uuid

import pytest
import pyvips

from app.providers.cloud_provider import CloudAPIProvider
from app.providers.mock_provider import MockVisionProvider
from app.providers.tasks import VisionTask
from app.schemas.layer_doc import LayerDocument, LayerNode
from app.services.image_svc import inspect_image_bytes, mask_has_selection
from app.services.ocr_svc import sample_text_colors
from app.services.region_grounding import (
    bbox_to_points,
    get_grounding_model,
    ground_region,
)
from app.worker import worker
from tests.test_worker import (
    _current_doc,  # pyright: ignore[reportPrivateUsage]
    _harness,  # pyright: ignore[reportPrivateUsage]
    _patch_storage,  # pyright: ignore[reportPrivateUsage]
    _run_job,  # pyright: ignore[reportPrivateUsage]
)

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.getenv("REAL_PROVIDER_SMOKE") != "1",
        reason="Set REAL_PROVIDER_SMOKE=1 to call the configured providers",
    ),
]


def _has_real_provider(provider: CloudAPIProvider, task: VisionTask) -> bool:
    """Return whether at least one real provider serves the task.

    Returns:
        True when the capability row lists a provider.
    """
    return any(
        row["task"] == task.value and row["providers"]
        for row in provider.capabilities()
    )


async def _gradient_image(width: int, height: int) -> bytes:
    """Build a zero-cost source image for provider calls.

    Returns:
        PNG bytes with a smooth color gradient.
    """
    return (
        await MockVisionProvider(step_delay=0.0).generate_image(
            "a color gradient", width, height, 1
        )
    )[0]


def _gold_text_image() -> bytes:
    """Build a white canvas with warm gold text.

    Returns:
        PNG bytes containing the word GOLD in #D4AF37.
    """
    glyphs = pyvips.Image.text("GOLD", font="sans 140", width=640, align="centre")
    ink = (glyphs > 128).cast("uchar")
    ink_rgb = ink.bandjoin([ink, ink])
    gold = pyvips.Image.black(ink.width, ink.height).new_from_image([212, 175, 55])
    white = pyvips.Image.black(ink.width, ink.height).new_from_image([255, 255, 255])
    colored = ink_rgb.ifthenelse(gold, white).cast("uchar")
    canvas = pyvips.Image.black(640, 320).new_from_image([255, 255, 255]).cast("uchar")
    left = max(0, (canvas.width - colored.width) // 2)
    top = max(0, (canvas.height - colored.height) // 2)
    return bytes(canvas.insert(colored, left, top).write_to_buffer(".png"))


def _mean_difference(left: bytes, right: bytes) -> float:
    """Return the mean absolute RGB difference between two encoded images.

    Returns:
        Mean absolute channel difference.
    """
    first = pyvips.Image.new_from_buffer(left, "").extract_band(0, n=3)
    second = pyvips.Image.new_from_buffer(right, "").extract_band(0, n=3)
    assert (first.width, first.height) == (second.width, second.height)
    return float(
        cast(
            "float",
            (first.cast("int") - second.cast("int")).abs().avg(),
        )
    )


@pytest.mark.asyncio
async def test_live_text_erase_chain() -> None:
    """Ground a prompt, segment its points, then erase the masked region."""
    provider = CloudAPIProvider(mode="real")
    if not (
        _has_real_provider(provider, VisionTask.SEGMENT)
        and _has_real_provider(provider, VisionTask.INPAINT)
    ):
        pytest.skip("Segment and inpaint both need a real provider")
    if get_grounding_model() is None:
        pytest.skip("No VLM is configured for prompt grounding")

    image = await _gradient_image(512, 512)
    bbox = await ground_region(image, "the brightest area")
    assert bbox is not None, "The VLM could not localize the described target"

    points = bbox_to_points(bbox, 512, 512)
    segmented = await provider.run_task(
        VisionTask.SEGMENT, image_data=image, points=points, prompt=None
    )
    mask = cast("bytes", segmented.output)
    assert await asyncio.to_thread(mask_has_selection, mask)

    erased = await provider.run_task(
        VisionTask.INPAINT,
        image_data=image,
        mask_data=mask,
        prompt="remove the brightest area",
    )
    output = cast("bytes", erased.output)
    meta, _ = inspect_image_bytes(output)
    assert (meta.width, meta.height) == (512, 512)
    assert _mean_difference(image, output) > 1.0
    print(
        f"[live] text erase chain bbox={bbox} source={segmented.source}/"
        f"{erased.source} diff={_mean_difference(image, output):.2f}"
    )


@pytest.mark.asyncio
async def test_live_remove_background_hides_the_base(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A real cutout keeps the base in the document but hides it."""
    provider = CloudAPIProvider(mode="real")
    if not _has_real_provider(provider, VisionTask.REMOVE_BACKGROUND):
        pytest.skip("No real remove_background provider is configured")

    image = await _gradient_image(128, 128)
    source = LayerNode(
        id="base",
        name="Base",
        kind="raster",
        role="base",
        asset_id=uuid.uuid4(),
        z_index=0,
    )
    document = LayerDocument(
        canvas_width=128,
        canvas_height=128,
        active_layer_id="base",
        layers=[source],
    )
    env = _harness("remove_background", {"layer_id": "base"}, document)
    monkeypatch.setattr(worker, "_get_base_image_bytes", AsyncMock(return_value=image))
    _patch_storage(monkeypatch)

    result = await _run_job(env, provider)

    assert result["status"] == "succeeded"
    assert result["data"]["source"].startswith("cloud:")
    layers = _current_doc(env).layers or []
    base = next(layer for layer in layers if layer.id == "base")
    cutouts = [layer for layer in layers if layer.role == "subject"]
    assert base.visible is False
    assert len(cutouts) == 1
    assert cutouts[0].visible is True
    print(f"[live] remove_background source={result['data']['source']}")


@pytest.mark.asyncio
async def test_live_ocr_layers_sample_color_and_size() -> None:
    """Real OCR boxes become text layers with sampled color and bbox-derived size."""
    provider = CloudAPIProvider(mode="real")
    if not _has_real_provider(provider, VisionTask.OCR):
        pytest.skip("No real OCR provider is configured")

    image = _gold_text_image()
    meta, _ = inspect_image_bytes(image)
    detected = await provider.run_task(VisionTask.OCR, image_data=image)
    boxes = cast("list[dict[str, Any]]", detected.output)
    assert boxes, "The OCR provider returned no text boxes"

    colors = await asyncio.to_thread(sample_text_colors, image, boxes)
    layers = worker._ocr_text_layers(  # pyright: ignore[reportPrivateUsage]
        LayerDocument(canvas_width=meta.width, canvas_height=meta.height),
        boxes,
        meta.width,
        meta.height,
        "live-revision",
        colors,
    )

    assert len(layers) == len(boxes)
    for index, layer in enumerate(layers):
        assert layer.font_family == "Inter"
        assert layer.font_size >= 10
        assert layer.font_color == colors[index]
    assert any(layer.font_color.upper() != "#FFFFFF" for layer in layers)
    print(
        f"[live] ocr boxes={len(boxes)} colors={colors[:3]} "
        f"sizes={[layer.font_size for layer in layers][:3]} "
        f"source={detected.source}"
    )
