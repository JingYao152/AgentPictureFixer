"""Canvas thumbnail rendering, selection overlay, and pyvips image diagnostics."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import math
from typing import TYPE_CHECKING, Any, cast

import pyvips
from sqlalchemy import select

from app.models.asset import Asset
from app.models.revision import Revision
from app.models.session import EditSession
from app.schemas.layer_doc import LayerDocument, LayerNode
from app.schemas.vision_observe import (
    CanvasObservation,
    ImageDiagnostics,
    TextLayoutIssue,
)
from app.services import queue_svc, render_svc
from app.services.render_svc import render_document
from app.services.selection_svc import SelectionService, SelectionState
from app.services.storage_svc import StorageService

if TYPE_CHECKING:
    from collections.abc import Awaitable
    import uuid

    import redis.asyncio as aioredis
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

_MAX_THUMB_EDGE = 768.0
_THUMB_JPEG_QUALITY = 80
_THUMB_CACHE_TTL_SECONDS = 1800
_STORAGE_READ_CONCURRENCY = 8
_HIGHLIGHT_CLIP_THRESHOLD = 0.98
_SHADOW_CLIP_THRESHOLD = 0.02
_MIN_TEXT_CONTRAST_RATIO = 2.5
_LAPLACIAN_KERNEL = pyvips.Image.new_from_array([[0, 1, 0], [1, -4, 1], [0, 1, 0]])


def _clamp01(value: float) -> float:
    """Clamp a float value into the closed [0.0, 1.0] interval.

    Args:
        value: Input float value.

    Returns:
        Clamped float in [0.0, 1.0].
    """
    return max(0.0, min(1.0, value))


def _clamp_pct(value: float) -> float:
    """Clamp a percentage value into the closed [0.0, 100.0] interval.

    Args:
        value: Input percentage value.

    Returns:
        Clamped percentage in [0.0, 100.0].
    """
    return max(0.0, min(100.0, value))


def _srgb_to_linear(channel: float) -> float:
    """Convert a normalized sRGB channel in [0, 1] to linear light.

    Args:
        channel: Normalized sRGB component.

    Returns:
        Linearized component value.
    """
    c = _clamp01(channel)
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def _wcag_luminance(red: float, green: float, blue: float) -> float:
    """Compute WCAG 2.x relative luminance from normalized sRGB components.

    Args:
        red: Normalized red channel in [0, 1].
        green: Normalized green channel in [0, 1].
        blue: Normalized blue channel in [0, 1].

    Returns:
        Relative luminance in [0, 1].
    """
    return (
        0.2126 * _srgb_to_linear(red)
        + 0.7152 * _srgb_to_linear(green)
        + 0.0722 * _srgb_to_linear(blue)
    )


def _get_cache_redis_client() -> aioredis.Redis:
    """Resolve the Cache Redis client for thumbnail/diagnostics caching.

    Returns:
        Async Cache Redis client instance.
    """
    return queue_svc.get_cache_redis_client()


def _thumb_cache_key(revision_id: uuid.UUID, mask_asset_id: uuid.UUID | None) -> str:
    """Build the Redis cache key for a revision observation thumbnail.

    Args:
        revision_id: Target revision UUID.
        mask_asset_id: Active selection mask UUID, or None.

    Returns:
        Namespaced Redis cache key.
    """
    return f"vision_thumb:{revision_id}:{mask_asset_id or 'none'}"


def _prepare_scaled_document(
    document: LayerDocument,
    asset_bytes: dict[uuid.UUID, bytes],
    thumb_scale: float,
) -> tuple[LayerDocument, dict[uuid.UUID, bytes]]:
    """Pre-downsample raster assets and scale document geometry by `thumb_scale`.

    Args:
        document: Source layer document.
        asset_bytes: Raw raster asset bytes keyed by asset UUID.
        thumb_scale: Uniform scale factor in (0, 1].

    Returns:
        Tuple of scaled LayerDocument and pre-downsampled asset bytes.
    """
    if thumb_scale >= 1.0:
        return document, asset_bytes

    thumb_w = max(1, min(768, round(document.canvas_width * thumb_scale)))
    thumb_h = max(1, min(768, round(document.canvas_height * thumb_scale)))

    scaled_assets: dict[uuid.UUID, bytes] = {}
    asset_scales: dict[uuid.UUID, tuple[float, float]] = {}

    for layer in document.layers:
        if not layer.visible or layer.kind != "raster" or layer.asset_id is None:
            continue
        asset_id = layer.asset_id
        if asset_id in scaled_assets or asset_id not in asset_bytes:
            continue
        raw = asset_bytes[asset_id]
        header = pyvips.Image.new_from_buffer(raw, "")
        orig_w = max(1, header.width)
        orig_h = max(1, header.height)
        target_w = max(1, round(orig_w * thumb_scale))
        target_h = max(1, round(orig_h * thumb_scale))
        if target_w < orig_w or target_h < orig_h:
            try:
                downsampled = pyvips.Image.thumbnail_buffer(
                    raw,
                    target_w,
                    height=target_h,
                    size=pyvips.enums.Size.FORCE,
                    no_rotate=True,
                )
            except pyvips.Error:
                downsampled = header.resize(target_w / orig_w, vscale=target_h / orig_h)
            scaled_assets[asset_id] = bytes(
                downsampled.write_to_buffer(".png[compression=1]")
            )
            asset_scales[asset_id] = (
                downsampled.width / orig_w,
                downsampled.height / orig_h,
            )
        else:
            scaled_assets[asset_id] = raw
            asset_scales[asset_id] = (1.0, 1.0)

    scaled_layers: list[LayerNode] = []
    for layer in document.layers:
        if not layer.visible:
            scaled_layers.append(layer)
            continue

        transform = layer.transform
        if layer.kind == "text":
            scaled_font_size = max(1, round(layer.font_size * thumb_scale))
            font_ratio = (layer.font_size * thumb_scale) / scaled_font_size
            new_crop = (
                transform.crop.model_copy(
                    update={
                        "x": max(0.0, transform.crop.x * thumb_scale),
                        "y": max(0.0, transform.crop.y * thumb_scale),
                        "width": max(1e-3, transform.crop.width * thumb_scale),
                        "height": max(1e-3, transform.crop.height * thumb_scale),
                    }
                )
                if transform.crop is not None
                else None
            )
            new_transform = transform.model_copy(
                update={
                    "x": transform.x * thumb_scale,
                    "y": transform.y * thumb_scale,
                    "scale_x": min(20.0, max(0.011, transform.scale_x * font_ratio)),
                    "scale_y": min(20.0, max(0.011, transform.scale_y * font_ratio)),
                    "crop": new_crop,
                }
            )
            scaled_layers.append(
                layer.model_copy(
                    update={
                        "font_size": scaled_font_size,
                        "transform": new_transform,
                    }
                )
            )
            continue

        sx_asset, sy_asset = (
            asset_scales.get(layer.asset_id, (thumb_scale, thumb_scale))
            if layer.asset_id is not None
            else (thumb_scale, thumb_scale)
        )
        new_crop = (
            transform.crop.model_copy(
                update={
                    "x": max(0.0, transform.crop.x * sx_asset),
                    "y": max(0.0, transform.crop.y * sy_asset),
                    "width": max(1e-3, transform.crop.width * sx_asset),
                    "height": max(1e-3, transform.crop.height * sy_asset),
                }
            )
            if transform.crop is not None
            else None
        )
        new_transform = transform.model_copy(
            update={
                "x": transform.x * thumb_scale,
                "y": transform.y * thumb_scale,
                "scale_x": min(
                    20.0, max(0.011, transform.scale_x * (thumb_scale / sx_asset))
                ),
                "scale_y": min(
                    20.0, max(0.011, transform.scale_y * (thumb_scale / sy_asset))
                ),
                "crop": new_crop,
            }
        )
        scaled_layers.append(layer.model_copy(update={"transform": new_transform}))

    scaled_doc = document.model_copy(
        update={
            "canvas_width": thumb_w,
            "canvas_height": thumb_h,
            "layers": scaled_layers,
        }
    )
    return scaled_doc, scaled_assets


def _apply_selection_overlay(jpeg_bytes: bytes, mask_bytes: bytes) -> bytes:
    """Composite a magenta selection fill and 2px white outline onto a JPEG.

    Args:
        jpeg_bytes: Clean rendered thumbnail JPEG bytes.
        mask_bytes: Raw selection mask image bytes.

    Returns:
        JPEG bytes with the selection highlight and border composited.
    """
    img = pyvips.Image.new_from_buffer(jpeg_bytes, "")
    width, height = img.width, img.height
    if img.bands == 1:
        img = img.bandjoin([img, img])
    elif img.bands > 3:
        img = img.extract_band(0, n=3)

    mask = pyvips.Image.new_from_buffer(mask_bytes, "")
    if mask.width != width or mask.height != height:
        mask = mask.thumbnail_image(width, height=height, size=pyvips.enums.Size.FORCE)
    alpha = (
        mask.extract_band(mask.bands - 1) if mask.hasalpha() else mask.extract_band(0)
    )
    denom = 65535.0 if alpha.format == "ushort" else 255.0
    alpha_f = alpha.cast("float") / denom
    alpha_f = (alpha_f > 1.0).ifthenelse(1.0, (alpha_f < 0.0).ifthenelse(0.0, alpha_f))

    base_f = img.cast("float")
    magenta = pyvips.Image.black(width, height).new_from_image([255.0, 45.0, 85.0])
    fill_alpha = alpha_f * 0.40
    highlighted = base_f * (1.0 - fill_alpha) + magenta * fill_alpha

    binary = (alpha_f > 0.5).ifthenelse(255, 0).cast("uchar")
    dilated = binary.rank(5, 5, 24)
    border = (dilated > 0) & (binary == 0)
    white = pyvips.Image.black(width, height).new_from_image([255.0, 255.0, 255.0])
    final_f = border.ifthenelse(white, highlighted)
    out_img = final_f.cast("uchar").copy(interpretation="srgb")
    return bytes(out_img.write_to_buffer(f".jpeg[Q={_THUMB_JPEG_QUALITY}]"))


def _render_thumbnail_sync(
    document: LayerDocument,
    asset_bytes: dict[uuid.UUID, bytes],
    *,
    mask_bytes: bytes | None = None,
    include_selection: bool = True,
) -> tuple[bytes, bytes, int, int]:
    """Render bounded JPEG thumbnail synchronously with optional selection overlay.

    Args:
        document: Layer document to render.
        asset_bytes: Raw raster asset bytes keyed by asset UUID.
        mask_bytes: Optional active selection mask bytes.
        include_selection: Whether to composite the selection overlay.

    Returns:
        Tuple of `(final_jpeg, clean_jpeg, thumb_width, thumb_height)`.
    """
    max_dim = max(document.canvas_width, document.canvas_height, 1)
    thumb_scale = min(1.0, _MAX_THUMB_EDGE / max_dim)
    scaled_doc, scaled_assets = _prepare_scaled_document(
        document, asset_bytes, thumb_scale
    )
    clean_jpeg = render_document(
        scaled_doc,
        scaled_assets,
        scale=1.0,
        format="jpeg",
        quality=_THUMB_JPEG_QUALITY,
    )
    final_jpeg = clean_jpeg
    if include_selection and mask_bytes is not None:
        try:
            final_jpeg = _apply_selection_overlay(clean_jpeg, mask_bytes)
        except pyvips.Error:
            logger.warning(
                "Failed to apply selection overlay to thumbnail", exc_info=True
            )
            final_jpeg = clean_jpeg
    return final_jpeg, clean_jpeg, scaled_doc.canvas_width, scaled_doc.canvas_height


async def _read_cached_thumbnail(
    redis_client: aioredis.Redis | None,
    revision_id: uuid.UUID | None,
    mask_asset_id: uuid.UUID | None,
) -> CanvasObservation | None:
    """Read a cached thumbnail observation from Redis if present.

    Args:
        redis_client: Active async Redis client, if available.
        revision_id: Target revision UUID.
        mask_asset_id: Effective selection mask UUID, or None.

    Returns:
        Cached CanvasObservation with `cached=True`, or None on miss/error.
    """
    if redis_client is None or revision_id is None:
        return None
    cache_key = _thumb_cache_key(revision_id, mask_asset_id)
    try:
        raw = await cast("Awaitable[str | bytes | None]", redis_client.get(cache_key))
    except Exception:
        logger.debug(
            "Redis thumbnail cache read failed for %s", cache_key, exc_info=True
        )
        return None
    if not raw:
        return None

    raw_str = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
    try:
        payload = json.loads(raw_str)
    except json.JSONDecodeError:
        payload = None

    if isinstance(payload, dict):
        payload_dict = cast("dict[str, Any]", payload)
        b64 = payload_dict.get("thumbnail_b64")
        width = payload_dict.get("width")
        height = payload_dict.get("height")
        raw_diag = payload_dict.get("diagnostics")
        diagnostics: ImageDiagnostics | None = None
        if isinstance(raw_diag, dict):
            try:
                diagnostics = ImageDiagnostics.model_validate(raw_diag)
            except Exception:
                diagnostics = None
        if isinstance(b64, str) and b64:
            return CanvasObservation(
                thumbnail_b64=b64,
                mime_type="image/jpeg",
                width=int(width) if isinstance(width, int) else None,
                height=int(height) if isinstance(height, int) else None,
                diagnostics=diagnostics,
                mask_asset_id=mask_asset_id,
                cached=True,
            )
        return None

    try:
        decoded = base64.b64decode(raw_str)
        header = pyvips.Image.new_from_buffer(decoded, "")
        return CanvasObservation(
            thumbnail_b64=raw_str,
            mime_type="image/jpeg",
            width=header.width,
            height=header.height,
            mask_asset_id=mask_asset_id,
            cached=True,
        )
    except Exception:
        return None


async def _write_cached_thumbnail(
    redis_client: aioredis.Redis | None,
    revision_id: uuid.UUID | None,
    mask_asset_id: uuid.UUID | None,
    thumbnail_b64: str,
    width: int,
    height: int,
    diagnostics: ImageDiagnostics | None = None,
) -> None:
    """Store a rendered thumbnail and optional diagnostics in Redis with bounded TTL.

    Args:
        redis_client: Active async Redis client, if available.
        revision_id: Target revision UUID.
        mask_asset_id: Effective selection mask UUID, or None.
        thumbnail_b64: Base64-encoded JPEG thumbnail.
        width: Thumbnail width in pixels.
        height: Thumbnail height in pixels.
        diagnostics: Optional co-cached deterministic image diagnostics.
    """
    if redis_client is None or revision_id is None:
        return
    cache_key = _thumb_cache_key(revision_id, mask_asset_id)
    record: dict[str, Any] = {
        "thumbnail_b64": thumbnail_b64,
        "width": width,
        "height": height,
    }
    if diagnostics is not None:
        record["diagnostics"] = diagnostics.model_dump(mode="json")
    payload = json.dumps(record)
    try:
        await cast(
            "Awaitable[object]",
            redis_client.set(cache_key, payload, ex=_THUMB_CACHE_TTL_SECONDS),
        )
    except Exception:
        logger.debug(
            "Redis thumbnail cache write failed for %s", cache_key, exc_info=True
        )


async def render_observation_thumbnail(
    document: LayerDocument,
    asset_bytes: dict[uuid.UUID, bytes],
    *,
    revision_id: uuid.UUID | None = None,
    mask_asset_id: uuid.UUID | None = None,
    mask_bytes: bytes | None = None,
    include_selection: bool = True,
    redis_client: aioredis.Redis | None = None,
) -> CanvasObservation | None:
    """Render or fetch a cached <=768px JPEG thumbnail for planner observation.

    Args:
        document: Layer document to render.
        asset_bytes: Raw raster asset bytes keyed by asset UUID.
        revision_id: Optional revision UUID used as part of the Redis cache key.
        mask_asset_id: Optional active selection mask UUID.
        mask_bytes: Optional raw selection mask bytes to overlay.
        include_selection: Whether to overlay the active selection mask.
        redis_client: Optional async Redis client for thumbnail caching.

    Returns:
        CanvasObservation carrying the base64 JPEG thumbnail, or None when the
        document has no layers.
    """
    if not document.layers:
        return None

    effective_mask_id = mask_asset_id if include_selection else None
    can_use_cache = not (
        include_selection and mask_bytes is not None and mask_asset_id is None
    )
    if can_use_cache:
        cached = await _read_cached_thumbnail(
            redis_client, revision_id, effective_mask_id
        )
        if cached is not None:
            return cached

    final_jpeg, _, thumb_w, thumb_h = await asyncio.to_thread(
        _render_thumbnail_sync,
        document,
        asset_bytes,
        mask_bytes=mask_bytes,
        include_selection=include_selection,
    )
    b64 = base64.b64encode(final_jpeg).decode("ascii")
    applied_mask_id = (
        effective_mask_id if (include_selection and mask_bytes is not None) else None
    )

    should_write_cache = can_use_cache and (
        effective_mask_id is None or mask_bytes is not None
    )
    if should_write_cache:
        await _write_cached_thumbnail(
            redis_client,
            revision_id,
            applied_mask_id,
            b64,
            thumb_w,
            thumb_h,
        )

    return CanvasObservation(
        thumbnail_b64=b64,
        mime_type="image/jpeg",
        width=thumb_w,
        height=thumb_h,
        mask_asset_id=applied_mask_id,
        cached=False,
    )


def _to_float_rgb(image: pyvips.Image) -> pyvips.Image:
    """Normalize any pyvips image to a 3-band float RGB image in [0.0, 1.0].

    Args:
        image: Source pyvips image.

    Returns:
        Three-band float RGB image clamped to [0.0, 1.0].
    """
    if image.hasalpha():
        image = image.flatten(background=[255, 255, 255])
    if image.bands == 1:
        image = image.bandjoin([image, image])
    elif image.bands > 3:
        image = image.extract_band(0, n=3)
    denom = 65535.0 if image.format == "ushort" else 255.0
    rgb = image.cast("float") / denom
    rgb = (rgb > 1.0).ifthenelse(1.0, rgb)
    return (rgb < 0.0).ifthenelse(0.0, rgb)


def _parse_rgba_color(value: str) -> tuple[float, float, float, float]:
    """Parse hex (#RGB/#RGBA/#RRGGBB/#RRGGBBAA) or rgb()/rgba() into 0..1 RGBA.

    Args:
        value: CSS color string.

    Returns:
        Normalized `(red, green, blue, alpha)` tuple in [0.0, 1.0].
    """
    raw = value.strip()
    if raw.startswith("#"):
        hex_part = raw[1:]
        try:
            if len(hex_part) in (3, 4):
                r = int(hex_part[0] * 2, 16) / 255.0
                g = int(hex_part[1] * 2, 16) / 255.0
                b = int(hex_part[2] * 2, 16) / 255.0
                a = int(hex_part[3] * 2, 16) / 255.0 if len(hex_part) == 4 else 1.0
                return r, g, b, a
            if len(hex_part) in (6, 8):
                r = int(hex_part[0:2], 16) / 255.0
                g = int(hex_part[2:4], 16) / 255.0
                b = int(hex_part[4:6], 16) / 255.0
                a = int(hex_part[6:8], 16) / 255.0 if len(hex_part) == 8 else 1.0
                return r, g, b, a
        except ValueError:
            return 1.0, 1.0, 1.0, 1.0
    if raw.startswith(("rgb(", "rgba(")) and ")" in raw:
        try:
            parts = [
                part.strip()
                for part in raw[raw.index("(") + 1 : raw.index(")")].split(",")
            ]
            if len(parts) >= 3:
                r = _clamp01(float(parts[0]) / 255.0)
                g = _clamp01(float(parts[1]) / 255.0)
                b = _clamp01(float(parts[2]) / 255.0)
                a = _clamp01(float(parts[3])) if len(parts) >= 4 else 1.0
                return r, g, b, a
        except ValueError:
            return 1.0, 1.0, 1.0, 1.0
    return 1.0, 1.0, 1.0, 1.0


def _check_text_layout_issues(
    document: LayerDocument,
    asset_bytes: dict[uuid.UUID, bytes],
    fallback_rgb: pyvips.Image,
    *,
    has_pre_rendered: bool,
) -> list[TextLayoutIssue]:
    """Detect out-of-bounds and low-contrast issues on visible text layers.

    Args:
        document: Layer document containing text layers.
        asset_bytes: Raw raster asset bytes keyed by asset UUID.
        fallback_rgb: Pre-rendered composite float RGB image used when raster
            assets are unavailable.
        has_pre_rendered: Whether `fallback_rgb` came from caller-supplied bytes.

    Returns:
        List of detected TextLayoutIssue entries.
    """
    text_layers = [
        layer
        for layer in document.layers
        if layer.visible
        and layer.opacity > 0.0
        and layer.kind == "text"
        and layer.text_content
        and layer.text_content.strip()
    ]
    if not text_layers:
        return []

    non_text_layers = [
        layer for layer in document.layers if layer.visible and layer.kind != "text"
    ]
    missing_raster = any(
        layer.kind == "raster"
        and layer.asset_id is not None
        and layer.asset_id not in asset_bytes
        for layer in non_text_layers
    )

    bg_rgb: pyvips.Image | None
    if has_pre_rendered and missing_raster:
        bg_rgb = fallback_rgb
    elif non_text_layers:
        bg_doc = document.model_copy(update={"layers": non_text_layers})
        max_dim = max(document.canvas_width, document.canvas_height, 1)
        thumb_scale = min(1.0, _MAX_THUMB_EDGE / max_dim)
        scaled_bg_doc, scaled_bg_assets = _prepare_scaled_document(
            bg_doc, asset_bytes, thumb_scale
        )
        bg_png = render_document(
            scaled_bg_doc, scaled_bg_assets, scale=1.0, format="png"
        )
        bg_rgb = _to_float_rgb(pyvips.Image.new_from_buffer(bg_png, ""))
    else:
        bg_rgb = None

    issues: list[TextLayoutIssue] = []
    for layer in text_layers:
        try:
            text_img = render_svc._render_text(layer)
        except pyvips.Error:
            continue
        text_img = render_svc._prepare_layer_image(text_img, layer)
        transform = layer.transform
        w_scaled = float(text_img.width) * transform.scale_x
        h_scaled = float(text_img.height) * transform.scale_y
        theta = math.radians(transform.rotation % 360)
        cos_t, sin_t = math.cos(theta), math.sin(theta)
        corners = [
            (
                transform.x + (lx * cos_t - ly * sin_t),
                transform.y + (lx * sin_t + ly * cos_t),
            )
            for lx, ly in (
                (0.0, 0.0),
                (w_scaled, 0.0),
                (0.0, h_scaled),
                (w_scaled, h_scaled),
            )
        ]

        if any(
            cx < 0.0
            or cy < 0.0
            or cx > document.canvas_width
            or cy > document.canvas_height
            for cx, cy in corners
        ):
            issues.append(
                TextLayoutIssue(
                    layer_id=layer.id,
                    layer_name=layer.name,
                    issue_type="out_of_bounds",
                    detail=(
                        f"Text bounds extend outside {document.canvas_width}x"
                        f"{document.canvas_height} canvas"
                    ),
                )
            )

        if layer.opacity <= 0.0:
            continue

        min_x = min(cx for cx, _ in corners)
        max_x = max(cx for cx, _ in corners)
        min_y = min(cy for _, cy in corners)
        max_y = max(cy for _, cy in corners)
        if (
            max_x <= 0.0
            or min_x >= document.canvas_width
            or max_y <= 0.0
            or min_y >= document.canvas_height
        ):
            continue

        if bg_rgb is None:
            r_bg, g_bg, b_bg = 1.0, 1.0, 1.0
        else:
            bg_w, bg_h = bg_rgb.width, bg_rgb.height
            sx_bg = bg_w / max(document.canvas_width, 1)
            sy_bg = bg_h / max(document.canvas_height, 1)
            left = max(0, min(bg_w - 1, math.floor(min_x * sx_bg)))
            top = max(0, min(bg_h - 1, math.floor(min_y * sy_bg)))
            right = max(left + 1, min(bg_w, math.ceil(max_x * sx_bg)))
            bottom = max(top + 1, min(bg_h, math.ceil(max_y * sy_bg)))
            region = bg_rgb.extract_area(left, top, right - left, bottom - top)
            r_bg = _clamp01(float(cast("float", region.extract_band(0).avg())))
            g_bg = _clamp01(float(cast("float", region.extract_band(1).avg())))
            b_bg = _clamp01(float(cast("float", region.extract_band(2).avg())))

        fg_r, fg_g, fg_b, fg_a = _parse_rgba_color(layer.font_color)
        effective_alpha = _clamp01(layer.opacity * fg_a)
        r_fg = _clamp01(r_bg * (1.0 - effective_alpha) + fg_r * effective_alpha)
        g_fg = _clamp01(g_bg * (1.0 - effective_alpha) + fg_g * effective_alpha)
        b_fg = _clamp01(b_bg * (1.0 - effective_alpha) + fg_b * effective_alpha)

        l_fg = _wcag_luminance(r_fg, g_fg, b_fg)
        l_bg = _wcag_luminance(r_bg, g_bg, b_bg)
        ratio = (max(l_fg, l_bg) + 0.05) / (min(l_fg, l_bg) + 0.05)
        if ratio < _MIN_TEXT_CONTRAST_RATIO:
            issues.append(
                TextLayoutIssue(
                    layer_id=layer.id,
                    layer_name=layer.name,
                    issue_type="low_contrast",
                    contrast_ratio=round(ratio, 2),
                    detail=(
                        f"Contrast ratio {ratio:.2f} is below "
                        f"{_MIN_TEXT_CONTRAST_RATIO:.1f}"
                    ),
                )
            )

    return issues


def analyze_image_diagnostics(
    document: LayerDocument,
    asset_bytes: dict[uuid.UUID, bytes],
    *,
    rendered_jpeg_bytes: bytes | None = None,
) -> ImageDiagnostics:
    """Compute deterministic pyvips pixel statistics and text layout diagnostics.

    Args:
        document: Layer document to inspect.
        asset_bytes: Raw raster asset bytes keyed by asset UUID.
        rendered_jpeg_bytes: Optional pre-rendered composite bytes to avoid
            re-rendering the document.

    Returns:
        Populated ImageDiagnostics metrics and detected text layout issues.
    """
    if not document.layers and rendered_jpeg_bytes is None:
        return ImageDiagnostics(
            mean_luma=0.0,
            luma_std=0.0,
            highlight_clip_pct=0.0,
            shadow_clip_pct=0.0,
            channel_means=(0.0, 0.0, 0.0),
            sharpness_score=0.0,
            text_layout_issues=[],
        )

    if rendered_jpeg_bytes is not None:
        composite = pyvips.Image.new_from_buffer(rendered_jpeg_bytes, "")
    else:
        max_dim = max(document.canvas_width, document.canvas_height, 1)
        thumb_scale = min(1.0, _MAX_THUMB_EDGE / max_dim)
        scaled_doc, scaled_assets = _prepare_scaled_document(
            document, asset_bytes, thumb_scale
        )
        png_bytes = render_document(scaled_doc, scaled_assets, scale=1.0, format="png")
        composite = pyvips.Image.new_from_buffer(png_bytes, "")

    rgb = _to_float_rgb(composite)
    red, green, blue = rgb.bandsplit()
    lum = red * 0.2126 + green * 0.7152 + blue * 0.0722

    pixel_count = lum.width * lum.height
    mean_luma = _clamp01(float(cast("float", lum.avg())))
    luma_std = _clamp01(float(cast("float", lum.deviate()))) if pixel_count > 1 else 0.0
    highlight_clip_pct = _clamp_pct(
        float(cast("float", (lum > _HIGHLIGHT_CLIP_THRESHOLD).avg())) / 255.0 * 100.0
    )
    shadow_clip_pct = _clamp_pct(
        float(cast("float", (lum < _SHADOW_CLIP_THRESHOLD).avg())) / 255.0 * 100.0
    )
    channel_means = (
        _clamp01(float(cast("float", red.avg()))),
        _clamp01(float(cast("float", green.avg()))),
        _clamp01(float(cast("float", blue.avg()))),
    )
    if pixel_count > 1:
        lap = lum.conv(_LAPLACIAN_KERNEL, precision="float")
        sharpness_score = max(0.0, float(cast("float", lap.deviate())))
    else:
        sharpness_score = 0.0

    text_issues = _check_text_layout_issues(
        document,
        asset_bytes,
        rgb,
        has_pre_rendered=rendered_jpeg_bytes is not None,
    )

    return ImageDiagnostics(
        mean_luma=mean_luma,
        luma_std=luma_std,
        highlight_clip_pct=highlight_clip_pct,
        shadow_clip_pct=shadow_clip_pct,
        channel_means=channel_means,
        sharpness_score=sharpness_score,
        text_layout_issues=text_issues,
    )


async def _load_asset_bytes_by_id(
    db: AsyncSession,
    asset_ids: set[uuid.UUID],
    owner_id: uuid.UUID | None,
    storage: StorageService,
    *,
    commit_before_io: bool,
) -> dict[uuid.UUID, bytes]:
    """Batch-load asset metadata from DB, release DB transaction, then read storage.

    Args:
        db: Active database session.
        asset_ids: Asset UUIDs to load.
        owner_id: Expected owner user UUID when enforcing session ownership.
        storage: Object storage service.
        commit_before_io: Whether to commit the DB session before storage I/O.

    Returns:
        Mapping from asset UUID to raw file bytes.
    """
    storage_keys: dict[uuid.UUID, str] = {}
    if asset_ids:
        id_list = list(asset_ids)
        assets_list: list[Asset] | None = None
        try:
            stmt = select(Asset).where(Asset.id.in_(id_list))
            result = await db.execute(stmt)
            rows = result.scalars().all()
            if isinstance(rows, list | tuple):
                assets_list = [item for item in rows if isinstance(item, Asset)]
        except Exception:
            assets_list = None

        if assets_list is not None:
            for asset in assets_list:
                if owner_id is not None and asset.user_id != owner_id:
                    continue
                storage_keys[asset.id] = asset.storage_key
        else:
            for asset_id in id_list:
                asset = await db.get(Asset, asset_id)
                if not isinstance(asset, Asset):
                    continue
                if owner_id is not None and asset.user_id != owner_id:
                    continue
                storage_keys[asset_id] = asset.storage_key

    if commit_before_io:
        await db.commit()

    if not storage_keys:
        return {}

    semaphore = asyncio.Semaphore(_STORAGE_READ_CONCURRENCY)

    async def _read_one(
        asset_id: uuid.UUID, storage_key: str
    ) -> tuple[uuid.UUID, bytes | None]:
        async with semaphore:
            try:
                return asset_id, await storage.read_file_bytes(storage_key)
            except (FileNotFoundError, OSError):
                logger.warning("Missing storage asset %s (%s)", asset_id, storage_key)
                return asset_id, None

    pairs = await asyncio.gather(
        *(_read_one(asset_id, key) for asset_id, key in storage_keys.items())
    )
    return {asset_id: data for asset_id, data in pairs if data is not None}


async def observe_canvas(
    db: AsyncSession,
    *,
    session: EditSession | None = None,
    revision_id: uuid.UUID | None = None,
    document: LayerDocument | None = None,
    include_selection: bool = True,
    mask_asset_id: uuid.UUID | None = None,
    redis_client: aioredis.Redis | None = None,
    storage: StorageService | None = None,
    commit_before_render: bool = True,
) -> CanvasObservation:
    """Load canvas assets, render/fetch thumbnail, and compute image diagnostics.

    Args:
        db: Active database session.
        session: Optional owning edit session.
        revision_id: Target revision UUID; defaults to `session.current_revision_id`.
        document: Optional pre-parsed LayerDocument to avoid re-fetching revision.
        include_selection: Whether to inspect and overlay the active selection mask.
        mask_asset_id: Optional explicit selection mask asset UUID.
        redis_client: Optional async Redis client; defaults to shared client.
        storage: Optional StorageService instance.
        commit_before_render: Whether to commit the DB session before storage I/O
            and CPU-heavy rendering.

    Returns:
        CanvasObservation containing thumbnail (when non-empty) and diagnostics.
    """
    target_revision_id = revision_id
    if target_revision_id is None and isinstance(session, EditSession):
        target_revision_id = session.current_revision_id

    resolved_doc = document
    if resolved_doc is None:
        if target_revision_id is None:
            return CanvasObservation()
        revision = await db.get(Revision, target_revision_id)
        if not isinstance(revision, Revision):
            return CanvasObservation()
        resolved_doc = LayerDocument.model_validate(revision.document)

    if not resolved_doc.layers:
        if commit_before_render:
            await db.commit()
        return CanvasObservation(
            diagnostics=analyze_image_diagnostics(resolved_doc, {})
        )

    cache_redis = redis_client or _get_cache_redis_client()
    selection_redis = cache_redis
    active_mask_id: uuid.UUID | None = None
    if include_selection:
        if mask_asset_id is not None:
            active_mask_id = mask_asset_id
        elif isinstance(session, EditSession) and target_revision_id is not None:
            try:
                state = await SelectionService(selection_redis).get(
                    session.id, target_revision_id
                )
                if (
                    isinstance(state, SelectionState)
                    and state.mask_asset_id is not None
                ):
                    active_mask_id = state.mask_asset_id
            except Exception:
                active_mask_id = None

    cached_obs = await _read_cached_thumbnail(
        cache_redis, target_revision_id, active_mask_id
    )
    if cached_obs is not None and cached_obs.diagnostics is not None:
        if commit_before_render:
            await db.commit()
        return cached_obs
    has_visible_text = any(
        layer.visible
        and layer.kind == "text"
        and layer.text_content
        and layer.text_content.strip()
        for layer in resolved_doc.layers
    )

    needed_asset_ids: set[uuid.UUID] = set()
    if cached_obs is None or active_mask_id is not None or has_visible_text:
        needed_asset_ids.update(
            layer.asset_id
            for layer in resolved_doc.layers
            if layer.visible and layer.kind == "raster" and layer.asset_id is not None
        )
    if cached_obs is None and active_mask_id is not None:
        needed_asset_ids.add(active_mask_id)

    owner_id = session.user_id if isinstance(session, EditSession) else None
    storage_svc = storage or StorageService()
    loaded_bytes = await _load_asset_bytes_by_id(
        db,
        needed_asset_ids,
        owner_id,
        storage_svc,
        commit_before_io=commit_before_render,
    )

    mask_bytes = (
        loaded_bytes.get(active_mask_id) if active_mask_id is not None else None
    )
    asset_bytes = {
        asset_id: data
        for asset_id, data in loaded_bytes.items()
        if asset_id != active_mask_id
        or any(
            layer.asset_id == asset_id
            for layer in resolved_doc.layers
            if layer.visible and layer.kind == "raster"
        )
    }

    if cached_obs is not None:
        clean_jpeg = (
            base64.b64decode(cached_obs.thumbnail_b64)
            if active_mask_id is None and cached_obs.thumbnail_b64
            else None
        )
        diagnostics = await asyncio.to_thread(
            analyze_image_diagnostics,
            resolved_doc,
            asset_bytes,
            rendered_jpeg_bytes=clean_jpeg,
        )
        return cached_obs.model_copy(update={"diagnostics": diagnostics})

    final_jpeg, clean_jpeg, thumb_w, thumb_h = await asyncio.to_thread(
        _render_thumbnail_sync,
        resolved_doc,
        asset_bytes,
        mask_bytes=mask_bytes,
        include_selection=include_selection,
    )
    b64 = base64.b64encode(final_jpeg).decode("ascii")
    applied_mask_id = (
        active_mask_id if (include_selection and mask_bytes is not None) else None
    )
    diagnostics = await asyncio.to_thread(
        analyze_image_diagnostics,
        resolved_doc,
        asset_bytes,
        rendered_jpeg_bytes=clean_jpeg,
    )
    if active_mask_id is None or mask_bytes is not None:
        await _write_cached_thumbnail(
            cache_redis,
            target_revision_id,
            applied_mask_id,
            b64,
            thumb_w,
            thumb_h,
            diagnostics=diagnostics,
        )

    return CanvasObservation(
        thumbnail_b64=b64,
        mime_type="image/jpeg",
        width=thumb_w,
        height=thumb_h,
        diagnostics=diagnostics,
        mask_asset_id=applied_mask_id,
        cached=False,
    )
