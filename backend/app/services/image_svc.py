"""Image processing service utilizing pyvips for metadata and BlurHash extraction."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import math
import os
import threading
from typing import TYPE_CHECKING, NamedTuple, cast

import numpy as np
import pyvips

if TYPE_CHECKING:
    from numpy.typing import NDArray

_BASE83_CHARACTERS = (
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "abcdefghijklmnopqrstuvwxyz"
    "#$%*+,-.:;=?@[]^_{|}~"
)

_PYVIPS_LOCK = threading.Lock()
_PYVIPS_CONFIGURED = False
_MEDIA_EXECUTOR_LOCK = threading.Lock()
_MEDIA_EXECUTOR: ThreadPoolExecutor | None = None

_PYVIPS_CACHE_MAX_OPS = 50
_PYVIPS_CACHE_MAX_MEM_BYTES = 128 * 1024 * 1024
_PYVIPS_CACHE_MAX_FILES = 20
_PYVIPS_CONCURRENCY = 2


def configure_pyvips_runtime(
    *,
    cache_max_ops: int = _PYVIPS_CACHE_MAX_OPS,
    cache_max_mem_bytes: int = _PYVIPS_CACHE_MAX_MEM_BYTES,
    cache_max_files: int = _PYVIPS_CACHE_MAX_FILES,
    concurrency: int = _PYVIPS_CONCURRENCY,
) -> None:
    """Configure bounded libvips cache and thread concurrency once per process.

    Args:
        cache_max_ops: Maximum cached libvips operations.
        cache_max_mem_bytes: Maximum libvips cache memory in bytes.
        cache_max_files: Maximum cached open files in libvips.
        concurrency: Maximum worker threads per libvips evaluation.
    """
    global _PYVIPS_CONFIGURED
    if _PYVIPS_CONFIGURED:
        return
    with _PYVIPS_LOCK:
        if _PYVIPS_CONFIGURED:
            return
        pyvips.cache_set_max(cache_max_ops)
        pyvips.cache_set_max_mem(cache_max_mem_bytes)
        pyvips.cache_set_max_files(cache_max_files)
        concurrency_set = getattr(pyvips, "concurrency_set", None)
        if callable(concurrency_set):
            concurrency_set(concurrency)
        _PYVIPS_CONFIGURED = True


def get_media_executor(max_workers: int | None = None) -> ThreadPoolExecutor:
    """Return the process-wide bounded ThreadPoolExecutor for media tasks.

    Args:
        max_workers: Optional worker thread cap used on initial creation.

    Returns:
        Bounded ThreadPoolExecutor instance.
    """
    global _MEDIA_EXECUTOR
    if _MEDIA_EXECUTOR is not None:
        return _MEDIA_EXECUTOR
    with _MEDIA_EXECUTOR_LOCK:
        if _MEDIA_EXECUTOR is None:
            resolved = (
                max(1, max_workers)
                if max_workers is not None
                else min(4, max(2, os.cpu_count() or 2))
            )
            _MEDIA_EXECUTOR = ThreadPoolExecutor(
                max_workers=resolved,
                thread_name_prefix="media-vips",
            )
        return _MEDIA_EXECUTOR


def shutdown_media_executor(*, wait: bool = True) -> None:
    """Shut down and clear the process-wide media ThreadPoolExecutor.

    Args:
        wait: Whether to block until pending tasks complete.
    """
    global _MEDIA_EXECUTOR
    with _MEDIA_EXECUTOR_LOCK:
        executor = _MEDIA_EXECUTOR
        _MEDIA_EXECUTOR = None
    if executor is not None:
        executor.shutdown(wait=wait)


class ImageMetadata(NamedTuple):
    """Extracted dimensional and color metadata of an image."""

    width: int
    height: int
    has_alpha: bool
    format_name: str


def _encode_base83(value: int, length: int) -> str:
    """Encode an integer into a base83 string of fixed length.

    Args:
        value: Non-negative integer value.
        length: Required character length.

    Returns:
        Base83 encoded string.
    """
    result: list[str] = []
    for i in range(1, length + 1):
        digit = (value // (83 ** (length - i))) % 83
        result.append(_BASE83_CHARACTERS[digit])
    return "".join(result)


def _srgb_to_linear(value: float) -> float:
    """Convert sRGB float component [0..1] to linear light.

    Args:
        value: sRGB normalized float.

    Returns:
        Linear float value.
    """
    v = max(0.0, min(1.0, value))
    if v <= 0.04045:
        return v / 12.92
    return math.pow((v + 0.055) / 1.055, 2.4)


def _linear_to_srgb(value: float) -> float:
    """Convert linear float value to sRGB [0..1].

    Args:
        value: Linear light float.

    Returns:
        sRGB normalized float.
    """
    v = max(0.0, min(1.0, value))
    if v <= 0.0031308:
        return v * 12.92
    return 1.055 * math.pow(v, 1.0 / 2.4) - 0.055


def _sign_pow(val: float, exp: float) -> float:
    """Signed power helper function.

    Args:
        val: Input float.
        exp: Exponent.

    Returns:
        Signed powered float.
    """
    return math.copysign(math.pow(abs(val), exp), val)


_SRGB_TO_LINEAR_LUT: NDArray[np.float64] = np.array(
    [_srgb_to_linear(i / 255.0) for i in range(256)],
    dtype=np.float64,
)


@lru_cache(maxsize=32)
def _cosine_basis(
    width: int,
    height: int,
    x_comp: int,
    y_comp: int,
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Build and cache 1-D cosine basis matrices for BlurHash DCT projection.

    Args:
        width: Thumbnail width in pixels.
        height: Thumbnail height in pixels.
        x_comp: Horizontal component count.
        y_comp: Vertical component count.

    Returns:
        Tuple of ``(cos_x, cos_y)`` float64 arrays with shapes
        ``(x_comp, width)`` and ``(y_comp, height)``.
    """
    cos_x = np.cos(
        np.pi
        * np.outer(
            np.arange(x_comp, dtype=np.float64),
            np.arange(width, dtype=np.float64),
        )
        / width
    )
    cos_y = np.cos(
        np.pi
        * np.outer(
            np.arange(y_comp, dtype=np.float64),
            np.arange(height, dtype=np.float64),
        )
        / height
    )
    return cos_x, cos_y


def compute_blurhash(image: pyvips.Image, x_comp: int = 4, y_comp: int = 3) -> str:
    """Compute a compact BlurHash placeholder string from a pyvips Image.

    Uses a precomputed 256-entry sRGB-to-linear LUT, cached NumPy cosine basis
    matrices, and ``np.einsum`` tensor contraction for sub-millisecond encoding.

    Args:
        image: Source pyvips Image.
        x_comp: Number of horizontal components (1-9).
        y_comp: Number of vertical components (1-9).

    Returns:
        Compact standard BlurHash string.
    """
    configure_pyvips_runtime()
    thumb = image.thumbnail_image(32, height=32, size=pyvips.enums.Size.FORCE)
    if thumb.hasalpha():
        thumb = thumb.flatten(background=[255, 255, 255])
    if thumb.bands > 3:
        thumb = thumb.extract_band(0, n=3)
    elif thumb.bands == 1:
        thumb = thumb.bandjoin([thumb, thumb])
    if thumb.format != "uchar":
        thumb = thumb.cast("uchar")

    width: int = thumb.width
    height: int = thumb.height
    pixels = np.frombuffer(thumb.write_to_memory(), dtype=np.uint8).reshape(
        (height, width, 3)
    )
    linear = _SRGB_TO_LINEAR_LUT[pixels]
    cos_x, cos_y = _cosine_basis(width, height, x_comp, y_comp)

    factors_arr = np.einsum("jh,iw,hwc->jic", cos_y, cos_x, linear, optimize=True)
    factors_arr *= 2.0 / (width * height)
    factors_arr[0, 0, :] *= 0.5
    flat_factors = factors_arr.reshape((-1, 3))

    dc = flat_factors[0]
    ac = flat_factors[1:]

    size_flag = (x_comp - 1) + (y_comp - 1) * 9
    hash_chars = [_encode_base83(size_flag, 1)]

    max_ac = float(np.max(np.abs(ac))) if len(ac) > 0 else 0.0
    if max_ac > 0.0:
        quant_max_ac = int(max(0, min(82, math.floor(max_ac * 166.0 - 0.5))))
        actual_max_ac = (quant_max_ac + 1) / 166.0
        hash_chars.append(_encode_base83(quant_max_ac, 1))
    else:
        actual_max_ac = 1.0
        hash_chars.append(_encode_base83(0, 1))

    r_dc = int(
        max(0, min(255, math.floor(_linear_to_srgb(float(dc[0])) * 255.0 + 0.5)))
    )
    g_dc = int(
        max(0, min(255, math.floor(_linear_to_srgb(float(dc[1])) * 255.0 + 0.5)))
    )
    b_dc = int(
        max(0, min(255, math.floor(_linear_to_srgb(float(dc[2])) * 255.0 + 0.5)))
    )
    dc_value = (r_dc << 16) + (g_dc << 8) + b_dc
    hash_chars.append(_encode_base83(dc_value, 4))

    for f in ac:
        r_q = int(
            max(
                0,
                min(
                    18,
                    math.floor(_sign_pow(float(f[0]) / actual_max_ac, 0.5) * 9.0 + 9.5),
                ),
            )
        )
        g_q = int(
            max(
                0,
                min(
                    18,
                    math.floor(_sign_pow(float(f[1]) / actual_max_ac, 0.5) * 9.0 + 9.5),
                ),
            )
        )
        b_q = int(
            max(
                0,
                min(
                    18,
                    math.floor(_sign_pow(float(f[2]) / actual_max_ac, 0.5) * 9.0 + 9.5),
                ),
            )
        )
        hash_chars.append(_encode_base83(r_q * 19 * 19 + g_q * 19 + b_q, 2))

    return "".join(hash_chars)


def alpha_mask_plane(mask_data: bytes, width: int, height: int) -> pyvips.Image:
    """Read a mask through its alpha channel at the requested size.

    White-RGB masks carry the selection in alpha; masks without alpha carry it
    in their first band. Every mask consumer must go through this helper so an
    empty selection can never be mistaken for the whole image.

    Args:
        mask_data: Raw mask bytes from a provider or the browser.
        width: Required output width.
        height: Required output height.

    Returns:
        Single-band 8-bit image whose value is the selection weight.
    """
    configure_pyvips_runtime()
    mask = pyvips.Image.new_from_buffer(mask_data, "")
    if mask.width != width or mask.height != height:
        mask = mask.thumbnail_image(width, height=height, size=pyvips.enums.Size.FORCE)
    alpha = (
        mask.extract_band(mask.bands - 1) if mask.hasalpha() else mask.extract_band(0)
    )
    if alpha.format != "uchar":
        alpha = alpha.cast("uchar")
    return alpha


def alpha_mask_png(mask_data: bytes, width: int, height: int) -> bytes:
    """Encode a mask's alpha plane as an 8-bit PNG at the requested size.

    Args:
        mask_data: Raw mask bytes from a provider or the browser.
        width: Required output width.
        height: Required output height.

    Returns:
        Single-band PNG bytes carrying the selection weight.
    """
    return bytes(alpha_mask_plane(mask_data, width, height).write_to_buffer(".png"))


def mask_has_selection(mask_data: bytes) -> bool:
    """Return whether a mask selects at least one pixel.

    Args:
        mask_data: Raw mask bytes.

    Returns:
        True when any pixel has non-zero selection weight.
    """
    configure_pyvips_runtime()
    mask = pyvips.Image.new_from_buffer(mask_data, "")
    alpha = (
        mask.extract_band(mask.bands - 1) if mask.hasalpha() else mask.extract_band(0)
    )
    if alpha.format != "uchar":
        alpha = alpha.cast("uchar")
    return cast("float", alpha.max()) > 0


def normalize_mask_bytes(mask_data: bytes, width: int, height: int) -> bytes:
    """Normalize any mask to an 8-bit alpha PNG at the requested size.

    Args:
        mask_data: Raw mask bytes from a provider or the browser.
        width: Required output width.
        height: Required output height.

    Returns:
        RGBA PNG bytes whose alpha channel carries the mask.
    """
    alpha = alpha_mask_plane(mask_data, width, height).cast("uchar")
    rgb = (
        pyvips.Image.black(width, height)
        .new_from_image([255, 255, 255])
        .copy(interpretation="srgb")
        .cast("uchar")
    )
    rgba = rgb.bandjoin(alpha).copy(interpretation="srgb")
    return bytes(rgba.write_to_buffer(".png"))


def inspect_image_bytes(data: bytes) -> tuple[ImageMetadata, str]:
    """Inspect raw image bytes using pyvips, extract metadata and compute BlurHash.

    Args:
        data: Raw image file bytes (PNG, JPEG, WebP).

    Returns:
        A tuple of (ImageMetadata, blurhash_string).
    """
    configure_pyvips_runtime()
    image = pyvips.Image.new_from_buffer(data, "")
    fmt = image.get("vips-loader") if image.get_typeof("vips-loader") != 0 else "image"
    meta = ImageMetadata(
        width=image.width,
        height=image.height,
        has_alpha=image.hasalpha(),
        format_name=str(fmt),
    )
    b_hash = compute_blurhash(image)
    return meta, b_hash
