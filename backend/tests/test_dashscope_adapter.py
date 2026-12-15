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
    TIMEOUT,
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


@pytest.mark.asyncio
async def test_generate_aligns_clamped_and_mismatched_multi_reference_dimensions() -> (
    None
):
    """Generate resizes clamped/bucketed dimensions while keeping exact matches."""
    captured_sizes: list[str] = []
    bucket_png = _solid(1024, 1024, (40, 140, 220))
    exact_png = _solid(768, 1024, (90, 200, 120))
    next_payload = bucket_png

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == _EDIT_PATH:
            body = json.loads(request.read())
            captured_sizes.append(body["parameters"]["size"])
            return httpx.Response(
                200,
                json={
                    "output": {
                        "choices": [{"message": {"content": [{"image": _RESULT_URL}]}}]
                    }
                },
            )
        if request.method == "GET" and str(request.url) == _RESULT_URL:
            return httpx.Response(200, content=next_payload)
        return httpx.Response(404)

    adapter = _adapter(_client(handler))
    clamped = await adapter.generate(
        "mini product badge",
        384,
        256,
        1,
        reference_images=[_solid(32, 32, (255, 0, 0))],
    )
    assert captured_sizes[0] == "768*512"
    with Image.open(io.BytesIO(clamped[0])) as out_img:
        assert out_img.size == (384, 256)

    next_payload = exact_png
    matched = await adapter.generate(
        "vertical poster",
        768,
        1024,
        1,
        reference_images=[_solid(32, 32, (0, 255, 0))],
    )
    assert captured_sizes[1] == "768*1024"
    assert matched[0] == exact_png


@pytest.mark.asyncio
async def test_empty_and_null_response_codes_succeed() -> None:
    """Empty or null DashScope `code` fields on HTTP 200 must succeed cleanly."""
    upstream = _solid(512, 512, (120, 80, 200))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == _EDIT_PATH:
            return httpx.Response(
                200,
                json={
                    "code": "",
                    "message": "",
                    "output": {
                        "code": None,
                        "choices": [{"message": {"content": [{"image": _RESULT_URL}]}}],
                    },
                },
            )
        if request.method == "GET" and str(request.url) == _RESULT_URL:
            return httpx.Response(200, content=upstream)
        return httpx.Response(404)

    results = await _adapter(_client(handler)).generate("purple orb", 512, 512, 1)
    assert results == [upstream]


@pytest.mark.asyncio
async def test_throttling_and_auth_codes_map_across_sync_and_async_flows() -> None:
    """DashScope Throttling* and auth codes map consistently in sync and async modes."""

    def sync_throttled_400(request: httpx.Request) -> httpx.Response:
        _ = request
        return httpx.Response(
            400,
            headers={"Retry-After": "7"},
            json={
                "code": "Throttling.RateQuota",
                "message": "Requests rate limit exceeded",
            },
        )

    with pytest.raises(AdapterError) as sync_rate:
        await _adapter(_client(sync_throttled_400)).generate("x", 512, 512, 1)
    assert sync_rate.value.reason == RATE_LIMITED
    assert sync_rate.value.retryable is True
    assert sync_rate.value.retry_after == pytest.approx(7.0)

    def sync_invalid_key_200(request: httpx.Request) -> httpx.Response:
        _ = request
        return httpx.Response(
            200,
            json={"code": "InvalidApiKey", "message": "Invalid API-key provided"},
        )

    with pytest.raises(AdapterError) as sync_auth:
        await _adapter(_client(sync_invalid_key_200)).generate("x", 512, 512, 1)
    assert sync_auth.value.reason == CREDENTIALS_MISSING
    assert sync_auth.value.retryable is False

    def sync_invalid_param_200(request: httpx.Request) -> httpx.Response:
        _ = request
        return httpx.Response(
            200,
            json={"code": "InvalidParameter", "message": "size invalid"},
        )

    with pytest.raises(AdapterError) as sync_param:
        await _adapter(_client(sync_invalid_param_200)).generate("x", 512, 512, 1)
    assert sync_param.value.reason == SERVICE_ERROR
    assert sync_param.value.retryable is False

    def submit_throttled(request: httpx.Request) -> httpx.Response:
        _ = request
        return httpx.Response(
            200,
            json={"code": "Throttling.AllocationQuota", "output": {}},
        )

    with pytest.raises(AdapterError) as submit_exc:
        await _adapter(_client(submit_throttled)).submit_async({"model": "x"})
    assert submit_exc.value.reason == RATE_LIMITED
    assert submit_exc.value.retryable is True

    def poll_throttled(request: httpx.Request) -> httpx.Response:
        _ = request
        return httpx.Response(
            200,
            headers={"Retry-After": "4"},
            json={
                "code": "",
                "output": {
                    "task_id": "t-1",
                    "task_status": "FAILED",
                    "code": "Throttling.RateQuota",
                },
            },
        )

    handle = {"status_url": "https://dashscope.aliyuncs.com/api/v1/tasks/t-1"}
    with pytest.raises(AdapterError) as poll_exc:
        await _adapter(_client(poll_throttled)).poll_async(handle)
    assert poll_exc.value.reason == RATE_LIMITED
    assert poll_exc.value.retryable is True
    assert poll_exc.value.retry_after == pytest.approx(4.0)

    def poll_unauth(request: httpx.Request) -> httpx.Response:
        _ = request
        return httpx.Response(401)

    with pytest.raises(AdapterError) as poll_auth:
        await _adapter(_client(poll_unauth)).poll_async(handle)
    assert poll_auth.value.reason == CREDENTIALS_MISSING


@pytest.mark.asyncio
async def test_download_transient_errors_are_retryable_while_404_is_not() -> None:
    """Result URL downloads mark 5xx, 429, and timeouts retryable, but not 404."""
    mode = "503"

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
            if mode == "timeout":
                raise httpx.ReadTimeout("oss read timed out", request=request)
            if mode == "429":
                return httpx.Response(429, headers={"Retry-After": "3"})
            if mode == "503":
                return httpx.Response(503)
            return httpx.Response(404)
        return httpx.Response(404)

    adapter = _adapter(_client(handler))

    with pytest.raises(AdapterError) as exc_503:
        await adapter.generate("x", 512, 512, 1)
    assert exc_503.value.reason == REQUEST_FAILED
    assert exc_503.value.retryable is True

    mode = "429"
    with pytest.raises(AdapterError) as exc_429:
        await adapter.generate("x", 512, 512, 1)
    assert exc_429.value.reason == RATE_LIMITED
    assert exc_429.value.retryable is True
    assert exc_429.value.retry_after == pytest.approx(3.0)

    mode = "timeout"
    with pytest.raises(AdapterError) as exc_timeout:
        await adapter.generate("x", 512, 512, 1)
    assert exc_timeout.value.reason == TIMEOUT
    assert exc_timeout.value.retryable is True

    mode = "404"
    with pytest.raises(AdapterError) as exc_404:
        await adapter.generate("x", 512, 512, 1)
    assert exc_404.value.reason == REQUEST_FAILED
    assert exc_404.value.retryable is False
