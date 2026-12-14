"""Tests for the DashScope image generation and edit adapter."""

from __future__ import annotations

from collections.abc import Callable
import io
import json
from typing import Any

import httpx
import pytest

from app.core.config import ProviderConfig
from app.providers.adapters import (
    CREDENTIALS_MISSING,
    RATE_LIMITED,
    REQUEST_FAILED,
    SERVICE_ERROR,
    AdapterError,
    build_adapters,
)
from app.providers.dashscope_adapter import DashScopeAdapter
from app.providers.tasks import VisionTask

Image = pytest.importorskip("PIL.Image")

_EDIT_PATH = "/api/v1/services/aigc/multimodal-generation/generation"
_RESULT_URL = "https://example.com/result.png"
Handler = Callable[[httpx.Request], httpx.Response]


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


def _solid(width: int, height: int, color: tuple[int, int, int]) -> bytes:
    """Build a solid-color PNG.

    Args:
        width: Image width.
        height: Image height.
        color: RGB color.

    Returns:
        PNG bytes.
    """
    return _png(Image.new("RGB", (width, height), color))


def _mask(width: int, height: int) -> bytes:
    """Build a white-on-black mask with a centered white square.

    Args:
        width: Mask width.
        height: Mask height.

    Returns:
        PNG bytes.
    """
    mask = Image.new("L", (width, height), 0)
    mask.paste(255, (width // 4, height // 4, width * 3 // 4, height * 3 // 4))
    return _png(mask)


def _alpha_mask(width: int, height: int, selected: bool = True) -> bytes:
    """Build a white-RGB mask that selects a centered square through alpha.

    Args:
        width: Mask width.
        height: Mask height.
        selected: Whether the square alpha is 255 or 0.

    Returns:
        RGBA PNG bytes.
    """
    alpha = Image.new("L", (width, height), 0)
    if selected:
        alpha.paste(255, (width // 4, height // 4, width * 3 // 4, height * 3 // 4))
    mask = Image.merge(
        "RGBA",
        (Image.new("L", (width, height), 255),) * 3 + (alpha,),
    )
    return _png(mask)


def _client(handler: Handler) -> httpx.AsyncClient:
    """Build an AsyncClient backed by a mock transport.

    Args:
        handler: Async request handler.

    Returns:
        Configured HTTP client.
    """
    transport = httpx.MockTransport(handler)
    return httpx.AsyncClient(
        transport=transport, base_url="https://dashscope.aliyuncs.com"
    )


def _adapter(client: httpx.AsyncClient) -> DashScopeAdapter:
    """Build a DashScope adapter for tests.

    Args:
        client: Mock HTTP client.

    Returns:
        Configured adapter.
    """
    return DashScopeAdapter(
        "dashscope",
        "https://dashscope.aliyuncs.com",
        "qwen-image-edit-max",
        "test-key",
        tasks=frozenset({VisionTask.GENERATE, VisionTask.INPAINT}),
        client=client,
    )


@pytest.mark.asyncio
async def test_inpaint_composites_only_the_masked_region() -> None:
    """Inpaint must keep unmasked pixels and replace masked pixels."""
    captured: dict[str, httpx.Request] = {}
    edited = _solid(64, 64, (0, 0, 255))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == _EDIT_PATH:
            captured["request"] = request
            return httpx.Response(
                200,
                json={
                    "output": {
                        "choices": [{"message": {"content": [{"image": _RESULT_URL}]}}]
                    }
                },
            )
        if request.method == "GET" and str(request.url) == _RESULT_URL:
            return httpx.Response(200, content=edited)
        return httpx.Response(404)

    adapter = _adapter(_client(handler))
    result = await adapter.inpaint(
        _solid(64, 64, (255, 0, 0)), _mask(64, 64), "replace with blue"
    )

    request = captured["request"]
    assert request.headers["authorization"] == "Bearer test-key"
    body = json.loads(request.read())
    assert body["model"] == "qwen-image-edit-max"
    assert body["parameters"]["watermark"] is False
    assert body["input"]["messages"][0]["content"][0]["image"].startswith(
        "data:image/png;base64,"
    )

    image = Image.open(io.BytesIO(result)).convert("RGB")
    center = image.getpixel((32, 32))
    corner = image.getpixel((2, 2))
    assert center[2] > 200
    assert corner[0] > 200


@pytest.mark.asyncio
async def test_inpaint_reads_alpha_and_leaves_rgb_masks_alone() -> None:
    """Alpha-encoded masks must limit the edit to their selected pixels."""
    edited = _solid(64, 64, (0, 0, 255))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == _EDIT_PATH:
            return httpx.Response(
                200,
                json={
                    "output": {
                        "choices": [{"message": {"content": [{"image": _RESULT_URL}]}}]
                    }
                },
            )
        if request.method == "GET" and str(request.url) == _RESULT_URL:
            return httpx.Response(200, content=edited)
        return httpx.Response(404)

    adapter = _adapter(_client(handler))
    result = await adapter.inpaint(
        _solid(64, 64, (255, 0, 0)), _alpha_mask(64, 64), "replace with blue"
    )

    image = Image.open(io.BytesIO(result)).convert("RGB")
    center = image.getpixel((32, 32))
    corner = image.getpixel((2, 2))
    assert center[2] > 200
    assert corner[2] < 50
    assert corner[0] > 200


@pytest.mark.asyncio
async def test_empty_alpha_mask_returns_the_original_image() -> None:
    """An all-zero alpha mask must not spend an edit call or change pixels."""
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(500)

    original = _solid(32, 32, (10, 120, 60))
    result = await _adapter(_client(handler)).inpaint(
        original, _alpha_mask(32, 32, selected=False), "remove it"
    )

    assert result == original
    assert called is False


@pytest.mark.asyncio
async def test_generate_sends_text_only_and_returns_every_candidate() -> None:
    """Generation must omit images and decode every returned choice."""
    captured: dict[str, httpx.Request] = {}
    second_url = "https://example.com/second.png"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == _EDIT_PATH:
            captured["request"] = request
            return httpx.Response(
                200,
                json={
                    "output": {
                        "choices": [
                            {"message": {"content": [{"image": _RESULT_URL}]}},
                            {"message": {"content": [{"image": second_url}]}},
                        ]
                    }
                },
            )
        if request.method == "GET" and str(request.url) == _RESULT_URL:
            return httpx.Response(200, content=_solid(1024, 768, (255, 0, 0)))
        if request.method == "GET" and str(request.url) == second_url:
            return httpx.Response(200, content=_solid(1024, 768, (0, 255, 0)))
        return httpx.Response(404)

    adapter = _adapter(_client(handler))
    results = await adapter.generate("a red fox", 1024, 768, 2)

    body = json.loads(captured["request"].read())
    content = body["input"]["messages"][0]["content"]
    assert body["model"] == "qwen-image-edit-max"
    assert body["parameters"] == {
        "n": 2,
        "watermark": False,
        "size": "1024*768",
    }
    assert content == [{"text": "a red fox"}]
    assert len(results) == 2
    assert Image.open(io.BytesIO(results[0])).getpixel((0, 0))[0] > 200
    assert Image.open(io.BytesIO(results[1])).getpixel((0, 0))[1] > 200


@pytest.mark.asyncio
async def test_upscale_is_rejected_without_an_upstream_call() -> None:
    """Upscale must fail safely instead of spending an edit call."""
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(500)

    with pytest.raises(AdapterError) as exc:
        await _adapter(_client(handler)).upscale(_solid(8, 8, (0, 0, 0)), 2.0)

    assert exc.value.reason == SERVICE_ERROR
    assert called is False


@pytest.mark.asyncio
async def test_rate_limit_and_auth_errors_are_safe() -> None:
    """Upstream status codes must map to safe adapter reasons."""

    def rate_limited(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429)

    def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    def server_error(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    with pytest.raises(AdapterError) as rate_exc:
        await _adapter(_client(rate_limited)).generate("x", 512, 512, 1)
    assert rate_exc.value.reason == RATE_LIMITED
    assert rate_exc.value.retryable is True

    with pytest.raises(AdapterError) as auth_exc:
        await _adapter(_client(unauthorized)).generate("x", 512, 512, 1)
    assert auth_exc.value.reason == CREDENTIALS_MISSING

    with pytest.raises(AdapterError) as server_exc:
        await _adapter(_client(server_error)).generate("x", 512, 512, 1)
    assert server_exc.value.reason == REQUEST_FAILED
    assert server_exc.value.retryable is True


def test_dashscope_provider_without_key_is_skipped() -> None:
    """A non-loopback DashScope provider without a key must be skipped."""
    provider = ProviderConfig(
        name="dashscope",
        base_url="https://dashscope.aliyuncs.com",
        model="qwen-image-edit-max",
        protocol="dashscope",
        tasks=[VisionTask.INPAINT],
    )

    assert build_adapters([provider]) == []


@pytest.mark.asyncio
async def test_generate_encodes_reference_images_before_the_prompt() -> None:
    """Reference images are sent as ordered multimodal content parts."""
    captured: dict[str, httpx.Request] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == _EDIT_PATH:
            captured["request"] = request
            return httpx.Response(
                200,
                json={
                    "output": {
                        "choices": [{"message": {"content": [{"image": _RESULT_URL}]}}]
                    }
                },
            )
        if request.method == "GET" and str(request.url) == _RESULT_URL:
            return httpx.Response(200, content=_solid(64, 64, (0, 0, 255)))
        return httpx.Response(404)

    adapter = _adapter(_client(handler))
    results = await adapter.generate(
        "a red fox",
        64,
        64,
        1,
        reference_images=[
            _solid(8, 8, (255, 0, 0)),
            _solid(8, 8, (0, 255, 0)),
        ],
    )

    body = json.loads(captured["request"].read())
    content = body["input"]["messages"][0]["content"]
    assert [part.get("text") for part in content] == [None, None, "a red fox"]
    assert all(
        part["image"].startswith("data:image/png;base64,") for part in content[:2]
    )
    assert len(results) == 1


@pytest.mark.asyncio
async def test_inpaint_forwards_reference_images_to_the_edit_call() -> None:
    """Inpainting sends source, references, then the instruction."""
    captured: dict[str, httpx.Request] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == _EDIT_PATH:
            captured["request"] = request
            return httpx.Response(
                200,
                json={
                    "output": {
                        "choices": [{"message": {"content": [{"image": _RESULT_URL}]}}]
                    }
                },
            )
        if request.method == "GET" and str(request.url) == _RESULT_URL:
            return httpx.Response(200, content=_solid(64, 64, (0, 0, 255)))
        return httpx.Response(404)

    adapter = _adapter(_client(handler))
    await adapter.inpaint(
        _solid(64, 64, (255, 0, 0)),
        _mask(64, 64),
        "replace with blue",
        reference_images=[_solid(8, 8, (0, 255, 0))],
    )

    body = json.loads(captured["request"].read())
    content = body["input"]["messages"][0]["content"]
    assert [part.get("text") for part in content] == [None, None, "replace with blue"]
    assert content[0]["image"].startswith("data:image/png;base64,")
    assert content[1]["image"].startswith("data:image/png;base64,")


def test_default_supported_tasks_include_generate_inpaint_and_relight() -> None:
    """Default DashScope supported tasks include generate, inpaint, and relight."""
    adapter = DashScopeAdapter(
        "dashscope",
        "https://dashscope.aliyuncs.com",
        "qwen-image-3.0-pro",
        "test-key",
    )

    assert adapter.supported_tasks == frozenset(
        {VisionTask.GENERATE, VisionTask.INPAINT, VisionTask.RELIGHT}
    )


@pytest.mark.asyncio
async def test_relight_calls_edit_and_aligns_output_dimensions() -> None:
    """Relight delegates to _edit(RELIGHT) and resizes mismatched outputs back."""
    captured: dict[str, httpx.Request] = {}
    upstream = _solid(128, 128, (255, 200, 120))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == _EDIT_PATH:
            captured["request"] = request
            return httpx.Response(
                200,
                json={
                    "output": {
                        "choices": [{"message": {"content": [{"image": _RESULT_URL}]}}]
                    }
                },
            )
        if request.method == "GET" and str(request.url) == _RESULT_URL:
            return httpx.Response(200, content=upstream)
        return httpx.Response(404)

    adapter = DashScopeAdapter(
        "dashscope",
        "https://dashscope.aliyuncs.com",
        "qwen-image-edit-max",
        "test-key",
        tasks=frozenset({VisionTask.RELIGHT}),
        task_models={VisionTask.RELIGHT: "qwen-image-3.0-pro"},
        client=_client(handler),
    )
    result = await adapter.relight(
        _solid(64, 48, (30, 30, 30)), "warm sunset rim light"
    )

    body = json.loads(captured["request"].read())
    assert body["model"] == "qwen-image-3.0-pro"
    content = body["input"]["messages"][0]["content"]
    assert content[0]["image"].startswith("data:image/png;base64,")
    assert content[1] == {"text": "warm sunset rim light"}
    with Image.open(io.BytesIO(result)) as output:
        assert output.size == (64, 48)


@pytest.mark.asyncio
async def test_relight_preserves_bytes_when_output_dimensions_match() -> None:
    """Relight returns upstream bytes directly when dimensions already match."""
    upstream = _solid(64, 64, (240, 180, 90))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == _EDIT_PATH:
            return httpx.Response(
                200,
                json={
                    "output": {
                        "choices": [{"message": {"content": [{"image": _RESULT_URL}]}}]
                    }
                },
            )
        if request.method == "GET" and str(request.url) == _RESULT_URL:
            return httpx.Response(200, content=upstream)
        return httpx.Response(404)

    adapter = _adapter(_client(handler))
    result = await adapter.relight(_solid(64, 64, (10, 10, 10)), "soft studio light")

    assert result == upstream
