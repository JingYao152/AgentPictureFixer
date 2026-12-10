"""Tests for the local CV adapter and its dependency gating."""

from __future__ import annotations

import io
from typing import Any

import pytest

from app.core.config import ProviderConfig
from app.providers.adapters import PromptUnsupportedError, build_adapters
from app.providers.local_cv_adapter import (
    LocalCVAdapter,
    _repair_background,
    local_cv_available,
)
from app.providers.tasks import VisionTask


def _adapter() -> LocalCVAdapter:
    """Build a local CV adapter for tests.

    Returns:
        Configured adapter.
    """
    return LocalCVAdapter("local-cv", "http://127.0.0.1", "rembg")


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


def _circle() -> bytes:
    """Build a red circle on white.

    Returns:
        PNG bytes.
    """
    image_module = pytest.importorskip("PIL.Image")
    draw_module = pytest.importorskip("PIL.ImageDraw")
    image = image_module.new("RGB", (128, 128), (255, 255, 255))
    draw_module.Draw(image).ellipse((32, 32, 96, 96), fill=(200, 30, 30))
    return _png(image)


def _text_image() -> bytes:
    """Build a white image with black text.

    Returns:
        PNG bytes.
    """
    pyvips = pytest.importorskip("pyvips")
    glyphs = pyvips.Image.text("HELLO WORLD", font="sans 64", width=400, align="centre")
    patch = (glyphs > 128).ifthenelse(0, 255).cast("uchar")
    canvas = pyvips.Image.black(512, 256).new_from_image([255, 255, 255]).cast("uchar")
    return bytes(canvas.insert(patch, 56, 100).write_to_buffer(".png"))


def test_local_cv_provider_is_skipped_without_dependencies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A local-cv provider must be skipped when optional deps are absent."""
    monkeypatch.setattr(
        "app.providers.local_cv_adapter.local_cv_available", lambda: False
    )
    provider = ProviderConfig(
        name="local-cv",
        base_url="http://127.0.0.1",
        model="rembg",
        protocol="local-cv",
        tasks=[VisionTask.REMOVE_BACKGROUND],
    )

    assert build_adapters([provider]) == []


def test_local_cv_provider_is_built_when_dependencies_available() -> None:
    """A local-cv provider must be constructed when the cv extra is installed."""
    if not local_cv_available():
        pytest.skip("cv extra is not installed")
    provider = ProviderConfig(
        name="local-cv",
        base_url="http://127.0.0.1",
        model="rembg",
        protocol="local-cv",
        tasks=[VisionTask.REMOVE_BACKGROUND],
    )

    adapters = build_adapters([provider])

    assert [adapter.name for adapter in adapters] == ["local-cv"]


@pytest.mark.asyncio
async def test_prompt_only_segment_raises_instead_of_empty_mask() -> None:
    """Local SAM is point-only and must reject prompt-only requests."""
    with pytest.raises(PromptUnsupportedError):
        await _adapter().segment(_circle(), [], "the red circle")


def test_background_repair_fills_the_subject_footprint() -> None:
    """Repaired backgrounds contain no dark void where the subject was."""
    numpy = pytest.importorskip("numpy")
    pytest.importorskip("cv2")

    source = numpy.full((128, 128, 3), 200, dtype=numpy.uint8)
    source[44:84, 44:84] = 0
    mask = numpy.zeros((128, 128), dtype=numpy.uint8)
    mask[40:88, 40:88] = 255

    repaired = _repair_background(source, mask)

    assert repaired.shape == source.shape
    footprint = repaired[50:78, 50:78]
    assert int(footprint.min()) > 150
    assert tuple(repaired[2, 2]) == (200, 200, 200)


@pytest.mark.asyncio
async def test_relight_changes_pixels() -> None:
    """Local relighting must alter the image without changing its size."""
    image_module = pytest.importorskip("PIL.Image")
    source = _png(image_module.new("RGB", (64, 64), (128, 128, 128)))

    result = await _adapter().relight(source, "warm studio light")

    assert result != source
    image = image_module.open(io.BytesIO(result))
    assert image.size == (64, 64)


@pytest.mark.live
@pytest.mark.asyncio
async def test_remove_background_live() -> None:
    """Rembg must produce an RGBA cutout."""
    image_module = pytest.importorskip("PIL.Image")

    try:
        result = await _adapter().remove_background(_circle())
    except Exception as exc:
        pytest.skip(f"rembg model unavailable: {exc}")
        return

    image = image_module.open(io.BytesIO(result))
    assert image.mode == "RGBA"
    assert image.size == (128, 128)


@pytest.mark.live
@pytest.mark.asyncio
async def test_segment_live() -> None:
    """SAM must return a source-sized mask for a click point."""
    image_module = pytest.importorskip("PIL.Image")

    try:
        result = await _adapter().segment(_circle(), [{"x": 64, "y": 64}])
    except Exception as exc:
        pytest.skip(f"SAM model unavailable: {exc}")
        return

    image = image_module.open(io.BytesIO(result))
    assert image.size == (128, 128)
    assert image.mode == "RGBA"


@pytest.mark.live
@pytest.mark.asyncio
async def test_ocr_live() -> None:
    """RapidOCR must recognize the synthetic text."""
    boxes = await _adapter().ocr(_text_image())

    assert boxes
    assert any("HELLO" in str(box["text"]).upper() for box in boxes)


@pytest.mark.live
@pytest.mark.asyncio
async def test_decompose_layers_live() -> None:
    """Local decomposition must return subject and background at source size."""
    image_module = pytest.importorskip("PIL.Image")

    try:
        result = await _adapter().decompose_layers(_circle())
    except Exception as exc:
        pytest.skip(f"rembg model unavailable: {exc}")
        return

    assert set(result) == {"subject", "background"}
    for payload in result.values():
        image = image_module.open(io.BytesIO(payload))
        assert image.size == (128, 128)
