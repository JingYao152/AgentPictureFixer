"""Unit tests for CloudAPIProvider dispatching and OpenAI-compatible adapters."""

from __future__ import annotations

import asyncio
import base64
import logging
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import pyvips

if TYPE_CHECKING:
    from collections.abc import Mapping

from app.core.config import ProviderConfig, Settings, settings
from app.providers.adapters import (
    CREDENTIALS_MISSING,
    DEFAULT_FAL_TASK_MODELS,
    REQUEST_FAILED,
    SERVICE_ERROR,
    AdapterError,
    FalAdapter,
    NvidiaGenAIAdapter,
    OpenAICompatibleAdapter,
    PromptUnsupportedError,
    build_adapters,
)
from app.providers.cloud_provider import (
    CloudAPIProvider,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.providers.mock_provider import MockVisionProvider
from app.providers.tasks import ADAPTER_METHODS, VisionTask
from app.services.image_svc import inspect_image_bytes


def _response(payload: Mapping[str, object]) -> httpx.Response:
    return httpx.Response(
        200, json=payload, request=httpx.Request("POST", "http://test")
    )


@pytest.mark.asyncio
async def test_cloud_provider_fallback_when_unconfigured() -> None:
    """Verify provider falls back to mock engine when API key is missing."""
    with (
        patch.object(settings, "provider_profile", "custom"),
        patch.object(settings, "openai_api_key", None),
        patch.object(settings, "openai_base_url", "https://api.openai.com/v1"),
    ):
        provider = CloudAPIProvider()
        images, source, reason = await provider.generate_image_with_provenance(
            prompt="Sunny mountain", width=100, height=100, count=1
        )
        assert source == "mock"
        assert reason == CREDENTIALS_MISSING
        assert len(images) == 1
        meta, _ = inspect_image_bytes(images[0])
        assert meta.width == 100
        assert meta.height == 100


@pytest.mark.asyncio
async def test_local_magpie_without_api_key() -> None:
    """Send the image request to local Magpie without credentials."""
    with (
        patch.object(settings, "openai_api_key", None),
        patch.object(settings, "openai_base_url", "http://127.0.0.1:3425/v1"),
        patch.object(
            settings, "openai_image_model", "antigravity/gemini-3.1-flash-image"
        ),
        patch(
            "httpx.AsyncClient.post",
            new_callable=AsyncMock,
            return_value=_response(
                {"data": [{"b64_json": base64.b64encode(b"image").decode()}]}
            ),
        ) as post,
    ):
        images, source, _ = await CloudAPIProvider().generate_image_with_provenance(
            "cup"
        )
        assert images == [b"image"]
        assert source == "cloud:magpie/antigravity/gemini-3.1-flash-image"
        assert (
            post.call_args.kwargs["json"]["model"]
            == "antigravity/gemini-3.1-flash-image"
        )
        assert "Authorization" not in post.call_args.kwargs["headers"]


@pytest.mark.asyncio
async def test_cloud_provider_live_b64_response() -> None:
    """Verify decoding b64_json payload from a configured provider."""
    mock_imgs = await MockVisionProvider(step_delay=0.0).generate_image(
        "Prompt", width=64, height=64, count=1
    )
    b64_str = base64.b64encode(mock_imgs[0]).decode("utf-8")

    with (
        patch.object(settings, "openai_api_key", "mock-key"),
        patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post,
    ):
        mock_post.return_value = _response({"data": [{"b64_json": b64_str}]})
        provider = CloudAPIProvider()
        images, source, reason = await provider.generate_image_with_provenance(
            "A futuristic city", width=64, height=64, count=1
        )

        assert source.startswith("cloud:")
        assert reason is None
        assert images == mock_imgs


@pytest.mark.asyncio
async def test_cloud_provider_fallback_on_network_error() -> None:
    """Verify graceful fallback to mock generator when the endpoint fails."""
    with (
        patch.object(settings, "openai_api_key", "mock-key"),
        patch(
            "httpx.AsyncClient.post",
            side_effect=httpx.ConnectTimeout("sensitive detail"),
        ),
    ):
        (
            images,
            source,
            reason,
        ) = await CloudAPIProvider().generate_image_with_provenance(
            prompt="Cozy cabin", width=96, height=96, count=1
        )

        assert source == "mock"
        assert reason == REQUEST_FAILED
        assert len(images) == 1
        meta, blurhash = inspect_image_bytes(images[0])
        assert meta.width == 96
        assert len(blurhash) >= 6


@pytest.mark.asyncio
async def test_adapter_supports_url_responses() -> None:
    """Verify adapters download images returned as URLs."""
    with (
        patch(
            "httpx.AsyncClient.post",
            new_callable=AsyncMock,
            return_value=_response({"data": [{"url": "https://cdn.test/a.png"}]}),
        ),
        patch(
            "httpx.AsyncClient.get",
            new_callable=AsyncMock,
            return_value=httpx.Response(200, content=b"png"),
        ),
    ):
        adapter = OpenAICompatibleAdapter("sf", "https://api.test/v1", "flux", "key")
        assert await adapter.generate("cup", 64, 64, 1) == [b"png"]


@pytest.mark.asyncio
async def test_adapter_classifies_failures() -> None:
    """Verify non-200 and empty payloads map to the service error reason."""
    adapter = OpenAICompatibleAdapter("sf", "https://api.test/v1", "flux", "key")
    for response in (
        httpx.Response(500, json={}, request=httpx.Request("POST", "http://test")),
        _response({"data": []}),
    ):
        with patch(
            "httpx.AsyncClient.post", new_callable=AsyncMock, return_value=response
        ):
            with pytest.raises(AdapterError) as exc:
                await adapter.generate("cup", 64, 64, 1)
            assert exc.value.reason == SERVICE_ERROR


@pytest.mark.asyncio
async def test_adapter_skips_remote_without_credentials() -> None:
    """Verify a remote provider without credentials is never called."""
    adapter = OpenAICompatibleAdapter("sf", "https://api.test/v1", "flux")
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as post:
        with pytest.raises(AdapterError) as exc:
            await adapter.generate("cup", 64, 64, 1)
        assert exc.value.reason == CREDENTIALS_MISSING
        post.assert_not_called()


@pytest.mark.asyncio
async def test_priority_order_and_degrades_on_failure() -> None:
    """Verify the dispatcher tries providers by priority and reports the winner."""
    success = _response({"data": [{"b64_json": base64.b64encode(b"ok").decode()}]})

    def fake_post(url: str, **_: object) -> httpx.Response:
        if "bad.test" in url:
            raise httpx.ConnectError("boom")
        return success

    failing = OpenAICompatibleAdapter("bad", "https://bad.test/v1", "model-a", "key")
    good = OpenAICompatibleAdapter("good", "https://good.test/v1", "model-b", "key")

    with patch("httpx.AsyncClient.post", side_effect=fake_post):
        images, source, reason = await CloudAPIProvider(
            adapters=[failing, good]
        ).generate_image_with_provenance("cup")

    assert images == [b"ok"]
    assert source == "cloud:good/model-b"
    assert reason is None


@pytest.mark.asyncio
async def test_reports_reason_from_last_failed_provider() -> None:
    """Verify the fallback reason comes from the final attempt."""
    missing = OpenAICompatibleAdapter("no-key", "https://remote.test/v1", "m")
    broken = OpenAICompatibleAdapter("broken", "https://broken.test/v1", "m", "key")

    with patch("httpx.AsyncClient.post", side_effect=httpx.ConnectError("boom")):
        provider = CloudAPIProvider(adapters=[missing, broken])
        _, source, reason = await provider.generate_image_with_provenance(
            "cup", 64, 64, 1
        )

    assert source == "mock"
    assert reason == REQUEST_FAILED


@pytest.mark.asyncio
async def test_fallback_reason_and_logs_never_contain_credentials(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify no API key leaks into the reported reason or warning logs."""
    secret = "sk-very-secret-value"
    adapter = OpenAICompatibleAdapter("broken", "https://broken.test/v1", "m", secret)

    with (
        caplog.at_level(logging.WARNING),
        patch("httpx.AsyncClient.post", side_effect=httpx.ConnectError(secret)),
    ):
        _, _, reason = await CloudAPIProvider(
            adapters=[adapter]
        ).generate_image_with_provenance("cup", 64, 64, 1)

    assert reason == REQUEST_FAILED
    assert secret not in reason
    assert secret not in caplog.text


def test_legacy_openai_settings_append_magpie_provider() -> None:
    """Verify the legacy endpoint is always available as the last resort."""
    config = Settings(
        provider_profile="custom",
        openai_api_key=None,
        openai_base_url="http://127.0.0.1:3425/v1",
        sam_remote_url=None,
        cloud_providers=[],
    )
    providers = config.image_providers()

    assert [p.name for p in providers] == ["magpie"]
    assert providers[0].priority == 1000
    assert providers[0].tasks == [VisionTask.GENERATE]


def test_build_adapters_sorts_by_priority() -> None:
    """Verify adapters are attempted in ascending priority order."""
    adapters = build_adapters(
        [
            ProviderConfig(
                name="slow",
                base_url="https://a",
                model="m",
                api_key="key",
                priority=200,
            ),
            ProviderConfig(
                name="fast",
                base_url="https://b",
                model="m",
                api_key="key",
                priority=10,
            ),
        ]
    )
    assert [a.name for a in adapters] == ["fast", "slow"]


def test_provider_protocol_defaults_to_openai() -> None:
    """Verify the wire protocol defaults to OpenAI and rejects unknown values."""
    provider = ProviderConfig(name="p", base_url="https://api.test/v1", model="m")
    assert provider.protocol == "openai"

    nvidia = ProviderConfig(
        name="nvidia",
        base_url="https://ai.api.nvidia.com/v1",
        model="black-forest-labs/flux.1-dev",
        protocol="nvidia-genai",
    )
    assert nvidia.protocol == "nvidia-genai"

    fal = ProviderConfig(
        name="fal",
        base_url="https://fal.run",
        model="fal-ai/birefnet",
        protocol="fal",
    )
    assert fal.protocol == "fal"

    with pytest.raises(ValueError):
        ProviderConfig.model_validate(
            {
                "name": "bad",
                "base_url": "https://api.test/v1",
                "model": "m",
                "protocol": "anthropic",
            }
        )


def test_build_adapters_selects_adapter_by_protocol() -> None:
    """Verify each provider is instantiated with its declared wire protocol."""
    adapters = build_adapters(
        [
            ProviderConfig(
                name="nvidia",
                base_url="https://ai.api.nvidia.com/v1",
                model="black-forest-labs/flux.1-dev",
                api_key="key",
                protocol="nvidia-genai",
                priority=1,
            ),
            ProviderConfig(
                name="openai",
                base_url="https://api.test/v1",
                model="flux",
                api_key="key",
                priority=2,
            ),
            ProviderConfig(
                name="fal",
                base_url="https://fal.run",
                model="fal-ai/birefnet",
                api_key="fal-key",
                protocol="fal",
                tasks=[VisionTask.REMOVE_BACKGROUND],
                priority=3,
            ),
        ]
    )

    assert isinstance(adapters[0], NvidiaGenAIAdapter)
    assert not isinstance(adapters[1], NvidiaGenAIAdapter)
    assert isinstance(adapters[2], FalAdapter)


def _png_bytes(width: int = 100, height: int = 80) -> bytes:
    """Build a small PNG for adapter OCR tests.

    Returns:
        Encoded PNG bytes.
    """
    image = pyvips.Image.black(width, height).new_from_image([10, 20, 30])
    return bytes(image.cast("uchar").write_to_buffer(".png"))


@pytest.mark.asyncio
async def test_fal_adapter_ocr_normalizes_boxes() -> None:
    """The fal OCR adapter posts the image and normalizes returned boxes."""
    payload = {
        "texts": [
            {"text": "Hello", "bbox": [10, 20, 60, 50], "confidence": 0.9},
            {"text": "  ", "bbox": [0, 0, 10, 10], "confidence": 0.9},
        ]
    }
    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response(payload),
    ) as post:
        adapter = FalAdapter(
            "fal",
            "https://fal.run",
            "fal-ai/birefnet",
            "fal-key",
            tasks=frozenset({VisionTask.OCR}),
        )
        boxes = await adapter.ocr(_png_bytes())

    assert boxes == [
        {
            "text": "Hello",
            "x": 10,
            "y": 20,
            "width": 50,
            "height": 30,
            "confidence": 0.9,
        }
    ]
    assert (
        post.call_args.args[0]
        == "https://fal.run/fal-ai/florence-2-large/ocr-with-region"
    )
    assert post.call_args.kwargs["headers"]["Authorization"] == "Key fal-key"
    assert post.call_args.kwargs["json"]["image_url"].startswith(
        "data:image/png;base64,"
    )


@pytest.mark.asyncio
async def test_fal_adapter_ocr_empty_result_is_valid() -> None:
    """A real OCR response with no text is a successful empty result."""
    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response({"texts": []}),
    ):
        adapter = FalAdapter(
            "fal",
            "https://fal.run",
            "fal-ai/birefnet",
            "fal-key",
            tasks=frozenset({VisionTask.OCR}),
        )
        boxes = await adapter.ocr(_png_bytes())

    assert boxes == []


@pytest.mark.asyncio
async def test_generic_openai_adapter_rejects_ocr() -> None:
    """Generic OpenAI-compatible providers cannot serve OCR without support."""
    adapter = OpenAICompatibleAdapter(
        "openai",
        "https://api.test/v1",
        "image-model",
        "key",
        tasks=frozenset({VisionTask.OCR}),
    )

    with pytest.raises(AdapterError) as exc:
        await adapter.ocr(_png_bytes())

    assert exc.value.reason == SERVICE_ERROR


@pytest.mark.asyncio
async def test_nvidia_adapter_posts_genai_path_and_body() -> None:
    """The genai adapter posts the NVIDIA body shape and decodes artifacts."""
    payload = {
        "artifacts": [
            {
                "base64": base64.b64encode(b"image").decode(),
                "finishReason": "SUCCESS",
            }
        ]
    }
    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response(payload),
    ) as post:
        adapter = NvidiaGenAIAdapter(
            "nvidia",
            "https://ai.api.nvidia.com/v1",
            "black-forest-labs/flux.1-dev",
            "nvapi-test",
        )
        images = await adapter.generate("a cat", 1024, 768, 1)

    assert images == [b"image"]
    assert (
        post.call_args.args[0]
        == "https://ai.api.nvidia.com/v1/genai/black-forest-labs/flux.1-dev"
    )
    body = post.call_args.kwargs["json"]
    assert body["prompt"] == "a cat"
    assert body["width"] == 1024
    assert body["height"] == 768
    assert body["steps"] == 50
    assert isinstance(body["seed"], int)
    assert set(body) == {"prompt", "width", "height", "seed", "steps"}


@pytest.mark.asyncio
async def test_nvidia_adapter_loops_for_multiple_candidates() -> None:
    """Each requested candidate produces its own genai request."""
    payload = {"artifacts": [{"base64": base64.b64encode(b"image").decode()}]}
    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response(payload),
    ) as post:
        adapter = NvidiaGenAIAdapter(
            "nvidia",
            "https://ai.api.nvidia.com/v1",
            "black-forest-labs/flux.1-dev",
            "nvapi-test",
        )
        images = await adapter.generate("a cat", 512, 512, 2)

    assert images == [b"image", b"image"]
    assert post.await_count == 2


@pytest.mark.asyncio
async def test_nvidia_adapter_uses_schnell_steps() -> None:
    """Schnell models use four steps instead of the default fifty."""
    payload = {"artifacts": [{"base64": base64.b64encode(b"image").decode()}]}
    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response(payload),
    ) as post:
        adapter = NvidiaGenAIAdapter(
            "nvidia",
            "https://ai.api.nvidia.com/v1",
            "black-forest-labs/flux.1-schnell",
            "nvapi-test",
        )
        await adapter.generate("a cat", 512, 512, 1)

    assert post.call_args.kwargs["json"]["steps"] == 4


@pytest.mark.asyncio
async def test_nvidia_adapter_klein_omits_forbidden_seed_and_steps() -> None:
    """FLUX.2 / FLUX-3 klein endpoints omit seed and steps forbidden by upstream."""
    raw_png = _png_bytes(64, 64)
    payload = {
        "artifacts": [
            {
                "base64": base64.b64encode(raw_png).decode(),
                "finishReason": "SUCCESS",
            }
        ]
    }
    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response(payload),
    ) as post:
        adapter = NvidiaGenAIAdapter(
            "nvidia",
            "https://ai.api.nvidia.com/v1",
            "black-forest-labs/flux.2-klein-4b",
            "nvapi-test",
        )
        images = await adapter.generate("a red apple", 128, 96, 1)

    assert (
        post.call_args.args[0]
        == "https://ai.api.nvidia.com/v1/genai/black-forest-labs/flux.2-klein-4b"
    )
    assert post.call_args.kwargs["json"] == {
        "prompt": "a red apple",
        "width": 128,
        "height": 96,
    }
    meta, _ = inspect_image_bytes(images[0])
    assert (meta.width, meta.height) == (128, 96)


@pytest.mark.asyncio
async def test_nvidia_adapter_ocr_posts_cv_endpoint_and_reports_provenance() -> None:
    """NvidiaGenAIAdapter routes OCR to /cv/{ocr_model} and normalizes polygons."""
    payload = {
        "data": [
            {
                "index": 0,
                "text_detections": [
                    {
                        "text_prediction": {"text": "NIM OCR", "confidence": 0.97},
                        "bounding_box": {
                            "points": [
                                {"x": 0.1, "y": 0.2},
                                {"x": 0.8, "y": 0.2},
                                {"x": 0.8, "y": 0.6},
                                {"x": 0.1, "y": 0.6},
                            ]
                        },
                    }
                ],
            }
        ]
    }
    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response(payload),
    ) as post:
        adapter = NvidiaGenAIAdapter(
            "nvidia",
            "https://ai.api.nvidia.com/v1",
            "black-forest-labs/flux.2-klein-4b",
            "nvapi-test",
            tasks=frozenset({VisionTask.GENERATE, VisionTask.OCR}),
        )
        result = await CloudAPIProvider(adapters=[adapter], mode="real").run_task(
            VisionTask.OCR, image_data=_png_bytes(200, 100)
        )

    assert (
        post.call_args.args[0]
        == "https://ai.api.nvidia.com/v1/cv/nvidia/nemotron-ocr-v1"
    )
    assert result.source == "cloud:nvidia/nvidia/nemotron-ocr-v1"
    assert result.output == [
        {
            "text": "NIM OCR",
            "x": 20,
            "y": 20,
            "width": 140,
            "height": 40,
            "confidence": 0.97,
        }
    ]


@pytest.mark.asyncio
async def test_nvidia_adapter_rejects_non_generate_tasks() -> None:
    """Non-generation tasks fail without sending a genai request."""
    adapter = NvidiaGenAIAdapter(
        "nvidia",
        "https://ai.api.nvidia.com/v1",
        "black-forest-labs/flux.1-dev",
        "nvapi-test",
    )
    with (
        patch("httpx.AsyncClient.post", new_callable=AsyncMock) as post,
        pytest.raises(AdapterError) as exc,
    ):
        await adapter.remove_background(b"image")

    assert exc.value.reason == SERVICE_ERROR
    post.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 404])
async def test_nvidia_adapter_falls_back_on_denied_request(status: int) -> None:
    """Denied genai requests fall back to mock unless strict mode is on."""
    response = httpx.Response(
        status,
        json={"detail": "denied"},
        request=httpx.Request("POST", "http://test"),
    )
    adapter = NvidiaGenAIAdapter(
        "nvidia",
        "https://ai.api.nvidia.com/v1",
        "black-forest-labs/flux.1-dev",
        "nvapi-test",
    )

    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=response):
        result = await CloudAPIProvider(adapters=[adapter], mode="hybrid").run_task(
            VisionTask.GENERATE, prompt="a cat", width=64, height=64, count=1
        )

    assert result.source == "mock"
    assert result.fallback_reason == SERVICE_ERROR

    with (
        patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=response),
        pytest.raises(ProviderUnavailableError) as exc,
    ):
        await CloudAPIProvider(adapters=[adapter], mode="hybrid", strict=True).run_task(
            VisionTask.GENERATE, prompt="a cat", width=64, height=64, count=1
        )

    assert exc.value.reason == SERVICE_ERROR


def test_invalid_cloud_providers_json_fails_fast(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify malformed provider configuration raises instead of being ignored."""
    monkeypatch.setenv("CLOUD_PROVIDERS", "not-json")
    with pytest.raises(ValueError):
        Settings()


def _routing_adapter(
    name: str,
    tasks: set[VisionTask],
    *,
    result: bytes | list[bytes] | dict[str, bytes] = b"out",
    error: str | None = None,
    retryable: bool = False,
    max_retries: int = 0,
    cost: float = 0.0,
    delay: float = 0.0,
) -> MagicMock:
    """Build a fake adapter declaring exactly the given tasks.

    Returns:
        A mock adapter with async methods for every visual task.
    """
    adapter = MagicMock()
    adapter.name = name
    adapter.model = f"{name}-model"
    adapter.supported_tasks = frozenset(tasks)
    adapter.task_models = {}
    adapter.max_retries = max_retries
    adapter.cost_per_call = cost
    adapter.timeout_for.return_value = 0.05

    async def run(*args: object, **kwargs: object) -> object:
        del args, kwargs
        if delay:
            await asyncio.sleep(delay)
        if error is not None:
            raise AdapterError(error, retryable=retryable)
        return result

    for task in VisionTask:
        setattr(adapter, ADAPTER_METHODS[task], AsyncMock(side_effect=run))
    return adapter


@pytest.mark.asyncio
async def test_task_routing_skips_providers_without_the_task() -> None:
    """A provider that does not declare a task is never called for it."""
    generate_only = _routing_adapter("gen", {VisionTask.GENERATE})
    cutout = _routing_adapter("cut", {VisionTask.REMOVE_BACKGROUND}, result=b"cutout")
    provider = CloudAPIProvider(adapters=[generate_only, cutout], mode="hybrid")

    result = await provider.run_task(VisionTask.REMOVE_BACKGROUND, image_data=b"base")

    assert result.output == b"cutout"
    assert result.source == "cloud:cut/cut-model"
    generate_only.remove_background.assert_not_awaited()


@pytest.mark.asyncio
async def test_task_priority_order_and_fallback() -> None:
    """Declaring providers are attempted in order until one succeeds."""
    broken = _routing_adapter("broken", {VisionTask.INPAINT}, error=REQUEST_FAILED)
    good = _routing_adapter("good", {VisionTask.INPAINT}, result=b"fixed")
    provider = CloudAPIProvider(adapters=[broken, good], mode="hybrid")

    result = await provider.run_task(
        VisionTask.INPAINT, image_data=b"base", mask_data=b"mask", prompt="fix"
    )

    assert result.output == b"fixed"
    assert result.source == "cloud:good/good-model"
    assert result.fallback_reason is None


@pytest.mark.asyncio
async def test_all_providers_fail_uses_mock_with_reason() -> None:
    """The mock provider is the final fallback and reports the last reason."""
    broken = _routing_adapter("broken", {VisionTask.RELIGHT}, error=SERVICE_ERROR)
    base = (await MockVisionProvider(step_delay=0.0).generate_image("base", 32, 32, 1))[
        0
    ]
    provider = CloudAPIProvider(adapters=[broken], mode="hybrid")

    result = await provider.run_task(VisionTask.RELIGHT, image_data=base, prompt="warm")

    assert result.source == "mock"
    assert result.fallback_reason == SERVICE_ERROR
    assert isinstance(result.output, bytes)


@pytest.mark.asyncio
async def test_real_mode_fails_instead_of_mock() -> None:
    """Real mode never returns a mock result when every provider fails."""
    broken = _routing_adapter("broken", {VisionTask.UPSCALE}, error=SERVICE_ERROR)
    provider = CloudAPIProvider(adapters=[broken], mode="real")

    with pytest.raises(ProviderUnavailableError) as exc:
        await provider.run_task(VisionTask.UPSCALE, image_data=b"base", scale=2.0)

    assert exc.value.reason == SERVICE_ERROR


@pytest.mark.asyncio
async def test_strict_mode_disables_mock_fallback() -> None:
    """Strict hybrid mode fails instead of silently using the mock."""
    broken = _routing_adapter("broken", {VisionTask.SEGMENT}, error=SERVICE_ERROR)
    provider = CloudAPIProvider(adapters=[broken], mode="hybrid", strict=True)

    with pytest.raises(ProviderUnavailableError):
        await provider.run_task(
            VisionTask.SEGMENT, image_data=b"base", points=[{"x": 1, "y": 1}]
        )


@pytest.mark.asyncio
async def test_timeout_raises_timeout_error_in_real_mode() -> None:
    """A provider exceeding its timeout fails with a timeout error."""
    slow = _routing_adapter("slow", {VisionTask.REMOVE_BACKGROUND}, delay=0.2)
    provider = CloudAPIProvider(adapters=[slow], mode="real")

    with pytest.raises(ProviderTimeoutError):
        await provider.run_task(VisionTask.REMOVE_BACKGROUND, image_data=b"base")


@pytest.mark.asyncio
async def test_transient_failures_are_retried() -> None:
    """A retryable adapter error is retried up to the configured count."""
    adapter = _routing_adapter(
        "flaky",
        {VisionTask.REMOVE_BACKGROUND},
        error=SERVICE_ERROR,
        retryable=True,
        max_retries=2,
    )
    provider = CloudAPIProvider(adapters=[adapter], mode="real")

    with pytest.raises(ProviderUnavailableError):
        await provider.run_task(VisionTask.REMOVE_BACKGROUND, image_data=b"base")

    assert adapter.remove_background.await_count == 3


@pytest.mark.asyncio
async def test_cost_and_provenance_are_recorded() -> None:
    """The winning adapter's cost and name are returned to the worker."""
    adapter = _routing_adapter(
        "paid", {VisionTask.GENERATE}, result=[b"image"], cost=0.25
    )
    provider = CloudAPIProvider(adapters=[adapter], mode="real")

    result = await provider.run_task(VisionTask.GENERATE, prompt="cup")

    assert result.source == "cloud:paid/paid-model"
    assert result.cost == pytest.approx(0.25)
    assert result.output == [b"image"]


@pytest.mark.asyncio
async def test_attempt_trace_records_retry_then_success() -> None:
    """A timed-out attempt followed by a successful retry is both recorded."""
    adapter = _routing_adapter("flaky", {VisionTask.REMOVE_BACKGROUND}, max_retries=1)
    adapter.remove_background.side_effect = [TimeoutError(), b"cutout"]
    provider = CloudAPIProvider(adapters=[adapter], mode="real")

    result = await provider.run_task(VisionTask.REMOVE_BACKGROUND, image_data=b"base")

    assert [attempt.outcome for attempt in result.attempts] == ["timeout", "succeeded"]
    assert [attempt.ordinal for attempt in result.attempts] == [1, 2]
    assert result.attempts[-1].used is True
    assert result.attempts[0].task == "remove_background"


@pytest.mark.asyncio
async def test_attempt_trace_preserves_failures_on_mock_fallback() -> None:
    """Mock fallback keeps the real failure reasons in the attempt trace."""
    adapter = _routing_adapter(
        "down",
        {VisionTask.REMOVE_BACKGROUND},
        error=SERVICE_ERROR,
        retryable=True,
        max_retries=1,
    )
    provider_mock = MockVisionProvider(step_delay=0.0)
    base = (await provider_mock.generate_image("base", 32, 32, 1))[0]
    provider = CloudAPIProvider(adapters=[adapter], mode="hybrid")

    result = await provider.run_task(VisionTask.REMOVE_BACKGROUND, image_data=base)

    assert result.source == "mock"
    assert result.fallback_reason == SERVICE_ERROR
    assert [attempt.outcome for attempt in result.attempts] == ["failed", "failed"]
    assert all(attempt.used is False for attempt in result.attempts)


def test_mock_mode_never_calls_adapters() -> None:
    """Mock mode is an explicit development switch."""
    adapter = _routing_adapter("paid", {VisionTask.GENERATE}, result=[b"image"])
    provider = CloudAPIProvider(adapters=[adapter], mode="mock")
    assert provider.capabilities()[0]["resolves_to_mock"] is True


def test_capabilities_are_credential_free() -> None:
    """Capability rows list provider names without keys or URLs."""
    adapter = _routing_adapter("paid", {VisionTask.GENERATE}, cost=0.25)
    provider = CloudAPIProvider(adapters=[adapter], mode="hybrid")

    rows = provider.capabilities()
    generate_row = next(row for row in rows if row["task"] == "generate")

    assert generate_row["providers"] == ["paid"]
    assert generate_row["resolves_to_mock"] is False
    assert "https://" not in str(rows)
    assert "key" not in str(rows).lower()


def test_build_adapters_skips_credentialless_and_empty_providers() -> None:
    """Remote providers without credentials and providers with no tasks are skipped."""
    adapters = build_adapters(
        [
            ProviderConfig(name="no-key", base_url="https://a", model="m"),
            ProviderConfig(
                name="no-tasks",
                base_url="https://b",
                model="m",
                api_key="key",
                tasks=[],
            ),
            ProviderConfig(
                name="local",
                base_url="http://127.0.0.1:9000/v1",
                model="m",
            ),
        ]
    )

    assert [adapter.name for adapter in adapters] == ["local"]


def test_provider_config_defaults_to_generation_only() -> None:
    """A provider without an explicit task list serves generation only."""
    config = ProviderConfig(name="p", base_url="https://a", model="m")
    assert config.tasks == [VisionTask.GENERATE]
    assert config.timeout_seconds == pytest.approx(60.0)
    assert config.max_retries == 1
    assert config.cost_per_call == pytest.approx(0.0)


@pytest.mark.asyncio
async def test_remove_background_adapter_posts_image_and_decodes_result() -> None:
    """The cutout adapter forwards a data URI and returns the decoded image."""
    adapter = OpenAICompatibleAdapter(
        "cut",
        "https://api.test/v1",
        "birefnet",
        "key",
        tasks=frozenset({VisionTask.REMOVE_BACKGROUND}),
    )
    image = (await MockVisionProvider(step_delay=0.0).generate_image("x", 16, 16, 1))[0]
    encoded = base64.b64encode(image).decode()

    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response({"image": encoded}),
    ) as post:
        result = await adapter.remove_background(image)

    assert result == image
    payload = post.call_args.kwargs["json"]
    assert payload["image"].startswith("data:image/png;base64,")
    assert payload["model"] == "birefnet"


@pytest.mark.asyncio
async def test_segment_adapter_normalizes_mask_to_alpha_png() -> None:
    """A provider mask is resized and converted to an alpha PNG."""
    adapter = OpenAICompatibleAdapter(
        "sam",
        "https://api.test/v1",
        "sam2",
        "key",
        tasks=frozenset({VisionTask.SEGMENT}),
    )
    source = (await MockVisionProvider(step_delay=0.0).generate_image("x", 40, 30, 1))[
        0
    ]
    raw_mask = pyvips.Image.black(10, 10).new_from_image(255)
    encoded = base64.b64encode(bytes(raw_mask.write_to_buffer(".png"))).decode()

    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response({"mask": encoded}),
    ) as post:
        result = await adapter.segment(source, [{"x": 20, "y": 15}])

    meta, _ = inspect_image_bytes(result)
    assert meta.width == 40
    assert meta.height == 30
    assert meta.has_alpha
    assert post.call_args.kwargs["json"]["points"] == [{"x": 20, "y": 15}]


@pytest.mark.asyncio
async def test_decompose_adapter_returns_both_layers() -> None:
    """The decomposition adapter returns subject and background outputs."""
    adapter = OpenAICompatibleAdapter(
        "split",
        "https://api.test/v1",
        "sam2",
        "key",
        tasks=frozenset({VisionTask.DECOMPOSE_LAYERS}),
    )
    image = (await MockVisionProvider(step_delay=0.0).generate_image("x", 16, 16, 1))[0]
    encoded = base64.b64encode(image).decode()

    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response({"subject": encoded, "background": encoded}),
    ):
        result = await adapter.decompose_layers(image)

    assert set(result) == {"subject", "background"}
    assert result["subject"] == image
    assert result["background"] == image


@pytest.mark.asyncio
async def test_inpaint_adapter_forwards_mask_and_prompt() -> None:
    """The inpaint adapter forwards both image and mask and returns bytes."""
    adapter = OpenAICompatibleAdapter(
        "fill",
        "https://api.test/v1",
        "flux-fill",
        "key",
        tasks=frozenset({VisionTask.INPAINT}),
    )
    image = (await MockVisionProvider(step_delay=0.0).generate_image("x", 16, 16, 1))[0]
    encoded = base64.b64encode(image).decode()

    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response({"image": encoded}),
    ) as post:
        result = await adapter.inpaint(image, image, "a lamp")

    assert result == image
    payload = post.call_args.kwargs["json"]
    assert payload["mask"].startswith("data:image/png;base64,")
    assert payload["prompt"] == "a lamp"


@pytest.mark.asyncio
async def test_relight_adapter_forwards_prompt() -> None:
    """The relight adapter forwards the lighting prompt."""
    adapter = OpenAICompatibleAdapter(
        "light",
        "https://api.test/v1",
        "ic-light",
        "key",
        tasks=frozenset({VisionTask.RELIGHT}),
    )
    image = (await MockVisionProvider(step_delay=0.0).generate_image("x", 16, 16, 1))[0]
    encoded = base64.b64encode(image).decode()

    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response({"image": encoded}),
    ) as post:
        result = await adapter.relight(image, "golden hour")

    assert result == image
    assert post.call_args.kwargs["json"]["prompt"] == "golden hour"


@pytest.mark.asyncio
async def test_upscale_adapter_enforces_requested_dimensions() -> None:
    """The upscale adapter returns exactly the requested output dimensions."""
    adapter = OpenAICompatibleAdapter(
        "up",
        "https://api.test/v1",
        "realesrgan",
        "key",
        tasks=frozenset({VisionTask.UPSCALE}),
    )
    image = (await MockVisionProvider(step_delay=0.0).generate_image("x", 40, 30, 1))[0]
    small = (await MockVisionProvider(step_delay=0.0).generate_image("x", 10, 10, 1))[0]
    encoded = base64.b64encode(small).decode()

    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response({"image": encoded}),
    ) as post:
        result = await adapter.upscale(image, 2.0)

    meta, _ = inspect_image_bytes(result)
    assert meta.width == 80
    assert meta.height == 60
    assert post.call_args.kwargs["json"]["scale"] == pytest.approx(2.0)


def _fal_adapter(
    tasks: set[VisionTask],
    *,
    task_models: dict[VisionTask, str] | None = None,
) -> FalAdapter:
    """Build a fal adapter declaring exactly the given tasks.

    Args:
        tasks: Visual tasks to declare.
        task_models: Optional per-task model overrides.

    Returns:
        Configured fal adapter.
    """
    return FalAdapter(
        "fal",
        "https://fal.run",
        "fal-ai/birefnet",
        "fal-key",
        tasks=frozenset(tasks),
        task_models=task_models,
    )


async def _cutout(width: int, height: int) -> bytes:
    """Build an RGBA cutout for a mocked upstream response.

    Args:
        width: Image width.
        height: Image height.

    Returns:
        RGBA PNG bytes.
    """
    mock = MockVisionProvider(step_delay=0.0)
    base = (await mock.generate_image("x", width, height, 1))[0]
    return await mock.remove_background(base)


def _b64(data: bytes) -> str:
    """Encode bytes as base64 for a mocked JSON response.

    Args:
        data: Raw bytes.

    Returns:
        Base64 string.
    """
    return base64.b64encode(data).decode()


def test_build_adapters_selects_fal_adapter() -> None:
    """A provider declaring the fal protocol uses the fal adapter."""
    adapters = build_adapters(
        [
            ProviderConfig(
                name="fal",
                base_url="https://fal.run",
                model="fal-ai/birefnet",
                api_key="fal-key",
                protocol="fal",
                tasks=[VisionTask.REMOVE_BACKGROUND],
            )
        ]
    )

    assert isinstance(adapters[0], FalAdapter)


def test_fal_adapter_skips_without_credential() -> None:
    """A remote fal provider without a key is never instantiated."""
    adapters = build_adapters(
        [
            ProviderConfig(
                name="fal",
                base_url="https://fal.run",
                model="fal-ai/birefnet",
                protocol="fal",
                tasks=[VisionTask.REMOVE_BACKGROUND],
            )
        ]
    )

    assert adapters == []


def test_default_task_models() -> None:
    """Fal supplies a documented default model for every non-generation task."""
    adapter = _fal_adapter(set(DEFAULT_FAL_TASK_MODELS))

    assert adapter.task_models[VisionTask.REMOVE_BACKGROUND] == "fal-ai/birefnet"
    assert adapter.task_models[VisionTask.SEGMENT] == "fal-ai/sam-3/image"
    assert (
        adapter.task_models[VisionTask.OCR] == "fal-ai/florence-2-large/ocr-with-region"
    )
    assert adapter.task_models[VisionTask.INPAINT] == "fal-ai/flux-pro/v1/fill"
    assert adapter.task_models[VisionTask.RELIGHT] == "fal-ai/iclight-v2"
    assert adapter.task_models[VisionTask.UPSCALE] == "fal-ai/esrgan"
    assert adapter.task_models[VisionTask.DECOMPOSE_LAYERS] == (
        "fal-ai/birefnet+fal-ai/flux-pro/v1/fill"
    )


def test_task_model_override() -> None:
    """An explicit task model overrides only that task."""
    adapter = _fal_adapter(
        {VisionTask.INPAINT, VisionTask.SEGMENT},
        task_models={VisionTask.INPAINT: "fal-ai/lama"},
    )

    assert adapter.task_models[VisionTask.INPAINT] == "fal-ai/lama"
    assert adapter.task_models[VisionTask.SEGMENT] == "fal-ai/sam-3/image"


@pytest.mark.asyncio
async def test_fal_adapter_routes_by_task_model() -> None:
    """Each task posts to its configured model with the fal auth header."""
    adapter = _fal_adapter({VisionTask.REMOVE_BACKGROUND, VisionTask.RELIGHT})
    image = await _cutout(16, 16)
    encoded = _b64(image)

    def fake_post(url: str, **_: object) -> httpx.Response:
        if "iclight" in url:
            return _response({"images": [encoded]})
        return _response({"image": encoded})

    with patch("httpx.AsyncClient.post", side_effect=fake_post) as post:
        await adapter.remove_background(image)
        await adapter.relight(image, "warm studio light")

    urls = [call.args[0] for call in post.call_args_list]
    assert urls == [
        "https://fal.run/fal-ai/birefnet",
        "https://fal.run/fal-ai/iclight-v2",
    ]
    assert post.call_args_list[0].kwargs["headers"]["Authorization"] == "Key fal-key"


@pytest.mark.asyncio
async def test_fal_adapter_error_mapping() -> None:
    """A non-success fal response maps to a safe service error."""
    adapter = _fal_adapter({VisionTask.REMOVE_BACKGROUND})
    image = await _cutout(8, 8)
    response = httpx.Response(
        422, json={"detail": "bad"}, request=httpx.Request("POST", "http://test")
    )

    with (
        patch(
            "httpx.AsyncClient.post", new_callable=AsyncMock, return_value=response
        ) as post,
        pytest.raises(AdapterError) as exc,
    ):
        await adapter.remove_background(image)

    assert exc.value.reason == SERVICE_ERROR
    assert exc.value.retryable is False
    post.assert_called_once()


@pytest.mark.asyncio
async def test_real_task_provenance() -> None:
    """The router reports the task-specific model as provenance."""
    adapter = _fal_adapter({VisionTask.REMOVE_BACKGROUND})
    image = await _cutout(8, 8)

    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response({"image": _b64(image)}),
    ):
        result = await CloudAPIProvider(adapters=[adapter], mode="real").run_task(
            VisionTask.REMOVE_BACKGROUND, image_data=image
        )

    assert result.source == "cloud:fal/fal-ai/birefnet"


@pytest.mark.asyncio
async def test_real_mode_fails_without_task_provider() -> None:
    """Real mode fails instead of fabricating a result with no task provider."""
    provider = CloudAPIProvider(adapters=[], mode="real")

    with pytest.raises(ProviderUnavailableError) as exc:
        await provider.run_task(VisionTask.REMOVE_BACKGROUND, image_data=b"base")

    assert exc.value.reason == CREDENTIALS_MISSING


@pytest.mark.asyncio
async def test_segment_forwards_prompt() -> None:
    """A prompt-only segment request reaches the fal model."""
    adapter = _fal_adapter({VisionTask.SEGMENT})
    source = (await MockVisionProvider(step_delay=0.0).generate_image("x", 40, 30, 1))[
        0
    ]
    raw_mask = pyvips.Image.black(10, 10).new_from_image(255)
    encoded = _b64(bytes(raw_mask.write_to_buffer(".png")))

    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response({"masks": [encoded]}),
    ) as post:
        result = await adapter.segment(source, [], prompt="the red circle")

    meta, _ = inspect_image_bytes(result)
    assert (meta.width, meta.height) == (40, 30)
    assert meta.has_alpha
    payload = post.call_args.kwargs["json"]
    assert payload["prompt"] == "the red circle"
    assert "point_prompts" not in payload


@pytest.mark.asyncio
async def test_segment_forwards_points_and_prompt() -> None:
    """Points are normalized to fal's numeric labels alongside the prompt."""
    adapter = _fal_adapter({VisionTask.SEGMENT})
    source = (await MockVisionProvider(step_delay=0.0).generate_image("x", 20, 20, 1))[
        0
    ]
    raw_mask = pyvips.Image.black(10, 10).new_from_image(255)
    encoded = _b64(bytes(raw_mask.write_to_buffer(".png")))
    points = [
        {"x": 10, "y": 12, "label": "foreground"},
        {"x": 1, "y": 2, "label": "background"},
    ]

    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response({"masks": [encoded]}),
    ) as post:
        await adapter.segment(source, points, prompt="the red circle")

    payload = post.call_args.kwargs["json"]
    assert payload["prompt"] == "the red circle"
    assert payload["point_prompts"] == [
        {"x": 10, "y": 12, "label": 1},
        {"x": 1, "y": 2, "label": 0},
    ]


@pytest.mark.asyncio
async def test_segment_prompt_falls_through() -> None:
    """A provider that cannot honor a prompt is skipped for the next one."""
    unsupported = _routing_adapter("old", {VisionTask.SEGMENT}, error=SERVICE_ERROR)
    supported = _routing_adapter("new", {VisionTask.SEGMENT}, result=b"mask")
    provider = CloudAPIProvider(adapters=[unsupported, supported], mode="real")

    result = await provider.run_task(
        VisionTask.SEGMENT, image_data=b"base", points=[], prompt="cat"
    )

    assert result.output == b"mask"
    assert result.source == "cloud:new/new-model"


@pytest.mark.asyncio
async def test_segment_normalizes_mask_to_source_size() -> None:
    """A small upstream mask is resized to the source dimensions."""
    adapter = _fal_adapter({VisionTask.SEGMENT})
    source = (await MockVisionProvider(step_delay=0.0).generate_image("x", 64, 48, 1))[
        0
    ]
    raw_mask = pyvips.Image.black(7, 9).new_from_image(255)
    encoded = _b64(bytes(raw_mask.write_to_buffer(".png")))

    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response({"masks": [encoded]}),
    ):
        result = await adapter.segment(source, [{"x": 10, "y": 10}])

    meta, _ = inspect_image_bytes(result)
    assert (meta.width, meta.height) == (64, 48)
    assert meta.has_alpha


@pytest.mark.asyncio
async def test_fal_remove_background_normalizes_rgba() -> None:
    """A non-alpha upstream image is resized and given an alpha band."""
    adapter = _fal_adapter({VisionTask.REMOVE_BACKGROUND})
    source = (await MockVisionProvider(step_delay=0.0).generate_image("x", 40, 30, 1))[
        0
    ]
    upstream = (
        await MockVisionProvider(step_delay=0.0).generate_image("c", 10, 10, 1)
    )[0]

    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response({"image": _b64(upstream)}),
    ):
        result = await adapter.remove_background(source)

    meta, _ = inspect_image_bytes(result)
    assert (meta.width, meta.height) == (40, 30)
    assert meta.has_alpha


@pytest.mark.asyncio
async def test_fal_inpaint_forwards_mask_and_prompt() -> None:
    """The fal inpaint body carries image, mask, and prompt."""
    adapter = _fal_adapter({VisionTask.INPAINT})
    source = (await MockVisionProvider(step_delay=0.0).generate_image("x", 20, 20, 1))[
        0
    ]
    raw_mask = pyvips.Image.black(10, 10).new_from_image(255)
    output = (await MockVisionProvider(step_delay=0.0).generate_image("o", 20, 20, 1))[
        0
    ]

    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response({"images": [_b64(output)]}),
    ) as post:
        result = await adapter.inpaint(
            source, bytes(raw_mask.write_to_buffer(".png")), "a lamp"
        )

    payload = post.call_args.kwargs["json"]
    assert payload["prompt"] == "a lamp"
    assert payload["image_url"].startswith("data:image/png;base64,")
    assert payload["mask_url"].startswith("data:image/png;base64,")
    meta, _ = inspect_image_bytes(result)
    assert (meta.width, meta.height) == (20, 20)


@pytest.mark.asyncio
async def test_fal_relight_forwards_prompt() -> None:
    """The fal relight body forwards the lighting prompt."""
    adapter = _fal_adapter({VisionTask.RELIGHT})
    source = (await MockVisionProvider(step_delay=0.0).generate_image("x", 24, 24, 1))[
        0
    ]
    output = (await MockVisionProvider(step_delay=0.0).generate_image("o", 24, 24, 1))[
        0
    ]

    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response({"images": [_b64(output)]}),
    ) as post:
        result = await adapter.relight(source, "golden hour")

    assert post.call_args.kwargs["json"]["prompt"] == "golden hour"
    meta, _ = inspect_image_bytes(result)
    assert (meta.width, meta.height) == (24, 24)


@pytest.mark.asyncio
@pytest.mark.parametrize("scale", [2.0, 4.0])
async def test_fal_upscale_enforces_requested_dimensions(scale: float) -> None:
    """ESRGAN output is fitted to the requested scale factor."""
    adapter = _fal_adapter({VisionTask.UPSCALE})
    source = (await MockVisionProvider(step_delay=0.0).generate_image("x", 40, 30, 1))[
        0
    ]
    upstream = (
        await MockVisionProvider(step_delay=0.0).generate_image("u", 10, 10, 1)
    )[0]

    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        return_value=_response({"image": _b64(upstream)}),
    ) as post:
        result = await adapter.upscale(source, scale)

    meta, _ = inspect_image_bytes(result)
    assert (meta.width, meta.height) == (round(40 * scale), round(30 * scale))
    assert post.call_args.kwargs["json"]["scale"] == pytest.approx(scale)


@pytest.mark.asyncio
async def test_fal_rejects_generate() -> None:
    """Fal never serves text-to-image generation."""
    adapter = _fal_adapter({VisionTask.REMOVE_BACKGROUND})

    with (
        patch("httpx.AsyncClient.post", new_callable=AsyncMock) as post,
        pytest.raises(AdapterError) as exc,
    ):
        await adapter.generate("a cat", 512, 512, 1)

    assert exc.value.reason == SERVICE_ERROR
    post.assert_not_called()


@pytest.mark.asyncio
async def test_decompose_returns_both_layers() -> None:
    """The fal decomposition pipeline returns subject and repaired background."""
    adapter = _fal_adapter({VisionTask.REMOVE_BACKGROUND, VisionTask.INPAINT})
    source = (await MockVisionProvider(step_delay=0.0).generate_image("x", 32, 24, 1))[
        0
    ]
    cutout = await _cutout(32, 24)
    background = (
        await MockVisionProvider(step_delay=0.0).generate_image("b", 32, 24, 1)
    )[0]

    def fake_post(url: str, **_: object) -> httpx.Response:
        if "birefnet" in url:
            return _response({"image": _b64(cutout)})
        return _response({"images": [_b64(background)]})

    with patch("httpx.AsyncClient.post", side_effect=fake_post):
        result = await adapter.decompose_layers(source)

    subject_meta, _ = inspect_image_bytes(result["subject"])
    background_meta, _ = inspect_image_bytes(result["background"])
    assert (subject_meta.width, subject_meta.height) == (32, 24)
    assert subject_meta.has_alpha
    assert (background_meta.width, background_meta.height) == (32, 24)


@pytest.mark.asyncio
async def test_decompose_repairs_background() -> None:
    """The background request carries a mask covering the cutout subject."""
    adapter = _fal_adapter({VisionTask.REMOVE_BACKGROUND, VisionTask.INPAINT})
    source = (await MockVisionProvider(step_delay=0.0).generate_image("x", 32, 24, 1))[
        0
    ]
    cutout = await _cutout(32, 24)
    background = (
        await MockVisionProvider(step_delay=0.0).generate_image("b", 32, 24, 1)
    )[0]

    def fake_post(url: str, **_: object) -> httpx.Response:
        if "birefnet" in url:
            return _response({"image": _b64(cutout)})
        return _response({"images": [_b64(background)]})

    with patch("httpx.AsyncClient.post", side_effect=fake_post) as post:
        await adapter.decompose_layers(source)

    inpaint_payload = post.call_args_list[1].kwargs["json"]
    assert inpaint_payload["prompt"]
    mask_uri = inpaint_payload["mask_url"]
    assert mask_uri.startswith("data:image/png;base64,")
    mask_bytes = base64.b64decode(mask_uri.partition(",")[2])
    mask_image = pyvips.Image.new_from_buffer(mask_bytes, "")
    assert mask_image.extract_band(0).max() == 255
    assert mask_image.extract_band(0).min() == 0


@pytest.mark.asyncio
async def test_decompose_failure_raises() -> None:
    """A failed cutout aborts decomposition instead of returning a partial result."""
    adapter = _fal_adapter({VisionTask.REMOVE_BACKGROUND, VisionTask.INPAINT})
    source = (await MockVisionProvider(step_delay=0.0).generate_image("x", 16, 16, 1))[
        0
    ]
    failure = httpx.Response(500, json={}, request=httpx.Request("POST", "http://test"))

    with (
        patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=failure),
        pytest.raises(AdapterError),
    ):
        await adapter.decompose_layers(source)


@pytest.mark.asyncio
async def test_composite_decompose_layers_combines_remove_background_and_inpaint() -> (
    None
):
    """CloudAPIProvider composes decompose_layers from remove_background + inpaint."""
    source = _png_bytes(32, 24)
    cutout = await _cutout(32, 24)
    background = _png_bytes(32, 24)

    remove_adapter = OpenAICompatibleAdapter(
        "remote-sam",
        "http://172.16.170.135:18791",
        "remote-sam",
        "sam-key",
        tasks=frozenset({VisionTask.REMOVE_BACKGROUND}),
        cost_per_call=0.01,
    )
    inpaint_adapter = OpenAICompatibleAdapter(
        "dashscope",
        "https://dashscope.aliyuncs.com",
        "qwen-image-3.0-pro",
        "ds-key",
        tasks=frozenset({VisionTask.INPAINT}),
        cost_per_call=0.02,
    )
    remove_adapter.remove_background = AsyncMock(return_value=cutout)  # type: ignore[method-assign]
    inpaint_mock = AsyncMock(return_value=background)
    inpaint_adapter.inpaint = inpaint_mock  # type: ignore[method-assign]

    provider = CloudAPIProvider(
        adapters=[remove_adapter, inpaint_adapter],
        mode="real",
    )
    result = await provider.run_task(VisionTask.DECOMPOSE_LAYERS, image_data=source)

    assert isinstance(result.output, dict)
    assert set(result.output) == {"subject", "background"}
    assert result.output["subject"] == cutout
    assert result.output["background"] == background
    assert (
        result.source
        == "cloud:composite(remote-sam/remote-sam+dashscope/qwen-image-3.0-pro)"
    )
    assert result.fallback_reason is None
    assert result.cost == pytest.approx(0.03)
    assert len(result.attempts) == 2

    mask_passed = inpaint_mock.call_args.kwargs["mask_data"]
    mask_img = pyvips.Image.new_from_buffer(mask_passed, "")
    assert (mask_img.width, mask_img.height) == (32, 24)
    assert mask_img.extract_band(0).max() == 255
    assert mask_img.extract_band(0).min() == 0


@pytest.mark.asyncio
async def test_composite_decompose_layers_real_mode_raises_on_step_failure() -> None:
    """In real mode, a composite step failure raises ProviderUnavailableError."""
    source = _png_bytes(16, 16)
    remove_adapter = OpenAICompatibleAdapter(
        "remote-sam",
        "http://172.16.170.135:18791",
        "remote-sam",
        "sam-key",
        tasks=frozenset({VisionTask.REMOVE_BACKGROUND}),
        max_retries=0,
    )
    inpaint_adapter = OpenAICompatibleAdapter(
        "dashscope",
        "https://dashscope.aliyuncs.com",
        "qwen-image-3.0-pro",
        "ds-key",
        tasks=frozenset({VisionTask.INPAINT}),
        max_retries=0,
    )
    remove_adapter.remove_background = AsyncMock(  # type: ignore[method-assign]
        side_effect=AdapterError(SERVICE_ERROR)
    )
    inpaint_mock = AsyncMock(return_value=source)
    inpaint_adapter.inpaint = inpaint_mock  # type: ignore[method-assign]

    provider = CloudAPIProvider(
        adapters=[remove_adapter, inpaint_adapter],
        mode="real",
    )
    with pytest.raises(ProviderUnavailableError):
        await provider.run_task(VisionTask.DECOMPOSE_LAYERS, image_data=source)

    inpaint_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_composite_decompose_layers_hybrid_falls_back_to_mock_on_failure() -> (
    None
):
    """In hybrid mode, composite decompose falls back cleanly to mock on failure."""
    source = _png_bytes(16, 16)
    cutout = await _cutout(16, 16)
    remove_adapter = OpenAICompatibleAdapter(
        "remote-sam",
        "http://172.16.170.135:18791",
        "remote-sam",
        "sam-key",
        tasks=frozenset({VisionTask.REMOVE_BACKGROUND}),
        max_retries=0,
    )
    inpaint_adapter = OpenAICompatibleAdapter(
        "dashscope",
        "https://dashscope.aliyuncs.com",
        "qwen-image-3.0-pro",
        "ds-key",
        tasks=frozenset({VisionTask.INPAINT}),
        max_retries=0,
    )
    remove_adapter.remove_background = AsyncMock(return_value=cutout)  # type: ignore[method-assign]
    inpaint_adapter.inpaint = AsyncMock(  # type: ignore[method-assign]
        side_effect=AdapterError(SERVICE_ERROR)
    )

    provider = CloudAPIProvider(
        adapters=[remove_adapter, inpaint_adapter],
        mode="hybrid",
        strict=False,
    )
    result = await provider.run_task(VisionTask.DECOMPOSE_LAYERS, image_data=source)

    assert result.source == "mock"
    assert result.fallback_reason == SERVICE_ERROR
    assert isinstance(result.output, dict)
    assert {"subject", "background"} <= set(result.output)


@pytest.mark.asyncio
async def test_composite_decompose_layers_not_used_in_mock_mode() -> None:
    """Mock mode bypasses composite decompose adapters entirely."""
    source = _png_bytes(16, 16)
    remove_adapter = OpenAICompatibleAdapter(
        "remote-sam",
        "http://172.16.170.135:18791",
        "remote-sam",
        "sam-key",
        tasks=frozenset({VisionTask.REMOVE_BACKGROUND}),
    )
    inpaint_adapter = OpenAICompatibleAdapter(
        "dashscope",
        "https://dashscope.aliyuncs.com",
        "qwen-image-3.0-pro",
        "ds-key",
        tasks=frozenset({VisionTask.INPAINT}),
    )
    remove_mock = AsyncMock()
    inpaint_mock = AsyncMock()
    remove_adapter.remove_background = remove_mock  # type: ignore[method-assign]
    inpaint_adapter.inpaint = inpaint_mock  # type: ignore[method-assign]

    provider = CloudAPIProvider(
        adapters=[remove_adapter, inpaint_adapter],
        mode="mock",
    )
    result = await provider.run_task(VisionTask.DECOMPOSE_LAYERS, image_data=source)

    assert result.source == "mock"
    remove_mock.assert_not_awaited()
    inpaint_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_remote_sam_prompt_only_segment_raises_prompt_unsupported() -> None:
    """Prompt-only remote-sam raises PromptUnsupportedError without HTTP."""
    source = _png_bytes(16, 16)
    http_called = False

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal http_called
        http_called = True
        return httpx.Response(422)

    adapter = OpenAICompatibleAdapter(
        "remote-sam",
        "http://172.16.170.135:18791",
        "remote-sam",
        "sam-key",
        tasks=frozenset({VisionTask.SEGMENT}),
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    provider = CloudAPIProvider(adapters=[adapter], mode="hybrid", strict=False)

    with pytest.raises(PromptUnsupportedError):
        await provider.run_task(
            VisionTask.SEGMENT,
            image_data=source,
            points=[],
            prompt="the person in the corner",
        )
    assert http_called is False


@pytest.mark.asyncio
async def test_custom_openai_segment_422_on_prompt_only_raises_prompt_unsupported() -> (
    None
):
    """Custom-named OpenAI segment adapter translates HTTP 422 prompt-only rejection."""
    source = _png_bytes(16, 16)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            422,
            json={"detail": "Text prompt segmentation is not supported"},
        )

    adapter = OpenAICompatibleAdapter(
        "custom-sam-endpoint",
        "http://10.0.0.5:18791",
        "sam-vit-b",
        "sam-key",
        tasks=frozenset({VisionTask.SEGMENT}),
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    provider = CloudAPIProvider(adapters=[adapter], mode="hybrid", strict=False)

    with pytest.raises(PromptUnsupportedError):
        await provider.run_task(
            VisionTask.SEGMENT,
            image_data=source,
            points=[],
            prompt="the person in the corner",
        )


@pytest.mark.asyncio
async def test_remote_sam_upscale_enforces_exact_dimensions_and_rgba() -> None:
    """Auto-registered remote-sam serves upscale and preserves RGBA dimensions."""
    rgba_source = bytes(
        pyvips.Image.black(24, 16)
        .new_from_image([40, 120, 220, 128])
        .cast("uchar")
        .write_to_buffer(".png")
    )
    remote_4x = bytes(
        pyvips.Image.black(96, 64)
        .new_from_image([40, 120, 220, 128])
        .cast("uchar")
        .write_to_buffer(".png")
    )
    b64_4x = base64.b64encode(remote_4x).decode("ascii")

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://172.16.170.135:18791/images/upscale"
        return httpx.Response(200, json={"image": b64_4x})

    adapter = OpenAICompatibleAdapter(
        "remote-sam",
        "http://172.16.170.135:18791",
        "remote-sam",
        "sam-key",
        tasks=frozenset({VisionTask.UPSCALE}),
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    result = await CloudAPIProvider(adapters=[adapter], mode="real").run_task(
        VisionTask.UPSCALE,
        image_data=rgba_source,
        scale=2.0,
    )

    assert result.source == "cloud:remote-sam/remote-sam"
    assert isinstance(result.output, bytes)
    meta, _ = inspect_image_bytes(result.output)
    assert (meta.width, meta.height) == (48, 32)
    assert bool(meta.has_alpha) is True


@pytest.mark.asyncio
async def test_inpaint_and_relight_failover_from_dashscope_to_remote_sam() -> None:
    """Inpaint and relight fail over from DashScope to remote-sam without mock."""
    source = _png_bytes(32, 24)
    mask = _png_bytes(32, 24)
    inpainted = _png_bytes(32, 24)
    relighted = _png_bytes(32, 24)

    dashscope = OpenAICompatibleAdapter(
        "dashscope",
        "https://dashscope.aliyuncs.com",
        "qwen-image-3.0-pro",
        "ds-key",
        tasks=frozenset({VisionTask.INPAINT, VisionTask.RELIGHT}),
        max_retries=0,
    )
    dashscope.inpaint = AsyncMock(  # type: ignore[method-assign]
        side_effect=AdapterError(SERVICE_ERROR)
    )
    dashscope.relight = AsyncMock(  # type: ignore[method-assign]
        side_effect=AdapterError(SERVICE_ERROR)
    )

    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if request.url.path == "/images/edits":
            return httpx.Response(
                200, json={"image": base64.b64encode(inpainted).decode("ascii")}
            )
        if request.url.path == "/images/relight":
            return httpx.Response(
                200, json={"image": base64.b64encode(relighted).decode("ascii")}
            )
        return httpx.Response(404)

    remote_sam = OpenAICompatibleAdapter(
        "remote-sam",
        "http://198.51.100.10:18791",
        "remote-sam",
        "sam-key",
        tasks=frozenset({VisionTask.INPAINT, VisionTask.RELIGHT}),
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    provider = CloudAPIProvider(
        adapters=[dashscope, remote_sam],
        mode="hybrid",
        strict=False,
    )
    inpaint_result = await provider.run_task(
        VisionTask.INPAINT,
        image_data=source,
        mask_data=mask,
        prompt="remove object",
    )
    relight_result = await provider.run_task(
        VisionTask.RELIGHT,
        image_data=source,
        prompt="warm golden sunset from left",
    )

    assert inpaint_result.source == "cloud:remote-sam/remote-sam"
    assert inpaint_result.fallback_reason is None
    assert relight_result.source == "cloud:remote-sam/remote-sam"
    assert relight_result.fallback_reason is None
    assert seen_paths == ["/images/edits", "/images/relight"]


@pytest.mark.asyncio
async def test_composite_decompose_layers_uses_remote_sam_only_without_dashscope() -> (
    None
):
    """Without DashScope, remote-sam composes decompose_layers without mock."""
    source = _png_bytes(32, 24)
    cutout = await _cutout(32, 24)
    background = _png_bytes(32, 24)

    remote_sam = OpenAICompatibleAdapter(
        "remote-sam",
        "http://198.51.100.10:18791",
        "remote-sam",
        "sam-key",
        tasks=frozenset(
            {
                VisionTask.SEGMENT,
                VisionTask.REMOVE_BACKGROUND,
                VisionTask.UPSCALE,
                VisionTask.INPAINT,
                VisionTask.RELIGHT,
            }
        ),
        cost_per_call=0.0,
    )
    remote_sam.remove_background = AsyncMock(return_value=cutout)  # type: ignore[method-assign]
    remote_sam.inpaint = AsyncMock(return_value=background)  # type: ignore[method-assign]

    provider = CloudAPIProvider(adapters=[remote_sam], mode="real")
    caps = {row["task"]: row for row in provider.capabilities()}
    assert caps["decompose_layers"]["providers"] == ["remote-sam"]
    assert caps["decompose_layers"]["resolves_to_mock"] is False

    result = await provider.run_task(VisionTask.DECOMPOSE_LAYERS, image_data=source)

    assert isinstance(result.output, dict)
    assert result.output["subject"] == cutout
    assert result.output["background"] == background
    assert (
        result.source == "cloud:composite(remote-sam/remote-sam+remote-sam/remote-sam)"
    )
    assert result.fallback_reason is None
    assert result.cost == pytest.approx(0.0)
