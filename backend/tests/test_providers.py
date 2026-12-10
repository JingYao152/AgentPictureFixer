"""Unit tests for BaseVisionProvider and MockVisionProvider."""

from __future__ import annotations

import pytest

from app.providers.mock_provider import MockVisionProvider
from app.providers.tasks import VisionTask
from app.services.image_svc import inspect_image_bytes


@pytest.mark.asyncio
async def test_mock_provider_generate_image() -> None:
    """Verify procedural generation of test images with metadata and BlurHash."""
    provider = MockVisionProvider(step_delay=0.0)
    images = await provider.generate_image(
        prompt="Cyberpunk sunset", width=128, height=128, count=2
    )

    assert len(images) == 2
    for img_bytes in images:
        meta, blurhash = inspect_image_bytes(img_bytes)
        assert meta.width == 128
        assert meta.height == 128
        assert not meta.has_alpha
        assert len(blurhash) >= 6


@pytest.mark.asyncio
async def test_mock_provider_remove_background() -> None:
    """Verify background removal creates RGBA PNG with alpha channel."""
    provider = MockVisionProvider(step_delay=0.0)
    base_imgs = await provider.generate_image(
        prompt="Portrait subject", width=128, height=128, count=1
    )
    cutout = await provider.remove_background(base_imgs[0])

    meta, blurhash = inspect_image_bytes(cutout)
    assert meta.width == 128
    assert meta.height == 128
    assert meta.has_alpha
    assert len(blurhash) >= 6


@pytest.mark.asyncio
async def test_mock_provider_decompose_layers() -> None:
    """Verify decomposition yields subject and background layers."""
    provider = MockVisionProvider(step_delay=0.0)
    base_imgs = await provider.generate_image(
        prompt="Scene", width=100, height=100, count=1
    )
    layers = await provider.decompose_layers(base_imgs[0])

    assert "subject" in layers
    assert "background" in layers

    sub_meta, _ = inspect_image_bytes(layers["subject"])
    bg_meta, _ = inspect_image_bytes(layers["background"])

    assert sub_meta.has_alpha
    assert not bg_meta.has_alpha


@pytest.mark.asyncio
async def test_mock_provider_inpaint_and_relight() -> None:
    """Verify inpaint and relight operations produce valid image outputs."""
    provider = MockVisionProvider(step_delay=0.0)
    base_imgs = await provider.generate_image(
        prompt="Base room", width=96, height=96, count=1
    )
    mask_imgs = await provider.generate_image(
        prompt="Mask", width=96, height=96, count=1
    )

    inpainted = await provider.inpaint(base_imgs[0], mask_imgs[0], "golden lamp")
    inpaint_meta, _ = inspect_image_bytes(inpainted)
    assert inpaint_meta.width == 96
    assert inpaint_meta.height == 96

    relit = await provider.relight(base_imgs[0], "golden hour warmth")
    relit_meta, _ = inspect_image_bytes(relit)
    assert relit_meta.width == 96
    assert relit_meta.height == 96


@pytest.mark.asyncio
async def test_mock_provider_inpaint_and_relight_rgba() -> None:
    """Verify inpaint and relight preserve four-band RGBA images."""
    provider = MockVisionProvider(step_delay=0.0)
    base = (await provider.generate_image("Base room", 96, 96, 1))[0]
    rgba = await provider.remove_background(base)
    mask = (await provider.generate_image("Mask", 96, 96, 1))[0]

    inpainted = await provider.inpaint(rgba, mask, "golden lamp")
    inpaint_meta, _ = inspect_image_bytes(inpainted)
    assert inpaint_meta.has_alpha

    relit = await provider.relight(rgba, "golden hour warmth")
    relit_meta, _ = inspect_image_bytes(relit)
    assert relit_meta.has_alpha


@pytest.mark.asyncio
async def test_mock_provider_upscale() -> None:
    """Verify 2x upscale magnifies image resolution accurately."""
    provider = MockVisionProvider(step_delay=0.0)
    base_imgs = await provider.generate_image(
        prompt="Thumbnail", width=80, height=80, count=1
    )
    upscaled = await provider.upscale(base_imgs[0], scale=2.0)

    meta, _ = inspect_image_bytes(upscaled)
    assert meta.width == 160
    assert meta.height == 160


def test_every_task_maps_to_adapter_methods() -> None:
    """Every declared task resolves to a concrete adapter method."""
    from app.providers.adapters import OpenAICompatibleAdapter
    from app.providers.tasks import ADAPTER_METHODS, VisionTask

    assert set(ADAPTER_METHODS) == set(VisionTask)
    for task in VisionTask:
        assert hasattr(OpenAICompatibleAdapter, ADAPTER_METHODS[task]), task


@pytest.mark.asyncio
async def test_mock_provider_segment_returns_alpha_mask() -> None:
    """The mock segmenter returns an alpha mask at the source resolution."""
    provider = MockVisionProvider(step_delay=0.0)
    base_imgs = await provider.generate_image(
        prompt="Portrait", width=120, height=90, count=1
    )

    mask = await provider.segment(
        base_imgs[0],
        [
            {"x": 60, "y": 45, "label": "foreground"},
            {"x": 5, "y": 5, "label": "background"},
        ],
    )

    meta, _ = inspect_image_bytes(mask)
    assert meta.width == 120
    assert meta.height == 90
    assert meta.has_alpha


@pytest.mark.asyncio
async def test_mock_provider_segment_accepts_prompt() -> None:
    """The mock segmenter accepts and ignores an optional prompt."""
    provider = MockVisionProvider(step_delay=0.0)
    base = (await provider.generate_image("Portrait", 32, 24, 1))[0]

    mask = await provider.segment(base, [], prompt="a red circle")

    meta, _ = inspect_image_bytes(mask)
    assert (meta.width, meta.height) == (32, 24)
    assert meta.has_alpha


@pytest.mark.asyncio
async def test_mock_provider_ocr_returns_no_boxes() -> None:
    """The mock never fabricates OCR text or coordinates."""
    provider = MockVisionProvider(step_delay=0.0)
    base = (await provider.generate_image("Poster", 32, 24, 1))[0]

    boxes = await provider.ocr(base)

    assert boxes == []
    result = await provider.run_task(VisionTask.OCR, image_data=base)
    assert result.source == "mock"
    assert result.output == []


@pytest.mark.asyncio
async def test_mock_run_task_reports_mock_provenance() -> None:
    """The mock provider reports itself as the result source."""
    provider = MockVisionProvider(step_delay=0.0)

    result = await provider.run_task(
        VisionTask.GENERATE, prompt="Scene", width=32, height=32, count=1
    )

    assert result.source == "mock"
    assert result.fallback_reason is None
    assert result.cost == pytest.approx(0.0)
    assert len(result.output) == 1
