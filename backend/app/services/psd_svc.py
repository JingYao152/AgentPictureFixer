"""Layered Photoshop document import and export."""

from __future__ import annotations

from dataclasses import dataclass
import io
import json
from typing import TYPE_CHECKING, Any, Literal, cast

import numpy as np
from psd_tools import PSDImage
from psd_tools.psd import engine_data
from pytoshop import codecs as pytoshop_codecs, enums
from pytoshop.tagged_block import GenericTaggedBlock
from pytoshop.user import nested_layers

from app.services.render_svc import render_layer_rgba_image

if TYPE_CHECKING:
    import uuid

    from numpy.typing import NDArray
    from psd_tools.api.layers import Layer as PsdLayer
    import pyvips

    from app.schemas.layer_doc import BlendMode, LayerDocument, LayerNode

MAX_PSD_BYTES = 50 * 1024 * 1024
MAX_PSD_LAYERS = 50

_TEXT_TAG = b"vtxt"

_BLEND_TO_PSD: dict[BlendMode, bytes] = {
    "normal": enums.BlendMode.normal,
    "multiply": enums.BlendMode.multiply,
    "screen": enums.BlendMode.screen,
    "overlay": enums.BlendMode.overlay,
    "soft_light": enums.BlendMode.soft_light,
}
_PSD_BLEND_NAME: dict[str, BlendMode] = {
    "normal": "normal",
    "multiply": "multiply",
    "screen": "screen",
    "overlay": "overlay",
    "soft_light": "soft_light",
}


class PsdParseError(ValueError):
    """The uploaded document is not a readable PSD file."""


class PsdLayerLimitError(ValueError):
    """The uploaded document exceeds the supported layer count."""


@dataclass(frozen=True, slots=True)
class ParsedPsdLayer:
    """One flattened PSD layer ready to become a canvas layer."""

    name: str
    kind: Literal["raster", "text"]
    image_png: bytes | None = None
    text_content: str | None = None
    font_family: str = "Inter"
    font_size: int = 32
    font_color: str = "#FFFFFF"
    x: float = 0.0
    y: float = 0.0
    opacity: float = 1.0
    visible: bool = True
    blend_mode: BlendMode = "normal"


@dataclass(frozen=True, slots=True)
class ParsedPsd:
    """Canvas dimensions and bottom-to-top layers parsed from a PSD file."""

    width: int
    height: int
    layers: list[ParsedPsdLayer]


def _packbits_encode(data: bytes | bytearray | memoryview | NDArray[np.uint8]) -> bytes:
    """Encode one scanline using Adobe/Apple PackBits RLE compression.

    Args:
        data: Single-channel scanline bytes or 1-D uint8 NumPy array.

    Returns:
        PackBits-encoded byte string.
    """
    raw = data.tobytes() if isinstance(data, np.ndarray) else bytes(data)
    length = len(raw)
    if length == 0:
        return b""

    out = bytearray()
    literals = bytearray()
    i = 0

    def _flush_literals() -> None:
        if literals:
            out.append(len(literals) - 1)
            out.extend(literals)
            literals.clear()

    while i < length:
        byte = raw[i]
        run_end = i + 1
        limit = min(length, i + 128)
        while run_end < limit and raw[run_end] == byte:
            run_end += 1
        run_len = run_end - i

        if run_len >= 3 or (run_len >= 2 and not literals):
            _flush_literals()
            out.append((257 - run_len) & 0xFF)
            out.append(byte)
            i = run_end
        else:
            literals.append(byte)
            i += 1
            if len(literals) == 128:
                _flush_literals()

    _flush_literals()
    return bytes(out)


class _PackBitsCodec:
    """Pure-Python PackBits shim installed when pytoshop's Cython module is absent."""

    @staticmethod
    def encode(data: bytes | bytearray | memoryview | NDArray[np.uint8]) -> bytes:
        """Encode one scanline using PackBits RLE.

        Args:
            data: Input scanline bytes or uint8 array.

        Returns:
            PackBits-encoded bytes.
        """
        return _packbits_encode(data)


def _ensure_packbits_codec() -> None:
    """Ensure ``pytoshop.codecs.packbits`` is populated for RLE PSD writing."""
    if not hasattr(pytoshop_codecs, "packbits"):
        pytoshop_codecs.packbits = _PackBitsCodec  # type: ignore[attr-defined]


def _vips_image_channels(
    image: pyvips.Image,
) -> tuple[tuple[int, int, int, int], dict[int, NDArray[np.uint8]]] | None:
    """Trim transparent borders and extract zero-copy uint8 RGBA channel planes.

    Args:
        image: Canvas-sized 4-band uchar RGBA ``pyvips.Image``.

    Returns:
        Tuple of ``((left, top, right, bottom), channels)`` or None when the
        layer is completely transparent.
    """
    alpha = image.extract_band(3)
    if cast("float", alpha.max()) <= 0.0:
        return None
    left, top, trim_w, trim_h = alpha.find_trim(threshold=0, background=[0])
    if trim_w <= 0 or trim_h <= 0:
        return None

    cropped = image.extract_area(left, top, trim_w, trim_h)
    if cropped.format != "uchar":
        cropped = cropped.cast("uchar")
    pixels = np.frombuffer(cropped.write_to_memory(), dtype=np.uint8).reshape(
        (trim_h, trim_w, 4)
    )
    channels: dict[int, NDArray[np.uint8]] = {
        0: np.ascontiguousarray(pixels[:, :, 0]),
        1: np.ascontiguousarray(pixels[:, :, 1]),
        2: np.ascontiguousarray(pixels[:, :, 2]),
        -1: np.ascontiguousarray(pixels[:, :, 3]),
    }
    return (left, top, left + trim_w, top + trim_h), channels


def _text_metadata(layer: LayerNode) -> bytes:
    """Serialize a text layer's editable metadata for round-trip import.

    Args:
        layer: Text layer to serialize.

    Returns:
        UTF-8 JSON payload.
    """
    return json.dumps(
        {
            "text": layer.text_content or "",
            "font_family": layer.font_family,
            "font_size": layer.font_size,
            "font_color": layer.font_color,
            "x": layer.transform.x,
            "y": layer.transform.y,
        },
        ensure_ascii=False,
    ).encode()


def export_psd(
    document: LayerDocument,
    asset_bytes: dict[uuid.UUID, bytes],
    *,
    scale: float = 1.0,
) -> bytes:
    """Render a layer document into a layered 8-bit RGBA PSD file.

    Each layer is rendered with its non-destructive adjustments and transform
    applied, then written as a full-canvas pixel layer so stacking and bounds
    survive in Photoshop. Text layers additionally carry a private metadata tag
    for lossless round-trip; they remain rasterized previews in Photoshop.

    Args:
        document: Document to export.
        asset_bytes: Raw bytes keyed by raster asset UUID.
        scale: Export resolution multiplier.

    Returns:
        Encoded PSD bytes.
    """
    _ensure_packbits_codec()
    width = max(1, int(document.canvas_width * scale))
    height = max(1, int(document.canvas_height * scale))
    ordered = sorted(document.layers, key=lambda layer: layer.z_index, reverse=True)

    nested: list[nested_layers.Layer] = []
    text_layers: list[LayerNode] = []
    for layer in ordered:
        vips_image = render_layer_rgba_image(document, layer, asset_bytes, scale=scale)
        if vips_image is None:
            continue
        trimmed = _vips_image_channels(vips_image)
        if trimmed is None:
            continue
        bounds, channels = trimmed
        nested.append(
            nested_layers.Image(
                name=layer.name,
                visible=layer.visible,
                opacity=max(0, min(255, round(layer.opacity * 255))),
                blend_mode=_BLEND_TO_PSD[layer.blend_mode],
                top=bounds[1],
                left=bounds[0],
                bottom=bounds[3],
                right=bounds[2],
                channels=channels,
                color_mode=enums.ColorMode.rgb,
            )
        )
        if layer.kind == "text" and layer.text_content:
            text_layers.append(layer)

    if not nested:
        nested.append(
            nested_layers.Image(
                name="Canvas",
                top=0,
                left=0,
                bottom=height,
                right=width,
                channels={
                    0: np.zeros((height, width), dtype=np.uint8),
                    1: np.zeros((height, width), dtype=np.uint8),
                    2: np.zeros((height, width), dtype=np.uint8),
                    -1: np.zeros((height, width), dtype=np.uint8),
                },
                color_mode=enums.ColorMode.rgb,
            )
        )

    psd = nested_layers.nested_layers_to_psd(
        nested,
        color_mode=enums.ColorMode.rgb,
        compression=enums.Compression.rle,
        size=(height, width),
    )
    records = psd.layer_and_mask_info.layer_info.layer_records
    by_name: dict[str, list[Any]] = {}
    for record in records:
        clean = str(record.name).replace("\x00", "")
        by_name.setdefault(clean, []).append(record)
    for layer in text_layers:
        candidates = by_name.get(layer.name, [])
        if candidates:
            candidates.pop(0).blocks.append(
                GenericTaggedBlock(code=_TEXT_TAG, data=_text_metadata(layer))
            )

    buffer = io.BytesIO()
    psd.write(buffer)
    return buffer.getvalue()


def _tag_value(node: object, *keys: str) -> object:
    """Follow engine-data keys and unwrap descriptor values.

    Args:
        node: Engine data node.
        *keys: Keys to traverse.

    Returns:
        Unwrapped value, or None when the path is missing.
    """
    current = node
    for key in keys:
        getter = getattr(current, "get", None)
        if getter is None:
            return None
        current = getter(key)
    return getattr(current, "value", current)


def _text_style(layer: PsdLayer) -> tuple[str, int, str]:
    """Extract best-effort font family, size, and color from a TypeLayer.

    Args:
        layer: PSD text layer.

    Returns:
        Font family, size in points, and hex color.
    """
    family = "Inter"
    names = getattr(layer, "font_names", None)
    if isinstance(names, list) and names:
        candidate = str(cast("list[object]", names)[0])
        if candidate.strip():
            family = candidate.strip()

    size = 32
    color = "#FFFFFF"
    engine = getattr(layer, "engine_dict", None)
    run_array = _tag_value(engine, "StyleRun", "RunArray")
    style: object = None
    if isinstance(run_array, engine_data.List) and len(run_array) > 0:
        style = _tag_value(run_array[0], "StyleSheet", "StyleSheetData")
    raw_size = _tag_value(style, "FontSize")
    if isinstance(raw_size, int | float) and raw_size > 0:
        size = max(1, min(1000, round(float(raw_size))))
    values = _tag_value(style, "FillColor", "Values")
    if isinstance(values, list) and len(values) >= 3:
        channels = cast("list[object]", values)[:3]
        if all(isinstance(item, int | float) for item in channels):
            rgb = [
                max(0, min(255, round(float(item) * 255)))
                for item in cast("list[int | float]", channels)
            ]
            color = "#" + "".join(f"{value:02X}" for value in rgb)
    return family, size, color


def _text_override(layer: PsdLayer) -> dict[str, Any] | None:
    """Read this service's private text metadata tag when present.

    Args:
        layer: PSD layer.

    Returns:
        Decoded metadata mapping, or None.
    """
    blocks = getattr(layer, "tagged_blocks", None)
    if blocks is None:
        return None
    block = blocks.get(_TEXT_TAG) or blocks.get(_TEXT_TAG.decode())
    data = getattr(block, "data", None)
    if not isinstance(data, bytes):
        return None
    try:
        parsed: object = json.loads(data.decode())
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    return cast("dict[str, Any]", parsed)


def _psd_blend_mode(layer: PsdLayer) -> BlendMode:
    """Map a psd-tools blend mode to the document vocabulary.

    Args:
        layer: PSD layer.

    Returns:
        Supported blend mode, defaulting to normal.
    """
    name = str(getattr(layer.blend_mode, "name", "normal")).lower()
    return _PSD_BLEND_NAME.get(name, "normal")


def _parse_layer(layer: PsdLayer, index: int) -> ParsedPsdLayer | None:
    """Convert one psd-tools layer into a parsed canvas layer.

    Args:
        layer: PSD layer to convert.
        index: Zero-based position for fallback naming.

    Returns:
        Parsed layer, or None when a raster layer has no pixels.
    """
    name = str(layer.name).replace("\x00", "").strip() or f"Layer {index + 1}"
    left, top, _, _ = layer.bbox
    opacity = max(0.0, min(1.0, float(layer.opacity) / 255.0))
    blend_mode = _psd_blend_mode(layer)
    visible = bool(layer.visible)

    override = _text_override(layer)
    if layer.kind == "type" or override is not None:
        family, size, color = _text_style(layer)
        text_value = getattr(layer, "text", "")
        text = text_value.replace("\r", "\n") if isinstance(text_value, str) else ""
        x, y = float(left), float(top)
        if override is not None:
            text = str(override.get("text", text))
            family = str(override.get("font_family", family))
            size = int(override.get("font_size", size))
            color = str(override.get("font_color", color))
            x = float(override.get("x", x))
            y = float(override.get("y", y))
        return ParsedPsdLayer(
            name=name,
            kind="text",
            text_content=text,
            font_family=family,
            font_size=max(1, min(1000, size)),
            font_color=color,
            x=x,
            y=y,
            opacity=opacity,
            visible=visible,
            blend_mode=blend_mode,
        )

    image = layer.topil()
    if image is None:
        return None
    buffer = io.BytesIO()
    image.convert("RGBA").save(buffer, format="PNG")
    return ParsedPsdLayer(
        name=name,
        kind="raster",
        image_png=buffer.getvalue(),
        x=float(left),
        y=float(top),
        opacity=opacity,
        visible=visible,
        blend_mode=blend_mode,
    )


def parse_psd(data: bytes) -> ParsedPsd:
    """Parse a PSD file into canvas dimensions and bottom-to-top layers.

    Args:
        data: Raw PSD bytes.

    Returns:
        Parsed canvas and layer tree.

    Raises:
        PsdParseError: The file is empty, oversized, or not a readable PSD.
        PsdLayerLimitError: The file contains more than 50 flat layers.
    """
    if len(data) > MAX_PSD_BYTES:
        raise PsdParseError("PSD file exceeds the 50MB limit")
    if not data.startswith(b"8BPS"):
        raise PsdParseError("File is not a Photoshop document")
    try:
        psd = PSDImage.open(io.BytesIO(data))
        flat = [layer for layer in psd.descendants() if not layer.is_group()]
    except Exception as exc:
        raise PsdParseError("PSD file is corrupt or unsupported") from exc

    if len(flat) > MAX_PSD_LAYERS:
        raise PsdLayerLimitError(
            f"PSD contains {len(flat)} layers; the limit is {MAX_PSD_LAYERS}"
        )

    layers: list[ParsedPsdLayer] = []
    for index, layer in enumerate(flat):
        parsed = _parse_layer(layer, index)
        if parsed is not None:
            layers.append(parsed)
    return ParsedPsd(width=psd.width, height=psd.height, layers=layers)
