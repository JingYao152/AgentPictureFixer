"""Provider routing tests for multi-reference capability gating."""

from __future__ import annotations

from typing import cast
from unittest.mock import AsyncMock, MagicMock
import uuid

import pytest

from app.core.config import settings
from app.models.provider_config import UserProviderConfig
from app.providers.adapters import MultiReferenceUnsupportedError, VisionAdapter
from app.providers.cloud_provider import CloudAPIProvider
from app.providers.tasks import VisionTask
from app.services.crypto_svc import encrypt_secret
from app.services.provider_settings_svc import providers_from_config


def _adapter(
    name: str,
    *,
    reference_tasks: frozenset[VisionTask] = frozenset(),
    output: bytes | list[bytes] = b"image",
) -> MagicMock:
    """Build a protocol-shaped adapter mock.

    Args:
        name: Adapter name reported in provenance.
        reference_tasks: Tasks that accept reference images.
        output: Value returned by generation and inpainting.

    Returns:
        MagicMock configured as a vision adapter.
    """
    adapter = MagicMock()
    adapter.name = name
    adapter.model = f"{name}-model"
    adapter.supported_tasks = frozenset({VisionTask.GENERATE, VisionTask.INPAINT})
    adapter.multi_reference_tasks = reference_tasks
    adapter.task_models = {}
    adapter.max_retries = 0
    adapter.cost_per_call = 0.0
    adapter.timeout_for.return_value = 5.0
    adapter.generate = AsyncMock(
        return_value=output if isinstance(output, list) else [output]
    )
    adapter.inpaint = AsyncMock(
        return_value=output if isinstance(output, bytes) else output[0]
    )
    return adapter


def _provider(adapters: list[MagicMock]) -> CloudAPIProvider:
    """Build a strict real-mode router over the supplied adapters.

    Args:
        adapters: Adapter mocks.

    Returns:
        Provider router in strict real mode.
    """
    typed = [cast("VisionAdapter", adapter) for adapter in adapters]
    return CloudAPIProvider(adapters=typed, mode="real", strict=True)


@pytest.mark.asyncio
async def test_reference_requests_route_only_to_capable_adapters() -> None:
    """Reference images skip adapters that cannot honor them."""
    plain = _adapter("plain")
    capable = _adapter(
        "capable",
        reference_tasks=frozenset({VisionTask.GENERATE}),
        output=[b"conditioned"],
    )

    result = await _provider([plain, capable]).run_task(
        VisionTask.GENERATE,
        prompt="scene",
        width=64,
        height=64,
        count=1,
        reference_images=[b"reference"],
    )

    assert result.output == [b"conditioned"]
    plain.generate.assert_not_called()
    capable.generate.assert_awaited_once()
    assert capable.generate.await_args.kwargs["reference_images"] == [b"reference"]


@pytest.mark.asyncio
async def test_reference_requests_fail_when_no_adapter_supports_them() -> None:
    """Reference images are never silently dropped or routed to the mock."""
    plain = _adapter("plain")

    with pytest.raises(MultiReferenceUnsupportedError) as exc:
        await _provider([plain]).run_task(
            VisionTask.GENERATE,
            prompt="scene",
            width=64,
            height=64,
            count=1,
            reference_images=[b"reference"],
        )

    assert exc.value.task == "generate"
    plain.generate.assert_not_called()


def test_capability_rows_report_multi_reference_support() -> None:
    """Capability discovery exposes per-task reference conditioning."""
    capable = _adapter("capable", reference_tasks=frozenset({VisionTask.GENERATE}))
    rows = {row["task"]: row for row in _provider([capable]).capabilities()}

    assert rows["generate"]["supports_multi_reference"] is True
    assert rows["inpaint"]["supports_multi_reference"] is False


def test_user_fal_byok_never_leaks_to_other_users(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """User A's fal BYOK key serves A only; User B keeps the global fallback."""
    monkeypatch.setattr(settings, "fal_api_key", None)
    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(settings, "openai_base_url", "https://api.openai.com/v1")
    monkeypatch.setattr(settings, "provider_profile", "custom")
    monkeypatch.setattr(settings, "cloud_providers", [])
    config = UserProviderConfig(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        profile="performance",
        encrypted_credentials={"fal": encrypt_secret("user-a-fal-key")},
        model_overrides={},
    )

    providers_a, profile_a = providers_from_config(config)
    fal_a = next(provider for provider in providers_a if provider.name == "fal")

    assert profile_a == "performance"
    assert fal_a.api_key == "user-a-fal-key"

    providers_b, profile_b = providers_from_config(None)

    assert profile_b == "custom"
    assert all(provider.name != "fal" for provider in providers_b)
