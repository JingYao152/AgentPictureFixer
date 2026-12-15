"""Tests for the read-only provider capability endpoint."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from fastapi import status
import httpx
import pytest

from app.api.auth import get_current_user
from app.core.config import ProviderConfig, settings
from app.core.database import get_db_session
from app.main import app
from app.providers.local_cv_adapter import local_cv_available
from app.providers.tasks import VisionTask


def _stub_user_settings_db() -> AsyncMock:
    """Return a database double whose user has no BYOK configuration.

    Returns:
        AsyncMock session answering the configuration lookup with None.
    """
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    db.execute.return_value = result
    return db


@pytest.mark.asyncio
async def test_capability_report_is_credential_free(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The report lists serving providers without keys or endpoint URLs."""
    monkeypatch.setattr(
        settings,
        "cloud_providers",
        [
            ProviderConfig(
                name="paid",
                base_url="https://secret.example/v1",
                model="image-model",
                api_key="sk-secret",
                tasks=[VisionTask.GENERATE],
            )
        ],
    )
    monkeypatch.setattr(settings, "provider_profile", "custom")
    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(settings, "openai_base_url", "https://api.openai.com/v1")
    app.dependency_overrides[get_current_user] = lambda: MagicMock()
    app.dependency_overrides[get_db_session] = _stub_user_settings_db

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.get("/api/providers/capabilities")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert body["profile"] == "custom"
    tasks = {row["task"]: row for row in body["tasks"]}
    assert tasks["generate"]["providers"] == ["paid"]
    assert tasks["generate"]["resolves_to_mock"] is False
    assert tasks["segment"]["providers"] == []
    assert tasks["segment"]["resolves_to_mock"] is True
    assert "sk-secret" not in response.text
    assert "secret.example" not in response.text


@pytest.mark.asyncio
async def test_capability_report_marks_mock_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every non-generation task reports its real fal provider."""
    tasks = [
        VisionTask.REMOVE_BACKGROUND,
        VisionTask.SEGMENT,
        VisionTask.DECOMPOSE_LAYERS,
        VisionTask.OCR,
        VisionTask.INPAINT,
        VisionTask.RELIGHT,
        VisionTask.UPSCALE,
    ]
    monkeypatch.setattr(
        settings,
        "cloud_providers",
        [
            ProviderConfig(
                name="fal",
                base_url="https://fal.run",
                model="fal-ai/birefnet",
                api_key="fal-key",
                protocol="fal",
                tasks=tasks,
            )
        ],
    )
    monkeypatch.setattr(settings, "provider_profile", "custom")
    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(settings, "openai_base_url", "https://api.openai.com/v1")
    app.dependency_overrides[get_current_user] = lambda: MagicMock()
    app.dependency_overrides[get_db_session] = _stub_user_settings_db

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.get("/api/providers/capabilities")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == status.HTTP_200_OK
    rows = {row["task"]: row for row in response.json()["tasks"]}
    for task in tasks:
        assert rows[task.value]["providers"] == ["fal"]
        assert rows[task.value]["resolves_to_mock"] is False
    assert rows["generate"]["providers"] == []
    assert rows["generate"]["resolves_to_mock"] is True
    assert rows["ocr"]["providers"] == ["fal"]
    assert rows["ocr"]["resolves_to_mock"] is False
    assert "fal-key" not in response.text
    assert "fal.run" not in response.text


@pytest.mark.asyncio
async def test_capability_report_includes_active_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The report exposes the active profile and its preset providers."""
    monkeypatch.setattr(settings, "provider_profile", "budget")
    monkeypatch.setattr(settings, "dashscope_api_key", "dashscope-key")
    monkeypatch.setattr(settings, "sam_remote_url", None)
    monkeypatch.setattr(settings, "sam_remote_api_key", None)
    monkeypatch.setattr(settings, "cloud_providers", [])
    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(settings, "openai_base_url", "https://api.openai.com/v1")
    app.dependency_overrides[get_current_user] = lambda: MagicMock()
    app.dependency_overrides[get_db_session] = _stub_user_settings_db

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.get("/api/providers/capabilities")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert body["profile"] == "budget"
    rows = {row["task"]: row for row in body["tasks"]}
    assert rows["generate"]["providers"] == ["dashscope"]
    assert rows["inpaint"]["providers"] == ["dashscope"]
    assert "dashscope" in rows["relight"]["providers"]
    assert rows["relight"]["resolves_to_mock"] is False
    assert rows["generate"]["supports_multi_reference"] is True
    assert rows["inpaint"]["supports_multi_reference"] is True
    if local_cv_available():
        assert rows["upscale"]["providers"] == ["local-cv"]
        assert rows["remove_background"]["providers"] == ["local-cv"]
    else:
        assert rows["upscale"]["providers"] == []
        assert rows["upscale"]["resolves_to_mock"] is True
    assert "dashscope-key" not in response.text


@pytest.mark.asyncio
async def test_capability_report_requires_authentication() -> None:
    """The endpoint rejects anonymous callers with the shared error envelope."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/providers/capabilities")

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json()["error_code"] == "auth.required"


@pytest.mark.asyncio
async def test_capability_report_exposes_remote_sam_and_composite_decompose(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Budget + remote-sam reports 6 real tasks including composite decompose."""
    monkeypatch.setattr(settings, "provider_profile", "budget")
    monkeypatch.setattr(settings, "dashscope_api_key", "dashscope-secret-key")
    monkeypatch.setattr(settings, "sam_remote_url", "http://172.16.170.135:18791")
    monkeypatch.setattr(settings, "sam_remote_api_key", "sam-secret-key")
    monkeypatch.setattr(settings, "cloud_providers", [])
    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(settings, "openai_base_url", "https://api.openai.com/v1")
    monkeypatch.setattr(
        "app.providers.local_cv_adapter.local_cv_available", lambda: False
    )
    app.dependency_overrides[get_current_user] = lambda: MagicMock()
    app.dependency_overrides[get_db_session] = _stub_user_settings_db

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.get("/api/providers/capabilities")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == status.HTTP_200_OK
    rows = {row["task"]: row for row in response.json()["tasks"]}
    assert rows["generate"]["providers"] == ["dashscope"]
    assert rows["inpaint"]["providers"] == ["dashscope", "remote-sam"]
    assert rows["relight"]["providers"] == ["dashscope", "remote-sam"]
    assert rows["segment"]["providers"] == ["remote-sam"]
    assert rows["remove_background"]["providers"] == ["remote-sam"]
    assert rows["upscale"]["providers"] == ["remote-sam"]
    assert rows["upscale"]["resolves_to_mock"] is False
    assert rows["decompose_layers"]["providers"] == ["remote-sam", "dashscope"]
    assert rows["decompose_layers"]["resolves_to_mock"] is False
    assert "dashscope-secret-key" not in response.text
    assert "sam-secret-key" not in response.text
    assert "172.16.170.135" not in response.text


@pytest.mark.asyncio
async def test_capability_report_8_of_8_real_without_dashscope_or_local_cv(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mac lite mode without DashScope keeps 8/8 real tasks via remote-sam + NIM."""
    from app.core.config import ProviderConfig
    from app.providers.tasks import VisionTask

    nvidia = ProviderConfig(
        name="nvidia",
        base_url="https://ai.api.nvidia.com/v1",
        model="black-forest-labs/flux.2-klein-4b",
        api_key="nvapi-secret",
        priority=20,
        protocol="nvidia-genai",
        tasks=[VisionTask.GENERATE, VisionTask.OCR],
    )
    monkeypatch.setattr(settings, "provider_profile", "budget")
    monkeypatch.setattr(settings, "dashscope_api_key", None)
    monkeypatch.setattr(settings, "sam_remote_url", "http://198.51.100.10:18791")
    monkeypatch.setattr(settings, "sam_remote_api_key", "sam-secret-key")
    monkeypatch.setattr(settings, "cloud_providers", [nvidia])
    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(settings, "openai_base_url", "https://api.openai.com/v1")
    monkeypatch.setattr(
        "app.providers.local_cv_adapter.local_cv_available", lambda: False
    )
    app.dependency_overrides[get_current_user] = lambda: MagicMock()
    app.dependency_overrides[get_db_session] = _stub_user_settings_db

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.get("/api/providers/capabilities")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == status.HTTP_200_OK
    rows = {row["task"]: row for row in response.json()["tasks"]}
    assert len(rows) == len(VisionTask)
    assert all(row["resolves_to_mock"] is False for row in rows.values())
    assert rows["generate"]["providers"] == ["nvidia"]
    assert rows["ocr"]["providers"] == ["nvidia"]
    assert rows["segment"]["providers"] == ["remote-sam"]
    assert rows["remove_background"]["providers"] == ["remote-sam"]
    assert rows["upscale"]["providers"] == ["remote-sam"]
    assert rows["inpaint"]["providers"] == ["remote-sam"]
    assert rows["relight"]["providers"] == ["remote-sam"]
    assert rows["decompose_layers"]["providers"] == ["remote-sam"]
    assert "nvapi-secret" not in response.text
    assert "sam-secret-key" not in response.text
