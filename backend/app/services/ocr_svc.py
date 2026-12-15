"""OCR text-box normalization, parsing, and text-region image helpers."""

from __future__ import annotations

from collections import Counter
import contextlib
import hashlib
from typing import Any, Literal, cast

import pyvips

MIN_OCR_CONFIDENCE = 0.5
OCR_SOURCE_HASH_PREFIX = "ocr:"
_MIN_BOX_SIDE = 2
_CONTRAST_THRESHOLD = 50.0
_SAMPLE_EDGE = 64


def _number(value: object) -> float | None:
    """Return a finite number from a provider field.

    Args:
        value: Candidate field value.

    Returns:
        The value as a float, or None when it is not numeric.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _sequence(value: object) -> list[Any] | None:
    """Return a list view of a provider sequence.

    Args:
        value: Candidate field value.

    Returns:
        A list of elements, or None when the value is not a sequence.
    """
    if isinstance(value, list):
        return cast("list[Any]", value)
    if isinstance(value, tuple):
        return list(cast("tuple[Any, ...]", value))
    return None


def _number_at(values: object, index: int) -> float | None:
    """Return one numeric element from a sequence.

    Args:
        values: Candidate sequence.
        index: Zero-based position.

    Returns:
        The value as a float, or None when it is not numeric.
    """
    sequence = _sequence(values)
    if sequence is None or index >= len(sequence):
        return None
    return _number(sequence[index])


def _entry_text(entry: dict[str, Any]) -> str:
    """Extract the recognized text from a provider entry.

    Args:
        entry: One provider OCR entry.

    Returns:
        Trimmed text, or an empty string when the entry carries no text.
    """
    for key in ("text", "content", "label", "value"):
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    prediction = entry.get("text_prediction")
    if isinstance(prediction, dict):
        return _entry_text(cast("dict[str, Any]", prediction))
    return ""


def _entry_confidence(entry: dict[str, Any]) -> float | None:
    """Extract an optional confidence value from a provider entry.

    Args:
        entry: One provider OCR entry.

    Returns:
        Confidence as a float, or None when absent.
    """
    for key in ("confidence", "score", "probability"):
        value = _number(entry.get(key))
        if value is not None:
            return value
    prediction = entry.get("text_prediction")
    if isinstance(prediction, dict):
        return _entry_confidence(cast("dict[str, Any]", prediction))
    return None


def _box_from_mapping(
    value: dict[str, Any],
) -> tuple[float, float, float, float] | None:
    """Read a rectangle from a mapping-shaped bbox.

    Args:
        value: Mapping carrying edges or x/y/width/height fields.

    Returns:
        Left, top, right, and bottom values, or None when incomplete.
    """
    left = _number(value.get("left"))
    top = _number(value.get("top"))
    right = _number(value.get("right"))
    bottom = _number(value.get("bottom"))
    if (
        left is not None
        and top is not None
        and right is not None
        and bottom is not None
    ):
        return (left, top, right, bottom)

    x_min = _number(value.get("x_min"))
    y_min = _number(value.get("y_min"))
    x_max = _number(value.get("x_max"))
    y_max = _number(value.get("y_max"))
    if (
        x_min is not None
        and y_min is not None
        and x_max is not None
        and y_max is not None
    ):
        return (x_min, y_min, x_max, y_max)

    x = _number(value.get("x"))
    y = _number(value.get("y"))
    width = _number(value.get("width"))
    if width is None:
        width = _number(value.get("w"))
    height = _number(value.get("height"))
    if height is None:
        height = _number(value.get("h"))
    if x is not None and y is not None and width is not None and height is not None:
        return (x, y, x + width, y + height)
    if "points" in value:
        return _box_from_value(value["points"])
    return None


def _box_from_value(value: object) -> tuple[float, float, float, float] | None:
    """Read a rectangle from a provider bbox value.

    Args:
        value: Mapping, flat coordinate list, or point list.

    Returns:
        Left, top, right, and bottom values, or None when unreadable.
    """
    if isinstance(value, dict):
        return _box_from_mapping(cast("dict[str, Any]", value))
    sequence = _sequence(value)
    if sequence is None or not sequence:
        return None

    if all(isinstance(item, dict) for item in sequence):
        point_dicts = [cast("dict[str, Any]", item) for item in sequence]
        pairs = [
            (x, y)
            for pt in point_dicts
            if (x := _number(pt.get("x"))) is not None
            and (y := _number(pt.get("y"))) is not None
        ]
        if pairs and len(pairs) == len(point_dicts):
            xs_dict = [pair[0] for pair in pairs]
            ys_dict = [pair[1] for pair in pairs]
            return (min(xs_dict), min(ys_dict), max(xs_dict), max(ys_dict))
        return None

    if all(_sequence(item) is not None for item in sequence):
        points = [(_number_at(item, 0), _number_at(item, 1)) for item in sequence]
        xs = [point[0] for point in points if point[0] is not None]
        ys = [point[1] for point in points if point[1] is not None]
        if xs and ys:
            return (min(xs), min(ys), max(xs), max(ys))
        return None

    numbers = [number for item in sequence if (number := _number(item)) is not None]
    if len(numbers) == 4:
        return (numbers[0], numbers[1], numbers[2], numbers[3])
    if len(numbers) == 8:
        xs = (numbers[0], numbers[2], numbers[4], numbers[6])
        ys = (numbers[1], numbers[3], numbers[5], numbers[7])
        return (min(xs), min(ys), max(xs), max(ys))
    return None


def _entry_box(entry: dict[str, Any]) -> tuple[float, float, float, float] | None:
    """Extract a bounding rectangle from a provider entry.

    Args:
        entry: One provider OCR entry.

    Returns:
        Left, top, right, and bottom values, or None when absent.
    """
    for key in (
        "bbox",
        "box",
        "bounding_box",
        "boundingBox",
        "quad",
        "points",
        "position",
        "coordinates",
    ):
        if key in entry:
            box = _box_from_value(entry[key])
            if box is not None:
                return box
    return _box_from_value(entry)


def _collect_entries(payload: Any) -> list[dict[str, Any]]:  # ruff: ignore[any-type]
    """Collect OCR entries from common provider response shapes.

    Args:
        payload: Decoded provider JSON payload.

    Returns:
        Dictionaries that may describe one text region.
    """
    if isinstance(payload, list):
        items = cast("list[Any]", payload)
        return [
            cast("dict[str, Any]", item) for item in items if isinstance(item, dict)
        ]
    if not isinstance(payload, dict):
        return []

    mapping = cast("dict[str, Any]", payload)
    for key in (
        "texts",
        "text_blocks",
        "text_detections",
        "quad_boxes",
        "results",
        "lines",
        "blocks",
        "items",
        "data",
        "output",
    ):
        value = mapping.get(key)
        if isinstance(value, list):
            items = cast("list[Any]", value)
            dicts = [
                cast("dict[str, Any]", item) for item in items if isinstance(item, dict)
            ]
            flattened: list[dict[str, Any]] = []
            for item_dict in dicts:
                nested_detections = item_dict.get("text_detections")
                if isinstance(nested_detections, list):
                    flattened.extend(
                        cast("dict[str, Any]", det)
                        for det in cast("list[Any]", nested_detections)
                        if isinstance(det, dict)
                    )
                else:
                    flattened.append(item_dict)
            return flattened
        if isinstance(value, dict):
            nested = _collect_entries(value)
            if nested:
                return nested

    if any(
        key in mapping
        for key in (
            "text",
            "content",
            "text_prediction",
            "bbox",
            "box",
            "bounding_box",
            "points",
        )
    ):
        return [mapping]
    return []


def extract_text_boxes(
    payload: Any,  # ruff: ignore[any-type]
    width: int,
    height: int,
    *,
    coordinate_space: Literal["auto", "normalized", "pixel"] = "auto",
) -> list[dict[str, Any]]:
    """Parse provider OCR payloads into normalized source-pixel boxes.

    Args:
        payload: Decoded provider JSON payload.
        width: Source image width.
        height: Source image height.
        coordinate_space: Explicit coordinate space override (`"normalized"` for
            NVIDIA NIM polygons, `"pixel"` for pixel-space OCR outputs, or
            `"auto"` to infer from schema markers before range fallback).

    Returns:
        Normalized text boxes, filtered and clamped to the source image.
    """
    is_florence_quad_payload = (
        isinstance(payload, dict)
        and isinstance(payload.get("results"), dict)
        and isinstance(
            cast("dict[str, Any]", payload["results"]).get("quad_boxes"), list
        )
    )
    boxes: list[dict[str, Any]] = []
    for entry in _collect_entries(payload):
        text = _entry_text(entry)
        box = _entry_box(entry)
        if not text or box is None:
            continue
        left, top, right, bottom = box
        values = (left, top, right, bottom)
        entry_space = coordinate_space
        if entry_space == "auto":
            if "text_prediction" in entry:
                entry_space = "normalized"
            elif is_florence_quad_payload or ("w" in entry and "h" in entry):
                entry_space = "pixel"
        if entry_space == "normalized" or (
            entry_space == "auto" and max(abs(value) for value in values) <= 1.0
        ):
            left, right = left * width, right * width
            top, bottom = top * height, bottom * height
        confidence = _entry_confidence(entry)
        candidate: dict[str, Any] = {
            "text": text,
            "x": min(left, right),
            "y": min(top, bottom),
            "width": abs(right - left),
            "height": abs(bottom - top),
        }
        if confidence is not None:
            candidate["confidence"] = confidence
        boxes.append(candidate)
    return normalize_text_boxes(boxes, width, height)


def normalize_text_boxes(
    raw_boxes: list[dict[str, Any]], width: int, height: int
) -> list[dict[str, Any]]:
    """Filter and clamp OCR boxes to the source image.

    Args:
        raw_boxes: Text boxes with pixel coordinates.
        width: Source image width.
        height: Source image height.

    Returns:
        Boxes with non-empty text, a usable size, an acceptable confidence,
        and coordinates clamped to the source bounds.
    """
    if width <= 0 or height <= 0:
        return []
    boxes: list[dict[str, Any]] = []
    for raw in raw_boxes:
        text = str(raw.get("text") or "").strip()
        if not text:
            continue
        x = _number(raw.get("x"))
        y = _number(raw.get("y"))
        box_width = _number(raw.get("width"))
        box_height = _number(raw.get("height"))
        if x is None or y is None or box_width is None or box_height is None:
            continue
        confidence = _number(raw.get("confidence"))
        if confidence is not None and confidence < MIN_OCR_CONFIDENCE:
            continue
        left = max(0, min(width, round(x)))
        top = max(0, min(height, round(y)))
        right = max(0, min(width, round(x + box_width)))
        bottom = max(0, min(height, round(y + box_height)))
        usable_width = right - left
        usable_height = bottom - top
        if usable_width <= _MIN_BOX_SIDE or usable_height <= _MIN_BOX_SIDE:
            continue
        box: dict[str, Any] = {
            "text": text,
            "x": left,
            "y": top,
            "width": usable_width,
            "height": usable_height,
        }
        if confidence is not None:
            box["confidence"] = confidence
        boxes.append(box)
    return boxes


def sort_text_boxes(boxes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort text boxes in reading order.

    Args:
        boxes: Normalized text boxes.

    Returns:
        Boxes ordered top-to-bottom, then left-to-right.
    """
    return sorted(
        boxes,
        key=lambda box: (int(box["y"]), int(box["x"])),
    )


def scale_text_boxes(
    boxes: list[dict[str, Any]],
    source_width: int,
    source_height: int,
    canvas_width: int,
    canvas_height: int,
) -> list[dict[str, Any]]:
    """Map text boxes from source-image pixels to canvas pixels.

    Args:
        boxes: Normalized source-pixel boxes.
        source_width: Source image width.
        source_height: Source image height.
        canvas_width: Document canvas width.
        canvas_height: Document canvas height.

    Returns:
        Boxes with canvas-relative positions and sizes.
    """
    if source_width <= 0 or source_height <= 0:
        return []
    x_scale = canvas_width / source_width
    y_scale = canvas_height / source_height
    scaled: list[dict[str, Any]] = []
    for box in boxes:
        candidate: dict[str, Any] = {
            "text": box["text"],
            "x": max(0, min(canvas_width, round(float(box["x"]) * x_scale))),
            "y": max(0, min(canvas_height, round(float(box["y"]) * y_scale))),
            "width": max(1, round(float(box["width"]) * x_scale)),
            "height": max(1, round(float(box["height"]) * y_scale)),
        }
        if "confidence" in box:
            candidate["confidence"] = box["confidence"]
        scaled.append(candidate)
    return scaled


def _rgb_luma(color: tuple[int, int, int]) -> float:
    """Return the perceptual luminance of an RGB color.

    Args:
        color: Red, green, and blue components.

    Returns:
        Luminance in 0..255.
    """
    red, green, blue = color
    return 0.299 * red + 0.587 * green + 0.114 * blue


def _hex_color(color: tuple[int, int, int]) -> str:
    """Format an RGB color as an uppercase hex string.

    Args:
        color: Red, green, and blue components.

    Returns:
        `#RRGGBB` string accepted by the text-layer schema.
    """
    red, green, blue = color
    return f"#{red:02X}{green:02X}{blue:02X}"


def sample_text_colors(image_data: bytes, boxes: list[dict[str, Any]]) -> list[str]:
    """Sample the source text color inside each OCR box using pyvips.

    The dominant color in the box is treated as background; the remaining
    pixels are averaged into the text color when they contrast with it. A box
    with no contrasting pixel falls back to black or white by background
    luminance, so the layer stays readable.

    Args:
        image_data: Encoded source image.
        boxes: Normalized source-pixel text boxes.

    Returns:
        One `#RRGGBB` string per box, aligned with `boxes`.
    """
    if not boxes:
        return []
    try:
        image = pyvips.Image.new_from_buffer(image_data, "")
        if image.interpretation not in {"srgb", "b-w"} or image.format != "uchar":
            with contextlib.suppress(Exception):
                image = image.colourspace("srgb")
        if image.bands == 1:
            image = image.bandjoin([image, image])
        elif image.bands == 2:
            grey = image.extract_band(0)
            image = grey.bandjoin([grey, grey])
        elif image.bands > 3:
            image = image.extract_band(0, n=3)
        if image.format != "uchar":
            image = image.cast("uchar")
    except Exception:
        return ["#FFFFFF"] * len(boxes)

    colors: list[str] = []
    for box in boxes:
        raw_x = int(box["x"])
        raw_y = int(box["y"])
        left = max(0, raw_x)
        top = max(0, raw_y)
        right = min(image.width, raw_x + int(box["width"]))
        bottom = min(image.height, raw_y + int(box["height"]))
        if right <= left or bottom <= top:
            colors.append("#FFFFFF")
            continue

        try:
            crop = image.crop(left, top, right - left, bottom - top)
            if crop.width > _SAMPLE_EDGE or crop.height > _SAMPLE_EDGE:
                crop = crop.thumbnail_image(_SAMPLE_EDGE, height=_SAMPLE_EDGE)
            raw = bytes(crop.write_to_memory())
        except Exception:
            colors.append("#FFFFFF")
            continue
        if len(raw) < 3:
            colors.append("#FFFFFF")
            continue

        counts: Counter[tuple[int, int, int]] = Counter(
            (raw[idx], raw[idx + 1], raw[idx + 2])
            for idx in range(0, len(raw) - (len(raw) % 3), 3)
        )
        typed = [(count, color) for color, count in counts.items()]
        if not typed:
            colors.append("#FFFFFF")
            continue

        background = max(typed, key=lambda item: item[0])[1]
        background_luma = _rgb_luma(background)
        contrast = [
            (count, color)
            for count, color in typed
            if abs(_rgb_luma(color) - background_luma) >= _CONTRAST_THRESHOLD
        ]
        total = sum(count for count, _ in contrast)
        if total:
            averaged = cast(
                "tuple[int, int, int]",
                tuple(
                    round(sum(count * color[band] for count, color in contrast) / total)
                    for band in range(3)
                ),
            )
            colors.append(_hex_color(averaged))
        else:
            colors.append("#111111" if background_luma >= 128 else "#FFFFFF")
    return colors


def text_mask_png(
    boxes: list[dict[str, Any]],
    width: int,
    height: int,
    padding: int = 3,
) -> bytes:
    """Render OCR boxes as a white-on-black source-sized mask.

    Args:
        boxes: Normalized text boxes.
        width: Mask width.
        height: Mask height.
        padding: Pixels added around each box before masking.

    Returns:
        Single-band PNG mask bytes.
    """
    mask = pyvips.Image.black(width, height).cast("uchar")
    for box in boxes:
        left = max(0, int(box["x"]) - padding)
        top = max(0, int(box["y"]) - padding)
        right = min(width, int(box["x"]) + int(box["width"]) + padding)
        bottom = min(height, int(box["y"]) + int(box["height"]) + padding)
        if right <= left or bottom <= top:
            continue
        mask = mask.draw_rect([255.0], left, top, right - left, bottom - top, fill=True)
    return bytes(mask.write_to_buffer(".png"))


def punch_alpha(image_data: bytes, mask_data: bytes) -> bytes:
    """Make masked image pixels transparent while preserving the base alpha.

    Args:
        image_data: Encoded source image.
        mask_data: White-on-black mask marking text regions.

    Returns:
        RGBA PNG bytes with masked regions transparent.
    """
    image = pyvips.Image.new_from_buffer(image_data, "")
    mask = pyvips.Image.new_from_buffer(mask_data, "")
    if mask.width != image.width or mask.height != image.height:
        mask = mask.thumbnail_image(
            image.width, height=image.height, size=pyvips.enums.Size.FORCE
        )
    band = (
        mask.extract_band(mask.bands - 1) if mask.hasalpha() else mask.extract_band(0)
    )
    if band.format != "uchar":
        band = band.cast("uchar")
    keep = (band <= 128).cast("uchar")

    if image.bands == 1:
        grey = image.extract_band(0)
        rgb = grey.bandjoin([grey, grey])
        alpha = pyvips.Image.black(image.width, image.height).new_from_image(255)
    elif image.bands == 2:
        grey = image.extract_band(0)
        rgb = grey.bandjoin([grey, grey])
        alpha = image.extract_band(1)
    else:
        rgb = image.extract_band(0, n=3)
        alpha = (
            image.extract_band(3)
            if image.bands >= 4
            else pyvips.Image.black(image.width, image.height).new_from_image(255)
        )
    new_alpha = (alpha.cast("uchar") * keep).cast("uchar")
    return bytes(rgb.bandjoin(new_alpha).write_to_buffer(".png"))


def ocr_source_hash(revision_id: str | None, box: dict[str, Any], index: int) -> str:
    """Build the stable provenance hash for one OCR text layer.

    Args:
        revision_id: Base revision the extraction ran against.
        box: Normalized source-pixel text box.
        index: Box position in reading order.

    Returns:
        Hash prefixed with the OCR provenance marker.
    """
    digest = hashlib.sha256(
        (
            f"{revision_id or ''}:{index}:{box['text']}:{box['x']}:{box['y']}:"
            f"{box['width']}:{box['height']}"
        ).encode()
    ).hexdigest()
    return f"{OCR_SOURCE_HASH_PREFIX}{digest[:16]}"


def is_ocr_source_hash(value: str | None) -> bool:
    """Return whether a layer hash marks an OCR-generated text layer.

    Args:
        value: Layer source hash.

    Returns:
        True when the hash carries the OCR provenance prefix.
    """
    return bool(value and value.startswith(OCR_SOURCE_HASH_PREFIX))
