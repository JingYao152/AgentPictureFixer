"""Vision-language grounding of a text description to a normalized bounding box."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Awaitable, Callable
import inspect
import json
import logging
import math
import re
from typing import TYPE_CHECKING, Any, cast

from langchain_core.messages import HumanMessage
import pyvips

from app.agent.llm_factory import (
    LLMCircuitOpenError,
    LLMClientFactory,
    factory_cached,
    get_circuit_breaker,
)
from app.core.config import settings

if TYPE_CHECKING:
    from langchain_openai import ChatOpenAI

logger = logging.getLogger(__name__)

BBox = tuple[float, float, float, float]
GroundingInvoke = Callable[[list[HumanMessage]], Awaitable[str | None] | str | None]
AsyncGroundingInvoke = GroundingInvoke

_MAX_GROUNDING_EDGE = 1024
_GROUNDING_JPEG_QUALITY = 80
_MIN_BBOX_AREA = 0.0005
_GRID_SIZE = 3
_NEGATIVE_MARGIN = 0.03
_JSON_OBJECT = re.compile(r"\{[^{}]*\}")
_JSON_ARRAY = re.compile(r"\[[^\[\]]*\]")

_GROUNDING_PROMPT = (
    "Locate the object described below in this image. Reply with only compact "
    'JSON of the form {"bbox": [x0, y0, x1, y1]} using coordinates normalized '
    "to 0..1 from the top-left corner. If the object is not present, reply "
    'with {"bbox": null}. Do not add prose.\nTarget: '
)


@factory_cached
def get_grounding_model() -> ChatOpenAI | None:
    """Build the cached vision-language model used for grounding.

    Returns:
        ChatOpenAI instance bound to `vlm_model` (falling back to
        `planner_model`), or None when neither is configured.
    """
    model_name = (settings.vlm_model or settings.planner_model or "").strip()
    if not model_name:
        return None
    try:
        return LLMClientFactory.get_chat_model(
            model_name=model_name,
            base_url=settings.openai_base_url,
            api_key=settings.openai_api_key or "local",
            temperature=0.0,
        )
    except Exception:
        logger.warning("Grounding model could not be constructed", exc_info=True)
        return None


def _bbox_from_value(value: object) -> BBox | None:
    """Validate one bounding-box value.

    Args:
        value: Candidate list or mapping carrying four coordinates.

    Returns:
        Validated normalized box, or None when unusable.
    """
    numbers: list[float] = []
    if isinstance(value, list | tuple):
        for item in cast("list[object] | tuple[object, ...]", value):
            if isinstance(item, bool) or not isinstance(item, int | float):
                return None
            numbers.append(float(item))
    elif isinstance(value, dict):
        mapping = cast("dict[str, object]", value)
        for key in ("x0", "y0", "x1", "y1"):
            item = mapping.get(key)
            if isinstance(item, bool) or not isinstance(item, int | float):
                return None
            numbers.append(float(item))
    else:
        return None
    if len(numbers) != 4 or not all(math.isfinite(number) for number in numbers):
        return None
    x0, y0, x1, y1 = numbers
    if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
        return None
    if (x1 - x0) * (y1 - y0) < _MIN_BBOX_AREA:
        return None
    return (x0, y0, x1, y1)


def parse_bbox_response(text: str | None) -> BBox | None:
    """Parse and validate a model's bounding-box response.

    Args:
        text: Raw model reply, possibly wrapped in prose or code fences.

    Returns:
        Validated normalized box, or None when the reply carries no usable box.
    """
    if not text or not text.strip():
        return None
    candidates = [text.strip()]
    candidates.extend(match.group(0) for match in _JSON_OBJECT.finditer(text))
    candidates.extend(match.group(0) for match in _JSON_ARRAY.finditer(text))
    for candidate in candidates:
        try:
            payload: object = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(payload, dict):
            mapping = cast("dict[str, object]", payload)
            if "bbox" not in mapping:
                continue
            if mapping["bbox"] is None:
                return None
            box = _bbox_from_value(mapping["bbox"])
        else:
            box = _bbox_from_value(payload)
        if box is not None:
            return box
    return None


def _response_text(response: object) -> str | None:
    """Extract plain text from a LangChain chat response.

    Args:
        response: Chat model response.

    Returns:
        Trimmed text content, or None when absent.
    """
    content = getattr(response, "content", None)
    if isinstance(content, str):
        return content.strip() or None
    if isinstance(content, list):
        parts: list[str] = []
        for block in cast("list[object]", content):
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                text = cast("dict[str, object]", block).get("text")
                if isinstance(text, str):
                    parts.append(text)
        joined = "\n".join(part.strip() for part in parts if part.strip())
        return joined or None
    return None


def _image_mime(image_data: bytes) -> str:
    """Return the MIME type inferred from the image header.

    Args:
        image_data: Encoded image bytes.

    Returns:
        `image/png`, `image/jpeg`, `image/webp`, or `image/png` as fallback.
    """
    if image_data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if image_data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if image_data[:4] == b"RIFF" and image_data[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


def _prepare_grounding_image_sync(image_data: bytes) -> tuple[bytes, str]:
    """Downsample image via pyvips to longest edge <= 1024px JPEG Q=80.

    Args:
        image_data: Raw encoded source image bytes.

    Returns:
        Tuple of `(encoded_bytes, mime_type)`. Falls back to original bytes
        when the input cannot be decoded by pyvips (e.g. synthetic test stubs).
    """
    try:
        image = cast("Any", pyvips.Image).new_from_buffer(image_data, "")
        width = int(image.width)
        height = int(image.height)
        longest = max(width, height)
        if longest > _MAX_GROUNDING_EDGE:
            scale = float(_MAX_GROUNDING_EDGE) / float(longest)
            image = image.resize(scale)
        if image.hasalpha():
            image = image.flatten(background=[255, 255, 255])
        jpeg_bytes = bytes(image.jpegsave_buffer(Q=_GROUNDING_JPEG_QUALITY, strip=True))
        return jpeg_bytes, "image/jpeg"
    except Exception:
        logger.debug("Falling back to raw grounding image bytes", exc_info=True)
        return image_data, _image_mime(image_data)


async def ground_region(
    image_data: bytes,
    prompt: str,
    invoke: GroundingInvoke | None = None,
) -> BBox | None:
    """Ask the vision-language model to localize a described target.

    Args:
        image_data: Encoded source image.
        prompt: Description of the target region.
        invoke: Optional async or sync model invocation override used by tests.

    Returns:
        Validated normalized bounding box, or None when the model cannot
        localize the target or grounding is unavailable.

    Raises:
        asyncio.CancelledError: If the awaited grounding call is cancelled.
    """
    target = prompt.strip()
    if not target:
        return None
    model_name = (settings.vlm_model or settings.planner_model or "grounding").strip()
    breaker = get_circuit_breaker(model_name, settings.openai_base_url)
    use_breaker = invoke is None
    active_model: ChatOpenAI | None = None
    if invoke is None:
        active_model = get_grounding_model()
        if active_model is None:
            return None

    prepared_bytes, mime_type = await asyncio.to_thread(
        _prepare_grounding_image_sync, image_data
    )
    encoded = base64.b64encode(prepared_bytes).decode()
    message = HumanMessage(
        content=[
            {"type": "text", "text": f"{_GROUNDING_PROMPT}{target}"},
            {
                "type": "image_url",
                "image_url": {"url": f"data:{mime_type};base64,{encoded}"},
            },
        ]
    )
    try:
        if use_breaker:
            breaker.before_call()
            assert active_model is not None
            response = await active_model.ainvoke([message])
            response_text = _response_text(response)
            breaker.record_success()
        else:
            assert invoke is not None
            raw_result = invoke([message])
            if inspect.isawaitable(raw_result):
                response_text = await raw_result
            else:
                response_text = raw_result
    except asyncio.CancelledError:
        if use_breaker:
            breaker.release_probe()
        raise
    except LLMCircuitOpenError:
        logger.warning("Grounding circuit breaker open; skipping region grounding")
        return None
    except Exception as exc:
        if use_breaker:
            breaker.record_failure(exc)
        logger.warning("Region grounding call failed", exc_info=True)
        return None
    return parse_bbox_response(response_text)


def bbox_to_points(bbox: BBox, width: int, height: int) -> list[dict[str, Any]]:
    """Convert a normalized box into SAM positive and negative click points.

    Args:
        bbox: Normalized `(x0, y0, x1, y1)` box.
        width: Source image width in pixels.
        height: Source image height in pixels.

    Returns:
        A 3x3 interior grid of foreground points plus four background points
        just outside the box, all clamped to the image bounds.
    """
    x0, y0, x1, y1 = bbox
    max_x = max(0, width - 1)
    max_y = max(0, height - 1)

    def clamp_x(value: float) -> float:
        return round(min(max(value, 0.0), float(max_x)), 2)

    def clamp_y(value: float) -> float:
        return round(min(max(value, 0.0), float(max_y)), 2)

    points: list[dict[str, Any]] = []
    for row in range(_GRID_SIZE):
        for column in range(_GRID_SIZE):
            nx = x0 + (column + 0.5) / _GRID_SIZE * (x1 - x0)
            ny = y0 + (row + 0.5) / _GRID_SIZE * (y1 - y0)
            points.append(
                {
                    "x": clamp_x(nx * width),
                    "y": clamp_y(ny * height),
                    "label": "foreground",
                }
            )

    center_x = (x0 + x1) / 2
    center_y = (y0 + y1) / 2
    margins = (
        (x0 - _NEGATIVE_MARGIN, center_y),
        (x1 + _NEGATIVE_MARGIN, center_y),
        (center_x, y0 - _NEGATIVE_MARGIN),
        (center_x, y1 + _NEGATIVE_MARGIN),
    )
    for nx, ny in margins:
        points.append(
            {
                "x": clamp_x(nx * width),
                "y": clamp_y(ny * height),
                "label": "background",
            }
        )
    return points
