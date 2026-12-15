"""Tests for provider profile presets and provider ordering."""

from __future__ import annotations

from app.core.config import ProviderConfig, Settings
from app.providers.adapters import build_adapters
from app.providers.tasks import VisionTask

TEST_KEY = "test-key"


def _nvidia() -> ProviderConfig:
    """Build a credential-bearing NVIDIA generation provider.

    Returns:
        Provider configuration used by the profile tests.
    """
    return ProviderConfig(
        name="nvidia",
        base_url="https://ai.api.nvidia.com/v1",
        model="black-forest-labs/flux.1-dev",
        api_key=TEST_KEY,
        protocol="nvidia-genai",
        tasks=[VisionTask.GENERATE],
    )


def _names(settings: Settings) -> list[str]:
    """Return provider names in configured order.

    Args:
        settings: Settings instance under test.

    Returns:
        Provider names.
    """
    return [provider.name for provider in settings.image_providers()]


def test_custom_profile_keeps_explicit_providers() -> None:
    """Custom profile must not inject budget or performance presets."""
    settings = Settings(
        provider_profile="custom",
        sam_remote_url=None,
        cloud_providers=[_nvidia()],
    )

    assert _names(settings) == ["nvidia", "magpie"]


def test_budget_profile_adds_local_cv_and_dashscope() -> None:
    """Budget profile must add local CV and DashScope providers."""
    settings = Settings(
        provider_profile="budget",
        dashscope_api_key="dashscope-key",
        dashscope_generate_model="qwen-image-2.0",
        sam_remote_url=None,
        cloud_providers=[_nvidia()],
    )
    providers = {provider.name: provider for provider in settings.image_providers()}

    assert set(providers) == {"nvidia", "local-cv", "dashscope", "magpie"}
    assert providers["local-cv"].protocol == "local-cv"
    assert set(providers["local-cv"].tasks) == {
        VisionTask.REMOVE_BACKGROUND,
        VisionTask.SEGMENT,
        VisionTask.OCR,
        VisionTask.DECOMPOSE_LAYERS,
        VisionTask.RELIGHT,
        VisionTask.UPSCALE,
    }
    assert providers["dashscope"].protocol == "dashscope"
    assert set(providers["dashscope"].tasks) == {
        VisionTask.GENERATE,
        VisionTask.INPAINT,
        VisionTask.RELIGHT,
    }
    assert providers["dashscope"].task_models == {
        VisionTask.GENERATE: "qwen-image-2.0",
    }


def test_performance_profile_adds_fal() -> None:
    """Performance profile must add the fal provider for every non-generation task."""
    settings = Settings(
        provider_profile="performance",
        fal_api_key="fal-key",
        sam_remote_url=None,
        cloud_providers=[_nvidia()],
    )
    providers = {provider.name: provider for provider in settings.image_providers()}

    assert set(providers) == {"nvidia", "fal", "magpie"}
    assert providers["fal"].protocol == "fal"
    assert set(providers["fal"].tasks) == {
        VisionTask.REMOVE_BACKGROUND,
        VisionTask.SEGMENT,
        VisionTask.DECOMPOSE_LAYERS,
        VisionTask.OCR,
        VisionTask.INPAINT,
        VisionTask.RELIGHT,
        VisionTask.UPSCALE,
    }


def test_explicit_provider_overrides_same_name_preset() -> None:
    """An explicit provider must replace the preset with the same name."""
    explicit_dashscope = ProviderConfig(
        name="dashscope",
        base_url="https://example.invalid",
        model="custom-edit-model",
        api_key="custom-key",
        protocol="dashscope",
        tasks=[VisionTask.INPAINT],
    )
    settings = Settings(
        provider_profile="budget",
        dashscope_api_key="preset-key",
        cloud_providers=[_nvidia(), explicit_dashscope],
    )
    providers = [
        provider
        for provider in settings.image_providers()
        if provider.name == "dashscope"
    ]

    assert len(providers) == 1
    assert providers[0].model == "custom-edit-model"
    assert providers[0].api_key == "custom-key"


def test_build_adapters_orders_by_priority() -> None:
    """Adapters must be attempted in ascending priority order."""
    low = ProviderConfig(
        name="low",
        base_url="http://127.0.0.1",
        model="low",
        priority=50,
        protocol="openai",
        tasks=[VisionTask.GENERATE],
    )
    high = ProviderConfig(
        name="high",
        base_url="http://127.0.0.1",
        model="high",
        priority=10,
        protocol="openai",
        tasks=[VisionTask.GENERATE],
    )

    adapters = build_adapters([low, high])

    assert [adapter.name for adapter in adapters] == ["high", "low"]


def test_sam_remote_url_auto_registers_remote_sam_provider() -> None:
    """Setting SAM_REMOTE_URL must auto-register remote-sam with OpenAI protocol."""
    settings = Settings(
        provider_profile="custom",
        sam_remote_url="http://172.16.170.135:18791/",
        sam_remote_api_key="sam-key",
        cloud_providers=[],
    )
    providers = {provider.name: provider for provider in settings.image_providers()}

    assert "remote-sam" in providers
    remote_sam = providers["remote-sam"]
    assert remote_sam.protocol == "openai"
    assert remote_sam.base_url == "http://172.16.170.135:18791"
    assert remote_sam.api_key == "sam-key"
    assert remote_sam.tasks == [
        VisionTask.SEGMENT,
        VisionTask.REMOVE_BACKGROUND,
        VisionTask.UPSCALE,
        VisionTask.INPAINT,
        VisionTask.RELIGHT,
    ]
    assert remote_sam.timeout_seconds == 120
    assert remote_sam.priority == 15


def test_remote_sam_inpaint_relight_fall_back_after_cloud_providers() -> None:
    """DashScope (priority=5) and FAL (priority=10) must precede remote-sam (15)."""
    budget_settings = Settings(
        provider_profile="budget",
        dashscope_api_key="ds-key",
        sam_remote_url="http://198.51.100.10:18791",
        sam_remote_api_key="sam-key",
        cloud_providers=[],
    )
    budget_adapters = build_adapters(budget_settings.image_providers())
    budget_inpaint = [
        adapter.name
        for adapter in budget_adapters
        if VisionTask.INPAINT in adapter.supported_tasks
    ]
    budget_relight = [
        adapter.name
        for adapter in budget_adapters
        if VisionTask.RELIGHT in adapter.supported_tasks
    ]
    assert budget_inpaint == ["dashscope", "remote-sam"]
    assert budget_relight[0] == "dashscope"
    assert budget_relight[-1] == "remote-sam"

    perf_settings = Settings(
        provider_profile="performance",
        fal_api_key="fal-key",
        sam_remote_url="http://198.51.100.10:18791",
        sam_remote_api_key="sam-key",
        cloud_providers=[],
    )
    perf_adapters = build_adapters(perf_settings.image_providers())
    perf_inpaint = [
        adapter.name
        for adapter in perf_adapters
        if VisionTask.INPAINT in adapter.supported_tasks
    ]
    perf_relight = [
        adapter.name
        for adapter in perf_adapters
        if VisionTask.RELIGHT in adapter.supported_tasks
    ]
    assert perf_inpaint == ["fal", "remote-sam"]
    assert perf_relight == ["fal", "remote-sam"]


def test_explicit_remote_sam_overrides_auto_registration() -> None:
    """Explicit cloud_providers entry named remote-sam must not be overridden."""
    explicit_remote_sam = ProviderConfig(
        name="remote-sam",
        base_url="http://10.0.0.2:9000",
        model="custom-sam",
        api_key="explicit-key",
        priority=1,
        protocol="openai",
        tasks=[VisionTask.SEGMENT],
        timeout_seconds=45,
    )
    settings = Settings(
        provider_profile="custom",
        sam_remote_url="http://172.16.170.135:18791",
        sam_remote_api_key="env-key",
        cloud_providers=[explicit_remote_sam],
    )
    matches = [
        provider
        for provider in settings.image_providers()
        if provider.name == "remote-sam"
    ]

    assert len(matches) == 1
    assert matches[0].base_url == "http://10.0.0.2:9000"
    assert matches[0].api_key == "explicit-key"
    assert matches[0].tasks == [VisionTask.SEGMENT]


def test_sam_remote_url_empty_does_not_register_remote_sam() -> None:
    """Unset or blank SAM_REMOTE_URL must not register remote-sam."""
    settings = Settings(
        provider_profile="custom",
        sam_remote_url="   ",
        cloud_providers=[],
    )

    assert "remote-sam" not in _names(settings)
