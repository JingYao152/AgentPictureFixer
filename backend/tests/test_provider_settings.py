"""Tests for per-user BYOK settings, masking, and connectivity checks."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock
import uuid

from fastapi import FastAPI, status
import httpx
import pytest

from app.api.auth import get_current_user
from app.api.providers import router
from app.core.config import settings
from app.core.database import get_db_session
from app.models.provider_config import UserProviderConfig
from app.models.user import User
from app.providers.tasks import VisionTask
from app.services.crypto_svc import decrypt_secret, encrypt_secret
from app.services.provider_settings_svc import providers_from_config


def _config(
    user_id: uuid.UUID,
    *,
    profile: str = "budget",
    keys: dict[str, str] | None = None,
    models: dict[str, str] | None = None,
) -> UserProviderConfig:
    """Build a stored provider configuration with encrypted credentials.

    Args:
        user_id: Owning user UUID.
        profile: Provider profile name.
        keys: Plaintext credentials by provider.
        models: Model overrides by provider.

    Returns:
        Unsaved configuration entity.
    """
    now = datetime.now(UTC)
    return UserProviderConfig(
        id=uuid.uuid4(),
        user_id=user_id,
        profile=profile,
        encrypted_credentials={
            provider: encrypt_secret(key) for provider, key in (keys or {}).items()
        },
        model_overrides=models or {},
        created_at=now,
        updated_at=now,
    )


def _db_returning(config: UserProviderConfig | None) -> AsyncMock:
    """Build a database double returning one stored configuration.

    Args:
        config: Configuration the lookup should return.

    Returns:
        AsyncMock session.
    """
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = config
    db.execute.return_value = result
    return db


@pytest.mark.asyncio
async def test_read_settings_masks_user_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """GET returns a masked preview and never the stored plaintext key."""
    monkeypatch.setattr(settings, "dashscope_api_key", None)
    monkeypatch.setattr(settings, "fal_api_key", None)
    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(settings, "cloud_providers", [])
    user_id = uuid.uuid4()
    user = User(id=user_id, email="{{EMAIL_5k2m9x1p}}", created_at=datetime.now(UTC))
    config = _config(user_id, keys={"dashscope": "sk-secret-1234"})

    test_app = FastAPI()
    test_app.include_router(router)
    test_app.dependency_overrides[get_current_user] = lambda: user
    test_app.dependency_overrides[get_db_session] = lambda: _db_returning(config)

    transport = httpx.ASGITransport(app=cast("Any", test_app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/providers/settings")

    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert body["profile"] == "budget"
    rows = {row["provider"]: row for row in body["providers"]}
    assert rows["dashscope"]["has_key"] is True
    assert rows["dashscope"]["masked_key"] == "sk-****1234"
    assert rows["dashscope"]["source"] == "user"
    assert rows["fal"]["has_key"] is False
    assert "sk-secret-1234" not in response.text


@pytest.mark.asyncio
async def test_save_settings_encrypts_and_clears(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PUT encrypts new keys and an empty key clears the stored credential."""
    monkeypatch.setattr(settings, "dashscope_api_key", None)
    monkeypatch.setattr(settings, "fal_api_key", None)
    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(settings, "cloud_providers", [])
    user_id = uuid.uuid4()
    user = User(id=user_id, email="{{EMAIL_c9d4h7rq}}", created_at=datetime.now(UTC))

    state: dict[str, UserProviderConfig | None] = {"config": None}

    def execute_side_effect(*_args: object, **_kwargs: object) -> MagicMock:
        result = MagicMock()
        result.scalar_one_or_none.return_value = state["config"]
        return result

    def add_side_effect(instance: object) -> None:
        if isinstance(instance, UserProviderConfig):
            state["config"] = instance

    mock_db = AsyncMock()
    mock_db.execute.side_effect = execute_side_effect
    mock_db.add = MagicMock()
    mock_db.add.side_effect = add_side_effect

    test_app = FastAPI()
    test_app.include_router(router)
    test_app.dependency_overrides[get_current_user] = lambda: user
    test_app.dependency_overrides[get_db_session] = lambda: mock_db

    transport = httpx.ASGITransport(app=cast("Any", test_app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        saved = await client.put(
            "/providers/settings",
            json={
                "profile": "performance",
                "providers": {"fal": {"api_key": "unittestkeyalpha"}},
            },
        )
        assert saved.status_code == status.HTTP_200_OK
        rows = {row["provider"]: row for row in saved.json()["providers"]}
        assert saved.json()["profile"] == "performance"
        assert rows["fal"]["has_key"] is True
        assert rows["fal"]["masked_key"] == "uni****lpha"
        assert "unittestkeyalpha" not in saved.text

        stored = state["config"]
        assert stored is not None
        assert stored.encrypted_credentials["fal"] != "unittestkeyalpha"
        assert decrypt_secret(stored.encrypted_credentials["fal"]) == "unittestkeyalpha"

        cleared = await client.put(
            "/providers/settings",
            json={"providers": {"fal": {"api_key": ""}}},
        )
        assert cleared.status_code == status.HTTP_200_OK
        cleared_rows = {row["provider"]: row for row in cleared.json()["providers"]}
        assert cleared_rows["fal"]["has_key"] is False
        assert "fal" not in stored.encrypted_credentials


@pytest.mark.asyncio
async def test_connectivity_check_never_returns_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /settings/test probes the provider and reports no credential."""
    user_id = uuid.uuid4()
    user = User(id=user_id, email="{{EMAIL_2t6v8j3n}}", created_at=datetime.now(UTC))
    config = _config(user_id, keys={"nvidia": "nvapi-secret-abcd"})

    async def fake_probe(provider: str, api_key: str) -> tuple[bool, int | None, str]:
        await asyncio.sleep(0)
        assert provider == "nvidia"
        assert api_key == "nvapi-secret-abcd"
        return True, 200, "HTTP 200"

    monkeypatch.setattr("app.api.providers.probe_provider", fake_probe)
    monkeypatch.setattr(settings, "dashscope_api_key", None)
    monkeypatch.setattr(settings, "fal_api_key", None)
    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(settings, "cloud_providers", [])

    test_app = FastAPI()
    test_app.include_router(router)
    test_app.dependency_overrides[get_current_user] = lambda: user
    test_app.dependency_overrides[get_db_session] = lambda: _db_returning(config)

    transport = httpx.ASGITransport(app=cast("Any", test_app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/providers/settings/test", json={"provider": "nvidia"}
        )

    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert body == {
        "provider": "nvidia",
        "configured": True,
        "reachable": True,
        "status_code": 200,
        "detail": "HTTP 200",
    }
    assert "nvapi-secret-abcd" not in response.text

    empty_app = FastAPI()
    empty_app.include_router(router)
    empty_app.dependency_overrides[get_current_user] = lambda: user
    empty_app.dependency_overrides[get_db_session] = lambda: _db_returning(None)
    empty_transport = httpx.ASGITransport(app=cast("Any", empty_app))
    async with httpx.AsyncClient(
        transport=empty_transport, base_url="http://test"
    ) as client:
        empty = await client.post(
            "/providers/settings/test", json={"provider": "dashscope"}
        )

    assert empty.status_code == status.HTTP_200_OK
    assert empty.json()["configured"] is False
    assert empty.json()["reachable"] is False


def test_providers_from_config_preserves_dashscope_edit_model_and_byok_relight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Default budget DashScope keeps edit model; BYOK DashScope declares RELIGHT."""
    monkeypatch.setattr(settings, "provider_profile", "budget")
    monkeypatch.setattr(settings, "dashscope_api_key", "global-ds-key")
    monkeypatch.setattr(settings, "dashscope_generate_model", "qwen-image-2.0")
    monkeypatch.setattr(settings, "dashscope_edit_model", "qwen-image-3.0-pro")
    monkeypatch.setattr(settings, "cloud_providers", [])

    default_providers, _ = providers_from_config(None)
    ds_default = next(p for p in default_providers if p.name == "dashscope")
    assert ds_default.model == "qwen-image-3.0-pro"
    assert ds_default.task_models[VisionTask.GENERATE] == "qwen-image-2.0"
    assert VisionTask.RELIGHT in ds_default.tasks

    user_id = uuid.uuid4()
    custom_byok = _config(
        user_id,
        profile="custom",
        keys={"dashscope": "user-ds-key"},
        models={"dashscope": "qwen-image-3.0-pro-override"},
    )
    byok_providers, _ = providers_from_config(custom_byok)
    ds_byok = next(p for p in byok_providers if p.name == "dashscope")
    assert ds_byok.model == "qwen-image-3.0-pro-override"
    assert ds_byok.task_models[VisionTask.GENERATE] == "qwen-image-3.0-pro-override"
    assert VisionTask.RELIGHT in ds_byok.tasks

    nv_byok_cfg = _config(
        user_id,
        profile="custom",
        keys={"nvidia": "nvapi-user-key"},
    )
    nv_providers, _ = providers_from_config(nv_byok_cfg)
    nv_byok = next(p for p in nv_providers if p.name == "nvidia")
    assert nv_byok.model == "black-forest-labs/flux.2-klein-4b"
    assert set(nv_byok.tasks) == {VisionTask.GENERATE, VisionTask.OCR}
