"""Tests for mask normalization and selection-presence helpers."""

from __future__ import annotations

import math
import time

import numpy as np
import pyvips

from app.services import image_svc, render_svc
from app.services.image_svc import (
    alpha_mask_png,
    compute_blurhash,
    configure_pyvips_runtime,
    get_media_executor,
    mask_has_selection,
    normalize_mask_bytes,
    shutdown_media_executor,
)


def _alpha_mask(width: int, height: int, box: tuple[int, int, int, int]) -> bytes:
    """Build a white-RGB mask whose alpha selects one rectangle.

    Args:
        width: Mask width.
        height: Mask height.
        box: Selected rectangle as left, top, right, bottom.

    Returns:
        RGBA PNG bytes.
    """
    left, top, right, bottom = box
    alpha = pyvips.Image.black(width, height).cast("uchar")
    alpha = alpha.draw_rect([255], left, top, right - left, bottom - top, fill=True)
    rgb = pyvips.Image.black(width, height).new_from_image([255, 255, 255])
    return bytes(rgb.bandjoin(alpha).write_to_buffer(".png"))


def _gray_mask(width: int, height: int, value: int) -> bytes:
    """Build a single-band PNG mask.

    Args:
        width: Mask width.
        height: Mask height.
        value: Fill value.

    Returns:
        Single-band PNG bytes.
    """
    mask = pyvips.Image.black(width, height).new_from_image([value]).cast("uchar")
    return bytes(mask.write_to_buffer(".png"))


def _alpha_at(data: bytes, x: int, y: int) -> int:
    """Read the alpha value of a normalized mask pixel.

    Args:
        data: PNG mask bytes.
        x: Pixel x coordinate.
        y: Pixel y coordinate.

    Returns:
        Alpha byte value.
    """
    image = pyvips.Image.new_from_buffer(data, "")
    return int(image.extract_band(image.bands - 1).getpoint(x, y)[0])


def test_alpha_mask_is_read_through_its_alpha_channel() -> None:
    """White-RGB masks select only where alpha is non-zero."""
    mask = _alpha_mask(40, 40, (10, 10, 30, 30))

    assert mask_has_selection(mask) is True
    plane = alpha_mask_png(mask, 40, 40)
    assert _alpha_at(plane, 20, 20) == 255
    assert _alpha_at(plane, 2, 2) == 0

    normalized = normalize_mask_bytes(mask, 40, 40)
    assert _alpha_at(normalized, 20, 20) == 255
    assert _alpha_at(normalized, 2, 2) == 0


def test_rgb_mask_falls_back_to_its_first_band() -> None:
    """A mask without alpha uses its grayscale band as selection weight."""
    mask = _gray_mask(16, 16, 200)

    assert mask_has_selection(mask) is True
    assert _alpha_at(alpha_mask_png(mask, 16, 16), 8, 8) == 200


def test_empty_alpha_mask_reports_no_selection() -> None:
    """An all-zero alpha mask selects nothing."""
    mask = _alpha_mask(16, 16, (0, 0, 0, 0))

    assert mask_has_selection(mask) is False


def test_configure_pyvips_runtime_and_bounded_media_executor() -> None:
    """Pyvips runtime caps and bounded media executor are idempotent and wired."""
    configure_pyvips_runtime()
    configure_pyvips_runtime()
    assert render_svc.configure_pyvips_runtime is configure_pyvips_runtime
    assert pyvips.cache_get_max() == 50
    assert pyvips.cache_get_max_mem() == 128 * 1024 * 1024
    assert pyvips.cache_get_max_files() == 20
    concurrency_get = getattr(pyvips, "concurrency_get", None)
    if callable(concurrency_get):
        assert concurrency_get() == 2

    shutdown_media_executor()
    ex1 = get_media_executor(max_workers=2)
    ex2 = get_media_executor(max_workers=4)
    assert ex1 is ex2
    assert ex1.submit(lambda: 42).result(timeout=5) == 42
    shutdown_media_executor()


def _reference_blurhash(
    rgb_bytes: bytes,
    width: int,
    height: int,
    x_comp: int = 4,
    y_comp: int = 3,
) -> str:
    """Scalar reference BlurHash implementation for exact numerical verification.

    Args:
        rgb_bytes: Tightly packed RGB uchar bytes.
        width: Image width.
        height: Image height.
        x_comp: Horizontal components.
        y_comp: Vertical components.

    Returns:
        Reference BlurHash string.
    """
    factors: list[tuple[float, float, float]] = []
    for y in range(y_comp):
        for x in range(x_comp):
            norm = 2.0 if (x != 0 or y != 0) else 1.0
            r_acc = g_acc = b_acc = 0.0
            for py in range(height):
                for px in range(width):
                    idx = (py * width + px) * 3
                    r_lin = image_svc._srgb_to_linear(rgb_bytes[idx] / 255.0)
                    g_lin = image_svc._srgb_to_linear(rgb_bytes[idx + 1] / 255.0)
                    b_lin = image_svc._srgb_to_linear(rgb_bytes[idx + 2] / 255.0)
                    basis = math.cos(math.pi * x * px / width) * math.cos(
                        math.pi * y * py / height
                    )
                    r_acc += r_lin * basis
                    g_acc += g_lin * basis
                    b_acc += b_lin * basis
            scale = norm / (width * height)
            factors.append((r_acc * scale, g_acc * scale, b_acc * scale))

    dc, ac = factors[0], factors[1:]
    size_flag = (x_comp - 1) + (y_comp - 1) * 9
    chars = [image_svc._encode_base83(size_flag, 1)]
    max_ac = max(max(abs(f[0]), abs(f[1]), abs(f[2])) for f in ac) if ac else 0.0
    if max_ac > 0.0:
        q_max = int(max(0, min(82, math.floor(max_ac * 166.0 - 0.5))))
        actual_max = (q_max + 1) / 166.0
        chars.append(image_svc._encode_base83(q_max, 1))
    else:
        actual_max = 1.0
        chars.append(image_svc._encode_base83(0, 1))

    r_dc = int(
        max(0, min(255, math.floor(image_svc._linear_to_srgb(dc[0]) * 255.0 + 0.5)))
    )
    g_dc = int(
        max(0, min(255, math.floor(image_svc._linear_to_srgb(dc[1]) * 255.0 + 0.5)))
    )
    b_dc = int(
        max(0, min(255, math.floor(image_svc._linear_to_srgb(dc[2]) * 255.0 + 0.5)))
    )
    chars.append(image_svc._encode_base83((r_dc << 16) + (g_dc << 8) + b_dc, 4))
    for f in ac:
        r_q = int(
            max(
                0,
                min(
                    18,
                    math.floor(image_svc._sign_pow(f[0] / actual_max, 0.5) * 9.0 + 9.5),
                ),
            )
        )
        g_q = int(
            max(
                0,
                min(
                    18,
                    math.floor(image_svc._sign_pow(f[1] / actual_max, 0.5) * 9.0 + 9.5),
                ),
            )
        )
        b_q = int(
            max(
                0,
                min(
                    18,
                    math.floor(image_svc._sign_pow(f[2] / actual_max, 0.5) * 9.0 + 9.5),
                ),
            )
        )
        chars.append(image_svc._encode_base83(r_q * 19 * 19 + g_q * 19 + b_q, 2))
    return "".join(chars)


def test_vectorized_blurhash_matches_reference_and_under_1ms() -> None:
    """Vectorized BlurHash matches scalar reference exactly and runs < 1ms on 32x32."""
    rng = np.random.default_rng(42)
    arr = rng.integers(0, 256, size=(32, 32, 3), dtype=np.uint8)
    img = pyvips.Image.new_from_memory(arr.tobytes(), 32, 32, 3, "uchar")

    expected = _reference_blurhash(arr.tobytes(), 32, 32)
    actual = compute_blurhash(img)
    assert actual == expected

    # Warm up cache and measure median per-call latency over 50 iterations
    iterations = 50
    start = time.perf_counter()
    for _ in range(iterations):
        assert compute_blurhash(img) == expected
    avg_ms = (time.perf_counter() - start) * 1000.0 / iterations
    assert avg_ms < 1.0, f"Expected < 1.0ms per 32x32 BlurHash, got {avg_ms:.3f}ms"
