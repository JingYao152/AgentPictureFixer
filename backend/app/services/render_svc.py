"""Document-faithful raster rendering shared by single and batch export."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import pyvips

from app.services.image_svc import configure_pyvips_runtime

if TYPE_CHECKING:
    import uuid

    from app.schemas.layer_doc import ColorAdjustments, LayerDocument, LayerNode

_CROSS_KERNEL = pyvips.Image.new_from_array(
    [[0, 1, 0], [1, 0, 1], [0, 1, 0]], scale=4.0
)

_BLEND_MODES: dict[str, str] = {
    "normal": pyvips.enums.BlendMode.OVER,
    "multiply": pyvips.enums.BlendMode.MULTIPLY,
    "screen": pyvips.enums.BlendMode.SCREEN,
    "overlay": pyvips.enums.BlendMode.OVERLAY,
    "soft_light": pyvips.enums.BlendMode.SOFT_LIGHT,
}


def _clamp(image: pyvips.Image, low: float, high: float) -> pyvips.Image:
    """Clamp every pixel to a closed range.

    Args:
        image: Source image.
        low: Lower bound.
        high: Upper bound.

    Returns:
        Clamped image.
    """
    image = (image > high).ifthenelse(high, image)
    return (image < low).ifthenelse(low, image)


def _max_pair(left: pyvips.Image, right: pyvips.Image) -> pyvips.Image:
    """Compute elementwise maximum compatible with libvips 8.15+.

    Args:
        left: First single-band image.
        right: Second single-band image.

    Returns:
        Elementwise maximum image.
    """
    return (left > right).ifthenelse(left, right)


def _min_pair(left: pyvips.Image, right: pyvips.Image) -> pyvips.Image:
    """Compute elementwise minimum compatible with libvips 8.15+.

    Args:
        left: First single-band image.
        right: Second single-band image.

    Returns:
        Elementwise minimum image.
    """
    return (left < right).ifthenelse(left, right)


def _smoothstep(image: pyvips.Image, edge0: float, edge1: float) -> pyvips.Image:
    """Apply the GLSL smoothstep curve to an image.

    Args:
        image: Input image.
        edge0: First edge.
        edge1: Second edge; may be smaller than `edge0` for a reversed ramp.

    Returns:
        Smoothed image in the 0..1 range.
    """
    t = _clamp((image - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _luminance(rgb: pyvips.Image) -> pyvips.Image:
    """Compute Rec.709 luminance from a float RGB image.

    Args:
        rgb: Three-band float image.

    Returns:
        Single-band luminance image.
    """
    red, green, blue = rgb.bandsplit()
    return red * 0.2126 + green * 0.7152 + blue * 0.0722


def _mix(a: pyvips.Image, b: pyvips.Image, t: pyvips.Image | float) -> pyvips.Image:
    """Linearly interpolate two images.

    Args:
        a: Value at t=0.
        b: Value at t=1.
        t: Interpolation factor.

    Returns:
        Interpolated image.
    """
    return a * (1.0 - t) + b * t


def _channel_max(image: pyvips.Image) -> float:
    """Return the numeric maximum of an image's sample format.

    Args:
        image: Source image.

    Returns:
        Maximum sample value used to normalize to the 0..1 range.
    """
    return {
        "ushort": 65535.0,
        "uint": 4294967295.0,
        "float": 1.0,
        "double": 1.0,
    }.get(str(image.format), 255.0)


def _to_rgb_alpha(image: pyvips.Image) -> tuple[pyvips.Image, pyvips.Image | None]:
    """Split an image into float RGB and optional float alpha.

    Args:
        image: Source image with 1-4 bands.

    Returns:
        Three-band float RGB in 0..1 and optional single-band alpha in 0..1.
    """
    if image.bands == 1:
        rgb = image.bandjoin([image, image])
        alpha = None
    elif image.bands == 2:
        gray = image.extract_band(0)
        rgb = gray.bandjoin([gray, gray])
        alpha = image.extract_band(1)
    else:
        rgb = image.extract_band(0, n=3)
        alpha = image.extract_band(3) if image.bands >= 4 else None

    divisor = _channel_max(image)
    rgb = rgb.cast("float") / divisor
    if alpha is not None:
        alpha = alpha.cast("float") / divisor
    return rgb, alpha


def apply_adjustments(rgb: pyvips.Image, adjustments: ColorAdjustments) -> pyvips.Image:
    """Apply the 11 WebGL color adjustments to a float RGB image.

    The formulas mirror the fragment shader in `WebGLColorPipeline.ts`; keep
    both in sync when changing either implementation.

    Args:
        rgb: Three-band float RGB image.
        adjustments: Document color adjustment values.

    Returns:
        Adjusted three-band float RGB image.
    """
    source = rgb

    if abs(adjustments.exposure) > 1e-6:
        rgb = rgb * (2.0**adjustments.exposure)

    if abs(adjustments.temperature) > 1e-6 or abs(adjustments.tint) > 1e-6:
        red, green, blue = rgb.bandsplit()
        red = red + (adjustments.temperature * 0.15 + adjustments.tint * 0.08)
        green = green - adjustments.tint * 0.15
        blue = blue - (adjustments.temperature * 0.15 - adjustments.tint * 0.08)
        rgb = red.bandjoin([green, blue])

    if abs(adjustments.contrast) > 1e-6:
        rgb = (rgb - 0.5) * (adjustments.contrast + 1.0) + 0.5

    lum = _luminance(rgb)

    if abs(adjustments.highlights) > 1e-6 or abs(adjustments.shadows) > 1e-6:
        high_weight = _smoothstep(lum, 0.5, 1.0)
        shadow_weight = 1.0 - _smoothstep(lum, 0.0, 0.5)
        rgb = (
            rgb
            + high_weight * (adjustments.highlights * 0.5)
            + shadow_weight * (adjustments.shadows * 0.5)
        )
        lum = _luminance(rgb)

    if abs(adjustments.saturation) > 1e-6:
        rgb = _mix(lum, rgb, adjustments.saturation + 1.0)
        lum = _luminance(rgb)

    if abs(adjustments.vibrance) > 1e-6:
        red, green, blue = rgb.bandsplit()
        max_channel = _max_pair(_max_pair(red, green), blue)
        min_channel = _min_pair(_min_pair(red, green), blue)
        current_sat = max_channel - min_channel
        vibrance_factor = adjustments.vibrance * (1.0 - current_sat)
        rgb = _mix(lum, rgb, 1.0 + vibrance_factor)

    if adjustments.sharpen > 0.0:
        blur = source.conv(_CROSS_KERNEL)
        rgb = rgb + (source - blur) * (adjustments.sharpen * 2.0)

    if abs(adjustments.clarity) > 0.0:
        wide_blur = source.gaussblur(2.5)
        mid_pass = source - wide_blur
        mid_weight = _clamp(1.0 - (lum - 0.5).abs() * 2.0, 0.0, 1.0)
        rgb = rgb + mid_pass * (adjustments.clarity * mid_weight)

    if abs(adjustments.vignette) > 0.0:
        width, height = rgb.width, rgb.height
        x, y = pyvips.Image.xyz(width, height).bandsplit()
        u = x.cast("float") / max(width - 1, 1)
        v = y.cast("float") / max(height - 1, 1)
        aspect = width / max(height, 1)
        dx = (u - 0.5) * aspect
        dy = v - 0.5
        distance = (dx * dx + dy * dy) ** 0.5
        if adjustments.vignette > 0.0:
            vig = _smoothstep(distance * (adjustments.vignette + 1.0), 0.8, 0.35)
            rgb = rgb * vig
        else:
            vig = _smoothstep(distance * (-adjustments.vignette + 1.0), 0.4, 0.8)
            white = pyvips.Image.black(width, height).new_from_image([1.0, 1.0, 1.0])
            rgb = _mix(rgb, white, vig * (-adjustments.vignette) * 0.5)

    return _clamp(rgb, 0.0, 1.0)


def _parse_color(value: str) -> list[float]:
    """Parse a hex or rgb() color into normalized float components.

    Args:
        value: CSS color string.

    Returns:
        Three float components in 0..1; white when the value is unsupported.
    """
    value = value.strip()
    if value.startswith("#") and len(value) >= 7:
        try:
            return [int(value[index : index + 2], 16) / 255.0 for index in (1, 3, 5)]
        except ValueError:
            return [1.0, 1.0, 1.0]
    if value.startswith(("rgb(", "rgba(")):
        try:
            raw = value[value.index("(") + 1 : value.index(")")].split(",")
            return [float(raw[index].strip()) / 255.0 for index in range(3)]
        except (ValueError, IndexError):
            return [1.0, 1.0, 1.0]
    return [1.0, 1.0, 1.0]


def _render_text(layer: LayerNode) -> pyvips.Image:
    """Rasterize a text layer into an RGBA image.

    Args:
        layer: Text layer node.

    Returns:
        RGBA image sized to the text bounds.
    """
    content = layer.text_content or ""
    # `system-ui` is a browser-only alias; Pango knows it as `sans`.
    family = "sans" if layer.font_family == "system-ui" else layer.font_family
    font = f"{family} {layer.font_size}"
    try:
        mask = pyvips.Image.text(content, font=font)
    except pyvips.Error:
        mask = pyvips.Image.text(content, font=f"sans {layer.font_size}")

    color = _parse_color(layer.font_color)
    rgb = (
        pyvips.Image.black(mask.width, mask.height)
        .new_from_image([component * 255.0 for component in color])
        .copy(interpretation="srgb")
        .cast("uchar")
    )
    return rgb.bandjoin(mask.cast("uchar")).copy(interpretation="srgb")


def _prepare_layer_image(image: pyvips.Image, layer: LayerNode) -> pyvips.Image:
    """Apply crop, horizontal flip, and vertical flip to a layer image.

    Args:
        image: Source layer image.
        layer: Layer node carrying the transform.

    Returns:
        Cropped and flipped image.
    """
    transform = layer.transform
    if transform.crop is not None:
        crop = transform.crop
        left = max(0, min(image.width - 1, round(crop.x)))
        top = max(0, min(image.height - 1, round(crop.y)))
        width = max(1, min(image.width - left, round(crop.width)))
        height = max(1, min(image.height - top, round(crop.height)))
        image = image.extract_area(left, top, width, height)

    if transform.flip_x:
        image = image.fliphor()
    if transform.flip_y:
        image = image.flipver()
    return image


def _transform_layer(
    image: pyvips.Image, layer: LayerNode, scale: float
) -> tuple[pyvips.Image, int, int]:
    """Scale, rotate, and position a layer using the Konva transform matrix.

    Args:
        image: Layer image after crop and flips.
        layer: Layer node carrying the transform.
        scale: Export scale multiplier.

    Returns:
        Transformed image and its top-left position on the export canvas.
    """
    transform = layer.transform
    scale_x = transform.scale_x * scale
    scale_y = transform.scale_y * scale
    rotation = transform.rotation % 360
    theta = math.radians(rotation)
    cos_theta, sin_theta = math.cos(theta), math.sin(theta)

    if abs(rotation) < 1e-6:
        transformed = image.resize(
            scale_x, vscale=scale_y, kernel=pyvips.enums.Kernel.LANCZOS3
        )
    elif abs(rotation - 90.0) < 1e-6:
        transformed = image.resize(
            scale_x, vscale=scale_y, kernel=pyvips.enums.Kernel.LANCZOS3
        ).rot90()
    elif abs(rotation - 180.0) < 1e-6:
        transformed = image.resize(
            scale_x, vscale=scale_y, kernel=pyvips.enums.Kernel.LANCZOS3
        ).rot180()
    elif abs(rotation - 270.0) < 1e-6:
        transformed = image.resize(
            scale_x, vscale=scale_y, kernel=pyvips.enums.Kernel.LANCZOS3
        ).rot270()
    else:
        transformed = image.premultiply().affine(
            [
                scale_x * cos_theta,
                -scale_y * sin_theta,
                scale_x * sin_theta,
                scale_y * cos_theta,
            ],
            odx=0,
            ody=0,
        )
        transformed = transformed.unpremultiply().cast("uchar")

    width = image.width * scale_x
    height = image.height * scale_y
    corners = [
        (0.0, 0.0),
        (width, 0.0),
        (0.0, height),
        (width, height),
    ]
    rotated = [
        (
            x * cos_theta - y * sin_theta,
            x * sin_theta + y * cos_theta,
        )
        for x, y in corners
    ]
    min_x = min(x for x, _ in rotated)
    min_y = min(y for _, y in rotated)
    return (
        transformed,
        round(transform.x * scale + min_x),
        round(transform.y * scale + min_y),
    )


def _mask_alpha(
    mask_bytes: bytes,
    width: int,
    height: int,
    inverted: bool,
) -> pyvips.Image:
    """Decode a mask image into a float alpha image matching the layer size.

    Args:
        mask_bytes: Encoded mask image bytes.
        width: Target width in pixels.
        height: Target height in pixels.
        inverted: Whether to invert the mask alpha.

    Returns:
        Single-band float alpha in 0..1.
    """
    mask = pyvips.Image.new_from_buffer(mask_bytes, "")
    if mask.width != width or mask.height != height:
        mask = mask.thumbnail_image(width, height=height, size=pyvips.enums.Size.FORCE)
    alpha = (
        mask.extract_band(mask.bands - 1) if mask.hasalpha() else mask.extract_band(0)
    )
    alpha = alpha.cast("float") / _channel_max(mask)
    if inverted:
        alpha = 1.0 - alpha
    return alpha


def _apply_opacity(
    rgb: pyvips.Image, alpha: pyvips.Image | None, opacity: float
) -> pyvips.Image:
    """Convert float RGB and alpha into an RGBA uchar image with opacity.

    Args:
        rgb: Three-band float RGB image.
        alpha: Optional single-band float alpha image.
        opacity: Layer opacity in 0..1.

    Returns:
        Four-band uchar RGBA image.
    """
    alpha_image = alpha
    if alpha_image is None:
        alpha_image = pyvips.Image.black(rgb.width, rgb.height).new_from_image(1.0)
    alpha_image = alpha_image * opacity
    rgba = (rgb * 255.0).cast("uchar").bandjoin((alpha_image * 255.0).cast("uchar"))
    return rgba.copy(interpretation="srgb")


def _composite_layer(
    canvas: pyvips.Image,
    layer_image: pyvips.Image,
    left: int,
    top: int,
    width: int,
    height: int,
    blend_mode: str = "normal",
) -> pyvips.Image:
    """Composite a positioned layer onto the export canvas.

    Args:
        canvas: Accumulated canvas.
        layer_image: Transformed RGBA layer.
        left: Layer left position in canvas pixels.
        top: Layer top position in canvas pixels.
        width: Canvas width.
        height: Canvas height.
        blend_mode: Document blend mode name.

    Returns:
        Canvas with the layer composited.
    """
    visible_left = max(left, 0)
    visible_top = max(top, 0)
    visible_right = min(left + layer_image.width, width)
    visible_bottom = min(top + layer_image.height, height)
    if visible_right <= visible_left or visible_bottom <= visible_top:
        return canvas

    cropped = layer_image.extract_area(
        visible_left - left,
        visible_top - top,
        visible_right - visible_left,
        visible_bottom - visible_top,
    )
    return canvas.composite2(
        cropped,
        _BLEND_MODES.get(blend_mode, pyvips.enums.BlendMode.OVER),
        x=visible_left,
        y=visible_top,
    )


def render_layer_rgba_image(
    document: LayerDocument,
    layer: LayerNode,
    asset_bytes: dict[uuid.UUID, bytes],
    *,
    scale: float = 1.0,
) -> pyvips.Image | None:
    """Render one layer in isolation onto a transparent canvas as a pyvips Image.

    Visibility is ignored so PSD export can carry hidden layers with pixels
    without incurring an intermediate PNG encode/decode round-trip.

    Args:
        document: Document providing the canvas size.
        layer: Layer to render with its adjustments and transform.
        asset_bytes: Raw bytes keyed by raster asset UUID.
        scale: Export resolution multiplier.

    Returns:
        Canvas-sized 4-band uchar RGBA ``pyvips.Image``, or None if the layer
        has no renderable source content.
    """
    configure_pyvips_runtime()
    width = max(1, int(document.canvas_width * scale))
    height = max(1, int(document.canvas_height * scale))
    rgb = pyvips.Image.black(width, height).new_from_image([0, 0, 0])
    canvas = rgb.copy(interpretation="srgb").bandjoin(0)

    if layer.kind == "text":
        if not layer.text_content:
            return None
        image = _render_text(layer)
    else:
        asset_id = layer.asset_id
        if asset_id is None or asset_id not in asset_bytes:
            return None
        image = pyvips.Image.new_from_buffer(asset_bytes[asset_id], "")

    image = _prepare_layer_image(image, layer)
    rgb, alpha = _to_rgb_alpha(image)
    rgb = apply_adjustments(rgb, layer.adjustments)
    if layer.mask_asset_id is not None:
        mask_bytes = asset_bytes.get(layer.mask_asset_id)
        if mask_bytes is not None:
            mask_alpha = _mask_alpha(
                mask_bytes, rgb.width, rgb.height, layer.mask_inverted
            )
            alpha = mask_alpha if alpha is None else alpha * mask_alpha
    rgba = _apply_opacity(rgb, alpha, layer.opacity)
    transformed, left, top = _transform_layer(rgba, layer, scale)
    return _composite_layer(
        canvas, transformed, left, top, width, height, layer.blend_mode
    )


def render_layer_rgba(
    document: LayerDocument,
    layer: LayerNode,
    asset_bytes: dict[uuid.UUID, bytes],
    *,
    scale: float = 1.0,
) -> bytes:
    """Render one layer in isolation onto a transparent canvas.

    Visibility is ignored so PSD export can carry hidden layers with pixels.

    Args:
        document: Document providing the canvas size.
        layer: Layer to render with its adjustments and transform.
        asset_bytes: Raw bytes keyed by raster asset UUID.
        scale: Export resolution multiplier.

    Returns:
        Canvas-sized RGBA PNG bytes.
    """
    rendered = render_layer_rgba_image(document, layer, asset_bytes, scale=scale)
    if rendered is None:
        width = max(1, int(document.canvas_width * scale))
        height = max(1, int(document.canvas_height * scale))
        rgb = pyvips.Image.black(width, height).new_from_image([0, 0, 0])
        rendered = rgb.copy(interpretation="srgb").bandjoin(0)
    return bytes(rendered.write_to_buffer(".png"))


def render_document(
    document: LayerDocument,
    asset_bytes: dict[uuid.UUID, bytes],
    *,
    scale: float = 1.0,
    format: str = "png",
    quality: int = 90,
) -> bytes:
    """Render a layer document to encoded image bytes.

    Args:
        document: Layer document to render.
        asset_bytes: Raw bytes keyed by raster asset UUID.
        scale: Export resolution multiplier.
        format: Output format (`png`, `jpeg`, or `webp`).
        quality: Encoder quality for JPEG and WebP.

    Returns:
        Encoded image bytes.
    """
    configure_pyvips_runtime()
    width = max(1, int(document.canvas_width * scale))
    height = max(1, int(document.canvas_height * scale))

    if format == "jpeg":
        canvas = pyvips.Image.black(width, height).new_from_image([255, 255, 255])
        canvas = canvas.copy(interpretation="srgb")
    else:
        rgb = pyvips.Image.black(width, height).new_from_image([0, 0, 0])
        canvas = rgb.copy(interpretation="srgb").bandjoin(0)

    for layer in sorted(document.layers, key=lambda item: item.z_index):
        if not layer.visible:
            continue

        if layer.kind == "text":
            if not layer.text_content:
                continue
            image = _render_text(layer)
        else:
            asset_id = layer.asset_id
            if asset_id is None or asset_id not in asset_bytes:
                continue
            image = pyvips.Image.new_from_buffer(asset_bytes[asset_id], "")

        image = _prepare_layer_image(image, layer)
        rgb, alpha = _to_rgb_alpha(image)
        rgb = apply_adjustments(rgb, layer.adjustments)
        if layer.mask_asset_id is not None:
            mask_bytes = asset_bytes.get(layer.mask_asset_id)
            if mask_bytes is not None:
                mask_alpha = _mask_alpha(
                    mask_bytes, rgb.width, rgb.height, layer.mask_inverted
                )
                alpha = mask_alpha if alpha is None else alpha * mask_alpha
        rgba = _apply_opacity(rgb, alpha, layer.opacity)
        transformed, left, top = _transform_layer(rgba, layer, scale)
        canvas = _composite_layer(
            canvas, transformed, left, top, width, height, layer.blend_mode
        )

    suffix = f".{format}"
    if format in ("jpeg", "webp"):
        suffix = f".{format}[Q={quality}]"
    return bytes(canvas.write_to_buffer(suffix))
