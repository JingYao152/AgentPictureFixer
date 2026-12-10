"""Tests for deterministic local upscaling."""

from __future__ import annotations

import io

import pytest
import pyvips

from app.providers.local_cv_adapter import LocalCVAdapter, _upscale_sync

Image = pytest.importorskip("PIL.Image")


def _rgba_png(width: int, height: int) -> bytes:
    """Build an 8-bit RGBA PNG with a partially transparent center.

    Args:
        width: Image width.
        height: Image height.

    Returns:
        PNG bytes.
    """
    image = Image.new("RGBA", (width, height), (200, 40, 40, 255))
    image.putpixel((width // 2, height // 2), (200, 40, 40, 128))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _rgba_16bit_png(width: int, height: int) -> bytes:
    """Build a 16-bit RGBA PNG.

    Args:
        width: Image width.
        height: Image height.

    Returns:
        PNG bytes.
    """
    image = pyvips.Image.black(width, height, bands=4).cast("ushort") + 1000
    return bytes(image.pngsave_buffer(bitdepth=16))


def test_local_upscale_doubles_size_and_keeps_alpha() -> None:
    """8-bit RGBA input must keep four bands at the doubled size."""
    result = _upscale_sync(_rgba_png(20, 10), 2.0)
    image = pyvips.Image.new_from_buffer(result, "")

    assert (image.width, image.height) == (40, 20)
    assert image.bands == 4
    assert image.format == "uchar"


def test_local_upscale_preserves_16_bit_depth() -> None:
    """16-bit input must remain 16-bit after resampling."""
    result = _upscale_sync(_rgba_16bit_png(8, 6), 2.0)
    image = pyvips.Image.new_from_buffer(result, "")

    assert (image.width, image.height) == (16, 12)
    assert image.bands == 4
    assert image.format == "ushort"


@pytest.mark.asyncio
async def test_local_upscale_runs_without_cv_models() -> None:
    """The adapter upscales with pyvips alone, needing no CV model."""
    adapter = LocalCVAdapter(
        "local-cv",
        "http://127.0.0.1",
        "rembg",
        tasks=frozenset(),
    )
    result = await adapter.upscale(_rgba_png(10, 10), 3.0)
    image = pyvips.Image.new_from_buffer(result, "")

    assert (image.width, image.height) == (30, 30)
