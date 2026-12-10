"""Environment-gated smoke tests against the configured real providers."""

from __future__ import annotations

import os
from typing import Any, cast

import pytest
import pyvips

from app.providers.cloud_provider import CloudAPIProvider
from app.providers.mock_provider import MockVisionProvider
from app.providers.tasks import VisionTask
from app.services.image_svc import inspect_image_bytes

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.getenv("REAL_PROVIDER_SMOKE") != "1",
        reason="Set REAL_PROVIDER_SMOKE=1 to call the configured provider",
    ),
]


def _task_enabled(task: VisionTask) -> bool:
    """Return whether the task is selected by the live-smoke whitelist.

    Args:
        task: Visual task to inspect.

    Returns:
        True when REAL_PROVIDER_TASKS is unset or contains the task.
    """
    raw = os.getenv("REAL_PROVIDER_TASKS")
    if not raw:
        return True
    enabled = {item.strip() for item in raw.split(",") if item.strip()}
    return task.value in enabled


def _skip_unless_enabled(task: VisionTask) -> None:
    """Skip the current test when the task is outside the live whitelist.

    Args:
        task: Visual task under test.
    """
    if not _task_enabled(task):
        pytest.skip(f"{task.value} is not in REAL_PROVIDER_TASKS")


def _has_real_provider(provider: CloudAPIProvider, task: VisionTask) -> bool:
    """Return whether at least one real provider declares the task.

    Args:
        provider: Configured routing provider.
        task: Visual task to inspect.

    Returns:
        True when the task is served by a real provider.
    """
    return any(
        row["task"] == task.value and row["providers"]
        for row in provider.capabilities()
    )


async def _mock_image(width: int, height: int) -> bytes:
    """Build a zero-cost input image for a live task call.

    Args:
        width: Image width.
        height: Image height.

    Returns:
        PNG bytes.
    """
    return (
        await MockVisionProvider(step_delay=0.0).generate_image(
            "a red circle on a white background", width, height, 1
        )
    )[0]


def _ocr_fixture() -> bytes:
    """Build a white image with black text for a real OCR call.

    Returns:
        PNG bytes containing readable text.
    """
    glyphs = pyvips.Image.text("HELLO WORLD", font="sans 64", width=400, align="centre")
    patch = (glyphs > 128).ifthenelse(0, 255).cast("uchar")
    canvas = pyvips.Image.black(512, 256).new_from_image([255, 255, 255]).cast("uchar")
    return bytes(canvas.insert(patch, 56, 100).write_to_buffer(".png"))


def _mock_mask(width: int, height: int) -> bytes:
    """Build a zero-cost centered mask for a live inpaint call.

    Args:
        width: Canvas width.
        height: Canvas height.

    Returns:
        Single-band PNG mask bytes.
    """
    mask = pyvips.Image.black(width, height)
    white = pyvips.Image.black(width // 2, height // 2).new_from_image(255)
    return bytes(mask.insert(white, width // 4, height // 4).write_to_buffer(".png"))


@pytest.mark.asyncio
async def test_real_generation_smoke() -> None:
    """Generate one image through the configured real provider."""
    _skip_unless_enabled(VisionTask.GENERATE)
    provider = CloudAPIProvider(mode="real")

    result = await provider.run_task(
        VisionTask.GENERATE,
        prompt="a red circle on a white background",
        width=768,
        height=768,
        count=1,
    )

    images = cast("list[bytes]", result.output)
    assert images
    meta, _ = inspect_image_bytes(images[0])
    assert meta.width > 0
    assert result.source.startswith("cloud:")


@pytest.mark.asyncio
async def test_real_remove_background_smoke() -> None:
    """Remove the background through a real provider when one is configured."""
    _skip_unless_enabled(VisionTask.REMOVE_BACKGROUND)
    provider = CloudAPIProvider(mode="real")
    if not _has_real_provider(provider, VisionTask.REMOVE_BACKGROUND):
        pytest.skip("No real remove_background provider is configured")

    result = await provider.run_task(
        VisionTask.REMOVE_BACKGROUND, image_data=await _mock_image(256, 256)
    )

    assert isinstance(result.output, bytes)
    meta, _ = inspect_image_bytes(result.output)
    assert meta.has_alpha
    assert (meta.width, meta.height) == (256, 256)


@pytest.mark.asyncio
async def test_real_segment_smoke() -> None:
    """Compute a point-guided mask through a real provider."""
    _skip_unless_enabled(VisionTask.SEGMENT)
    provider = CloudAPIProvider(mode="real")
    if not _has_real_provider(provider, VisionTask.SEGMENT):
        pytest.skip("No real segment provider is configured")

    result = await provider.run_task(
        VisionTask.SEGMENT,
        image_data=await _mock_image(256, 256),
        points=[{"x": 128, "y": 128, "label": "foreground"}],
        prompt="the main subject",
    )

    assert isinstance(result.output, bytes)
    meta, _ = inspect_image_bytes(result.output)
    assert meta.has_alpha
    assert (meta.width, meta.height) == (256, 256)


@pytest.mark.asyncio
async def test_real_ocr_smoke() -> None:
    """Detect text through a real OCR provider when one is configured."""
    _skip_unless_enabled(VisionTask.OCR)
    provider = CloudAPIProvider(mode="real")
    if not _has_real_provider(provider, VisionTask.OCR):
        pytest.skip("No real ocr provider is configured")

    result = await provider.run_task(VisionTask.OCR, image_data=_ocr_fixture())

    assert isinstance(result.output, list)
    boxes = cast("list[dict[str, Any]]", result.output)
    assert boxes
    assert any("HELLO" in str(box["text"]).upper() for box in boxes)
    assert result.source.startswith("cloud:")
    for box in boxes:
        assert 0 <= int(box["x"]) < 512
        assert 0 <= int(box["y"]) < 256
        assert 0 < int(box["width"]) <= 512
        assert 0 < int(box["height"]) <= 256


@pytest.mark.asyncio
async def test_real_inpaint_smoke() -> None:
    """Inpaint a masked region through a real provider."""
    _skip_unless_enabled(VisionTask.INPAINT)
    provider = CloudAPIProvider(mode="real")
    if not _has_real_provider(provider, VisionTask.INPAINT):
        pytest.skip("No real inpaint provider is configured")

    result = await provider.run_task(
        VisionTask.INPAINT,
        image_data=await _mock_image(256, 256),
        mask_data=_mock_mask(256, 256),
        prompt="a soft blue gradient",
    )

    assert isinstance(result.output, bytes)
    meta, _ = inspect_image_bytes(result.output)
    assert (meta.width, meta.height) == (256, 256)


@pytest.mark.asyncio
async def test_real_relight_smoke() -> None:
    """Relight an image through a real provider."""
    _skip_unless_enabled(VisionTask.RELIGHT)
    provider = CloudAPIProvider(mode="real")
    if not _has_real_provider(provider, VisionTask.RELIGHT):
        pytest.skip("No real relight provider is configured")

    result = await provider.run_task(
        VisionTask.RELIGHT,
        image_data=await _mock_image(256, 256),
        prompt="soft studio lighting",
    )

    assert isinstance(result.output, bytes)
    meta, _ = inspect_image_bytes(result.output)
    assert (meta.width, meta.height) == (256, 256)


@pytest.mark.asyncio
async def test_real_upscale_smoke() -> None:
    """Upscale an image through a real provider."""
    _skip_unless_enabled(VisionTask.UPSCALE)
    provider = CloudAPIProvider(mode="real")
    if not _has_real_provider(provider, VisionTask.UPSCALE):
        pytest.skip("No real upscale provider is configured")

    result = await provider.run_task(
        VisionTask.UPSCALE, image_data=await _mock_image(256, 256), scale=2.0
    )

    assert isinstance(result.output, bytes)
    meta, _ = inspect_image_bytes(result.output)
    assert (meta.width, meta.height) == (512, 512)


@pytest.mark.asyncio
async def test_real_decompose_smoke() -> None:
    """Decompose an image through a real provider's composed pipeline."""
    _skip_unless_enabled(VisionTask.DECOMPOSE_LAYERS)
    provider = CloudAPIProvider(mode="real")
    if not _has_real_provider(provider, VisionTask.DECOMPOSE_LAYERS):
        pytest.skip("No real decompose_layers provider is configured")

    result = await provider.run_task(
        VisionTask.DECOMPOSE_LAYERS, image_data=await _mock_image(256, 256)
    )

    assert isinstance(result.output, dict)
    assert {"subject", "background"} <= set(result.output)
    subject_meta, _ = inspect_image_bytes(result.output["subject"])
    background_meta, _ = inspect_image_bytes(result.output["background"])
    assert subject_meta.has_alpha
    assert (subject_meta.width, subject_meta.height) == (256, 256)
    assert (background_meta.width, background_meta.height) == (256, 256)
