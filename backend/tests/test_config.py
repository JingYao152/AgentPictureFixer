"""Tests for deployment configuration guards and worker health settings."""

from __future__ import annotations

from typing import Literal

from pydantic import ValidationError
import pytest

from app.core.config import (
    DEFAULT_SECRET_KEY,
    TOOL_DEADLINE_SECONDS,
    Settings,
    tool_deadline_seconds,
)
from app.providers.tasks import VisionTask
from app.worker.worker import WorkerSettings

_SELECTION_EDIT_TOOLS = ("erase_selection", "replace_selection", "inpaint")
_PROCESSING_HEADROOM_SECONDS = 30.0


def _retry_budget(timeout_seconds: float, max_retries: int) -> float:
    """Return the worst-case provider budget for one tool.

    Args:
        timeout_seconds: Per-attempt provider timeout.
        max_retries: Retry count after the first attempt.

    Returns:
        Attempt time, backoff, and local processing headroom in seconds.
    """
    settings = Settings()
    backoff = sum(
        min(
            settings.provider_retry_cap_seconds,
            settings.provider_retry_base_seconds * (2**attempt),
        )
        for attempt in range(max_retries)
    )
    return timeout_seconds * (max_retries + 1) + backoff + _PROCESSING_HEADROOM_SECONDS


def test_production_rejects_default_secret_key() -> None:
    """Production refuses to start with the built-in default secret."""
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings.model_validate({"env": "production", "secret_key": DEFAULT_SECRET_KEY})


def test_production_accepts_explicit_secret_key() -> None:
    """Production starts when SECRET_KEY and non-local STORAGE_PROVIDER are set."""
    settings = Settings.model_validate(
        {
            "env": "production",
            "secret_key": "a" * 64,
            "storage_provider": "s3",
        }
    )

    assert settings.secret_key == "a" * 64
    assert settings.debug is False


def test_production_rejects_local_storage_provider() -> None:
    """Production refuses to start when STORAGE_PROVIDER is local."""
    with pytest.raises(ValidationError, match="STORAGE_PROVIDER"):
        Settings.model_validate(
            {
                "env": "production",
                "secret_key": "a" * 64,
                "storage_provider": "local",
            }
        )


def test_production_forces_debug_false() -> None:
    """Production forces debug=False even when DEBUG=true is supplied."""
    settings = Settings.model_validate(
        {
            "env": "production",
            "secret_key": "a" * 64,
            "storage_provider": "r2",
            "debug": True,
        }
    )

    assert settings.debug is False


def test_development_accepts_default_secret_key() -> None:
    """Local development keeps working with the built-in default."""
    settings = Settings.model_validate({"env": "development"})

    assert settings.secret_key == DEFAULT_SECRET_KEY


def test_worker_publishes_health_heartbeat_every_minute() -> None:
    """The worker heartbeat stays within the health-check window."""
    assert WorkerSettings.health_check_interval == 60


def test_selection_edit_deadlines_cover_the_budget_provider_budget() -> None:
    """Selection edits outlast DashScope's 180s timeout with one retry."""
    budget = _retry_budget(180.0, 1)

    for tool_name in _SELECTION_EDIT_TOOLS:
        deadline = tool_deadline_seconds(tool_name)
        assert deadline >= budget, (tool_name, deadline, budget)
        assert deadline == 420


def test_async_deadlines_stay_below_the_arq_job_timeout() -> None:
    """No per-tool deadline can outlive the ARQ backstop."""
    job_timeout = Settings().worker_job_timeout_seconds

    for tool_name, deadline in TOOL_DEADLINE_SECONDS.items():
        assert deadline < job_timeout, tool_name


@pytest.mark.parametrize("profile", ["budget", "performance"])
def test_configured_providers_fit_the_selection_edit_deadline(
    profile: Literal["budget", "performance"],
) -> None:
    """Every configured inpaint provider can finish its retries in time."""
    provider_settings = Settings(provider_profile=profile)
    inpaint_providers = [
        provider
        for provider in provider_settings.image_providers()
        if VisionTask.INPAINT in provider.tasks
    ]

    assert inpaint_providers
    for provider in inpaint_providers:
        timeout = provider.task_timeouts.get(
            VisionTask.INPAINT, provider.timeout_seconds
        )
        budget = _retry_budget(timeout, provider.max_retries)
        for tool_name in _SELECTION_EDIT_TOOLS:
            assert tool_deadline_seconds(tool_name) >= budget, (
                provider.name,
                tool_name,
                budget,
            )


@pytest.mark.asyncio
async def test_health_live_and_ready_probes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Liveness stays 200 while readiness reflects dependency and shutdown state."""
    import asyncio
    from typing import Any, cast

    from fastapi import status
    import httpx

    from app import main as main_mod

    async def _ok_pg() -> str:
        await asyncio.sleep(0)
        return "ok"

    async def _ok_redis(label: str) -> str:
        _ = label
        await asyncio.sleep(0)
        return "ok"

    async def _fail_redis(label: str) -> str:
        await asyncio.sleep(0)
        return "error" if label == "cache" else "ok"

    monkeypatch.setattr(main_mod, "_probe_postgres", _ok_pg)
    monkeypatch.setattr(main_mod, "_probe_redis", _ok_redis)
    main_mod.app.state.shutdown_event = asyncio.Event()

    transport = httpx.ASGITransport(app=cast("Any", main_mod.app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        live = await client.get("/api/health/live")
        assert live.status_code == status.HTTP_200_OK
        assert live.json() == {"status": "ok"}

        ready = await client.get("/api/health/ready")
        assert ready.status_code == status.HTTP_200_OK
        assert ready.json() == {
            "status": "ready",
            "checks": {
                "postgres": "ok",
                "redis_queue": "ok",
                "redis_cache": "ok",
            },
        }

        # Dependency failure -> 503 identifying failing check, liveness still 200.
        monkeypatch.setattr(main_mod, "_probe_redis", _fail_redis)
        unhealthy = await client.get("/api/health/ready")
        assert unhealthy.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert unhealthy.json()["checks"]["redis_cache"] == "error"
        assert (await client.get("/api/health/live")).status_code == status.HTTP_200_OK

        # Shutdown event set -> 503 draining immediately.
        monkeypatch.setattr(main_mod, "_probe_redis", _ok_redis)
        main_mod.app.state.shutdown_event.set()
        draining = await client.get("/api/health/ready")
        assert draining.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert draining.json()["status"] == "shutting_down"
        assert (await client.get("/api/health/live")).status_code == status.HTTP_200_OK
        main_mod.app.state.shutdown_event.clear()


def test_sam_remote_url_auto_registered_adapter_respects_priority_order() -> None:
    """Auto-registered remote-sam is built and ordered in ascending priority."""
    from app.providers.adapters import build_adapters

    cfg = Settings(
        provider_profile="budget",
        dashscope_api_key="ds-key",
        sam_remote_url="http://172.16.170.135:18791",
        sam_remote_api_key="sam-key",
        openai_api_key=None,
        openai_base_url="http://127.0.0.1:3425/v1",
        cloud_providers=[],
    )
    adapters = build_adapters(cfg.image_providers())
    names = [adapter.name for adapter in adapters]

    assert "dashscope" in names
    assert "remote-sam" in names
    assert "magpie" in names
    assert names.index("dashscope") < names.index("remote-sam") < names.index("magpie")


def test_sam_remote_url_covers_inpaint_and_relight_without_dashscope_key() -> None:
    """Without DashScope key, remote-sam still serves inpaint and relight."""
    from app.core.config import ProviderConfig
    from app.providers.adapters import build_adapters
    from app.providers.tasks import VisionTask

    nvidia = ProviderConfig(
        name="nvidia",
        base_url="https://ai.api.nvidia.com/v1",
        model="black-forest-labs/flux.2-klein-4b",
        api_key="nvapi-test",
        priority=20,
        protocol="nvidia-genai",
        tasks=[VisionTask.GENERATE, VisionTask.OCR],
    )
    cfg = Settings(
        provider_profile="budget",
        dashscope_api_key=None,
        sam_remote_url="http://198.51.100.10:18791",
        sam_remote_api_key="sam-key",
        openai_api_key=None,
        openai_base_url="https://api.openai.com/v1",
        cloud_providers=[nvidia],
    )
    adapters = build_adapters(cfg.image_providers())
    by_name = {adapter.name: adapter for adapter in adapters}

    assert "dashscope" not in by_name
    assert "remote-sam" in by_name
    assert {
        VisionTask.SEGMENT,
        VisionTask.REMOVE_BACKGROUND,
        VisionTask.UPSCALE,
        VisionTask.INPAINT,
        VisionTask.RELIGHT,
    }.issubset(by_name["remote-sam"].supported_tasks)
