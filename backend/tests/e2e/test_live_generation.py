"""Live generation matrix against the configured generation providers."""

from __future__ import annotations

import asyncio
import os
import time

import pytest

from app.core.config import settings
from app.providers.adapters import (
    AdapterError,
    NvidiaGenAIAdapter,
    VisionAdapter,
    build_adapters,
)
from app.providers.tasks import VisionTask
from app.services.image_svc import inspect_image_bytes
from tests.e2e.helpers import LiveBudget, require_heavy

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.getenv("REAL_PROVIDER_SMOKE") != "1",
        reason="Set REAL_PROVIDER_SMOKE=1 to call the configured generation provider",
    ),
]


def _adapter() -> VisionAdapter:
    """Build the highest-priority configured adapter that serves generation.

    Returns:
        Vision adapter selected by provider priority.
    """
    adapters = [
        adapter
        for adapter in build_adapters(settings.image_providers())
        if VisionTask.GENERATE in adapter.supported_tasks
    ]
    if not adapters:
        pytest.skip("No generation provider configured in .env")
    return adapters[0]


def _nvidia_adapter(model: str | None = None) -> NvidiaGenAIAdapter:
    """Build the configured NVIDIA adapter for upstream-specific cases.

    Args:
        model: Optional model override.

    Returns:
        Configured NVIDIA adapter.
    """
    provider = next(
        (
            item
            for item in settings.image_providers()
            if item.protocol == "nvidia-genai" and item.api_key
        ),
        None,
    )
    if provider is None:
        pytest.skip("No nvidia-genai provider configured in .env")
    return NvidiaGenAIAdapter(
        provider.name,
        provider.base_url,
        model or provider.model,
        provider.api_key,
        timeout=provider.timeout_seconds,
    )


def _generate(
    width: int, height: int, count: int, *, adapter: VisionAdapter | None = None
) -> list[bytes]:
    """Generate images through the real adapter, retrying transient errors.

    Args:
        width: Output width.
        height: Output height.
        count: Candidate count.
        adapter: Optional adapter override for upstream-specific cases.

    Returns:
        Decoded image bytes.

    Raises:
        AdapterError: When the upstream rejects the request or keeps failing.
    """
    active = adapter if adapter is not None else _adapter()
    attempt = 0
    while True:
        try:
            return asyncio.run(active.generate("a red apple", width, height, count))
        except AdapterError as exc:
            if not exc.retryable or attempt >= 1:
                raise
            attempt += 1


@pytest.mark.parametrize("size", [768, 1024])
def test_live_generation_square_sizes(size: int, live_budget: LiveBudget) -> None:
    """Square outputs match the requested dimensions."""
    live_budget.charge(2 if size == 1024 else 1)
    images = _generate(size, size, 1)

    assert len(images) == 1
    meta, _ = inspect_image_bytes(images[0])
    assert (meta.width, meta.height) == (size, size)


def test_live_generation_unsupported_size_is_safe(
    live_budget: LiveBudget,
) -> None:
    """NVIDIA rejects 256x256 (<512 min edge) with a safe, non-retryable error.

    While the upstream degrades and returns 422 for every size, this asserts
    the safe error mapping rather than size-specific validation.
    """
    live_budget.charge()
    with pytest.raises(AdapterError) as exc:
        _generate(256, 256, 1, adapter=_nvidia_adapter())

    assert exc.value.reason
    assert exc.value.retryable is False


def test_live_generation_count_two(live_budget: LiveBudget) -> None:
    """Two distinct candidates come back inside the worker budget."""
    live_budget.charge(2)
    started = time.monotonic()
    images = _generate(768, 768, 2)
    elapsed = time.monotonic() - started

    assert len(images) == 2
    assert images[0] != images[1]
    assert elapsed < 300


def test_live_generation_count_four_heavy(live_budget: LiveBudget) -> None:
    """Four candidates fit inside the worker job timeout."""
    require_heavy()
    live_budget.charge(4)
    started = time.monotonic()
    images = _generate(768, 768, 4)
    elapsed = time.monotonic() - started

    assert len(images) == 4
    assert elapsed < 300


def test_live_generation_non_square_heavy(live_budget: LiveBudget) -> None:
    """Non-square requests either match exactly or fail with a safe reason."""
    require_heavy()
    live_budget.charge()
    try:
        images = _generate(1024, 768, 1)
    except AdapterError as exc:
        assert exc.reason
        return

    meta, _ = inspect_image_bytes(images[0])
    assert (meta.width, meta.height) == (1024, 768)


def test_live_generation_schnell_heavy(live_budget: LiveBudget) -> None:
    """The fast klein generation variant generates cleanly within worker bounds."""
    require_heavy()
    live_budget.charge()
    images = _generate(
        768,
        768,
        1,
        adapter=_nvidia_adapter("black-forest-labs/flux-3-image-klein"),
    )

    meta, _ = inspect_image_bytes(images[0])
    assert (meta.width, meta.height) == (768, 768)


def test_live_generation_prompt_boundaries_heavy(live_budget: LiveBudget) -> None:
    """Long and Chinese prompts are accepted by the upstream."""
    require_heavy()
    live_budget.charge(2)
    long_prompt = "a red apple on a white table " * 32
    assert len(long_prompt) <= 1000

    for prompt in (long_prompt, "白色桌面上的一个红苹果"):
        images = asyncio.run(_adapter().generate(prompt, 768, 768, 1))
        meta, _ = inspect_image_bytes(images[0])
        assert (meta.width, meta.height) == (768, 768)
