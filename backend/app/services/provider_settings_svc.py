"""Resolve per-user BYOK credentials and provider profiles."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import logging
from typing import TYPE_CHECKING, Any, Literal, cast
from urllib.parse import urlsplit
import uuid

import httpx
from sqlalchemy import select

from app.core.config import ProviderConfig, settings
from app.models.provider_config import UserProviderConfig
from app.providers.tasks import VisionTask
from app.services.crypto_svc import decrypt_secret, encrypt_secret

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

ProviderName = Literal["dashscope", "fal", "nvidia", "openai"]
ProviderProfile = Literal["budget", "performance", "custom"]
ProviderSource = Literal["user", "global", "none"]

PROVIDER_NAMES: tuple[ProviderName, ...] = (
    "dashscope",
    "fal",
    "nvidia",
    "openai",
)
PROVIDER_PROFILES: tuple[ProviderProfile, ...] = (
    "budget",
    "performance",
    "custom",
)

_PROBE_TIMEOUT_SECONDS = 8.0


@dataclass(frozen=True, slots=True)
class EffectiveProviderSettings:
    """Effective BYOK state for one user after global fallback."""

    profile: str
    keys: dict[str, str]
    sources: dict[str, ProviderSource]
    models: dict[str, str]
    updated_at: datetime | None


async def load_user_config(
    db: AsyncSession,
    user_id: uuid.UUID,
) -> UserProviderConfig | None:
    """Load the provider configuration row for one user.

    Args:
        db: Active database session.
        user_id: User UUID.

    Returns:
        Stored configuration, or None when the user kept global defaults.
    """
    result = await db.execute(
        select(UserProviderConfig).where(UserProviderConfig.user_id == user_id)
    )
    return result.scalar_one_or_none()


def _user_keys(config: UserProviderConfig | None) -> dict[str, str]:
    """Decrypt the credentials stored by a user.

    Args:
        config: Stored provider configuration, if any.

    Returns:
        Plaintext keys for providers whose ciphertext is still readable.
    """
    if config is None:
        return {}
    keys: dict[str, str] = {}
    for provider, ciphertext in config.encrypted_credentials.items():
        if provider not in PROVIDER_NAMES or not isinstance(ciphertext, str):
            continue
        try:
            keys[provider] = decrypt_secret(ciphertext)
        except ValueError:
            logger.warning(
                "Ignoring undecryptable credential for provider %s", provider
            )
    return keys


def _global_key(provider: str) -> str | None:
    """Return the process-wide credential for a provider.

    Args:
        provider: Provider identifier.

    Returns:
        Configured global key, or None.
    """
    if provider == "dashscope":
        return settings.dashscope_api_key
    if provider == "fal":
        return settings.fal_api_key
    if provider == "openai":
        return settings.openai_api_key
    if provider == "nvidia":
        for config in settings.cloud_providers:
            if config.name == "nvidia" and config.api_key:
                return config.api_key
    return None


def _default_model(provider: str) -> str:
    """Return the model identifier a provider would use by default.

    Args:
        provider: Provider identifier.

    Returns:
        Model name, or an empty string when unknown.
    """
    for config in settings.cloud_providers:
        if config.name == provider:
            return config.model
    if provider == "openai":
        for config in settings.cloud_providers:
            if config.name == "magpie":
                return config.model
        return settings.openai_image_model
    return {
        "dashscope": settings.dashscope_generate_model,
        "fal": "fal-ai/birefnet",
        "nvidia": "black-forest-labs/flux.2-klein-4b",
    }.get(provider, "")


def effective_settings_from_config(
    config: UserProviderConfig | None,
) -> EffectiveProviderSettings:
    """Compute effective credentials, profile, and models for one config.

    Args:
        config: Stored provider configuration, or None for global defaults.

    Returns:
        Effective settings with masked-safe plaintext keys kept in memory only.
    """
    profile = config.profile if config is not None else settings.provider_profile
    if profile not in PROVIDER_PROFILES:
        profile = "custom"
    user_keys = _user_keys(config)
    model_overrides: dict[str, Any] = (
        dict(config.model_overrides) if config is not None else {}
    )
    keys: dict[str, str] = {}
    sources: dict[str, ProviderSource] = {}
    models: dict[str, str] = {}
    for provider in PROVIDER_NAMES:
        user_key = user_keys.get(provider)
        global_key = _global_key(provider)
        if user_key:
            keys[provider] = user_key
            sources[provider] = "user"
        elif global_key:
            keys[provider] = global_key
            sources[provider] = "global"
        else:
            sources[provider] = "none"
        override = model_overrides.get(provider)
        models[provider] = (
            override
            if isinstance(override, str) and override
            else _default_model(provider)
        )
    return EffectiveProviderSettings(
        profile=profile,
        keys=keys,
        sources=sources,
        models=models,
        updated_at=config.updated_at if config is not None else None,
    )


async def effective_provider_settings(
    db: AsyncSession,
    user_id: uuid.UUID,
) -> EffectiveProviderSettings:
    """Compute effective BYOK settings for one user.

    Args:
        db: Active database session.
        user_id: User UUID.

    Returns:
        Effective credentials, profile, and model identifiers.
    """
    return effective_settings_from_config(await load_user_config(db, user_id))


async def update_user_config(
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    profile: str | None,
    credentials: dict[str, str | None],
    models: dict[str, str | None],
) -> UserProviderConfig:
    """Apply a settings update and encrypt newly supplied credentials.

    Args:
        db: Active database session.
        user_id: Owner UUID.
        profile: New provider profile, or None to keep the current value.
        credentials: Plaintext keys by provider; None clears a stored key.
        models: Model overrides by provider; None clears an override.

    Returns:
        The created or updated configuration row.
    """
    config = await load_user_config(db, user_id)
    if config is None:
        config = UserProviderConfig(
            id=uuid.uuid4(),
            user_id=user_id,
            profile="custom",
            encrypted_credentials={},
            model_overrides={},
        )
        db.add(config)
    if profile is not None:
        config.profile = profile
    encrypted = dict(config.encrypted_credentials)
    for provider, plaintext in credentials.items():
        if plaintext:
            encrypted[provider] = encrypt_secret(plaintext)
        else:
            encrypted.pop(provider, None)
    config.encrypted_credentials = encrypted
    overrides = dict(config.model_overrides)
    for provider, model in models.items():
        if model:
            overrides[provider] = model
        else:
            overrides.pop(provider, None)
    config.model_overrides = overrides
    config.updated_at = datetime.now(UTC)
    await db.flush()
    return config


def _profiles_from_config(
    config: UserProviderConfig | None,
) -> tuple[list[ProviderConfig], str, EffectiveProviderSettings]:
    """Build provider configs, applying user keys and profile without mutation.

    Args:
        config: Stored provider configuration, or None.

    Returns:
        Provider configurations, active profile, and effective settings.
    """
    effective = effective_settings_from_config(config)
    base = cast(
        "Any",
        settings.model_copy(
            update={
                "provider_profile": effective.profile,
                "dashscope_api_key": effective.keys.get("dashscope") or None,
                "fal_api_key": effective.keys.get("fal") or None,
                "openai_api_key": effective.keys.get("openai") or None,
            }
        ),
    )
    providers: list[ProviderConfig] = base.image_providers()
    user_keys = _user_keys(config)
    names = {provider.name for provider in providers}
    if user_keys.get("dashscope") and "dashscope" not in names:
        providers.append(
            ProviderConfig(
                name="dashscope",
                base_url=settings.dashscope_base_url,
                model=settings.dashscope_edit_model,
                api_key=user_keys["dashscope"],
                priority=5,
                protocol="dashscope",
                tasks=[
                    VisionTask.GENERATE,
                    VisionTask.INPAINT,
                    VisionTask.RELIGHT,
                ],
                task_models={VisionTask.GENERATE: settings.dashscope_generate_model},
                timeout_seconds=180,
                cost_per_call=0.02,
            )
        )
    if user_keys.get("fal") and "fal" not in names:
        providers.append(
            ProviderConfig(
                name="fal",
                base_url="https://fal.run",
                model="fal-ai/birefnet",
                api_key=user_keys["fal"],
                priority=10,
                protocol="fal",
                tasks=[
                    VisionTask.REMOVE_BACKGROUND,
                    VisionTask.SEGMENT,
                    VisionTask.DECOMPOSE_LAYERS,
                    VisionTask.OCR,
                    VisionTask.INPAINT,
                    VisionTask.RELIGHT,
                    VisionTask.UPSCALE,
                ],
                timeout_seconds=120,
                cost_per_call=0.05,
            )
        )
    if user_keys.get("nvidia") and "nvidia" not in names:
        providers.append(
            ProviderConfig(
                name="nvidia",
                base_url="https://ai.api.nvidia.com/v1",
                model="black-forest-labs/flux.2-klein-4b",
                api_key=user_keys["nvidia"],
                priority=10,
                protocol="nvidia-genai",
                tasks=[VisionTask.GENERATE, VisionTask.OCR],
                timeout_seconds=120,
            )
        )

    raw_overrides: dict[str, Any] = (
        dict(config.model_overrides) if config is not None else {}
    )
    model_targets = {"magpie": "openai"}
    resolved: list[ProviderConfig] = []
    for provider in providers:
        update: dict[str, Any] = {}
        if provider.name in user_keys:
            update["api_key"] = user_keys[provider.name]
        model_key = model_targets.get(provider.name, provider.name)
        override = raw_overrides.get(model_key)
        if isinstance(override, str) and override:
            update["model"] = override
            if (
                provider.name == "dashscope"
                and VisionTask.GENERATE in provider.task_models
            ):
                update["task_models"] = {
                    **provider.task_models,
                    VisionTask.GENERATE: override,
                }
        resolved.append(provider.model_copy(update=update) if update else provider)
    return resolved, effective.profile, effective


def providers_from_config(
    config: UserProviderConfig | None,
) -> tuple[list[ProviderConfig], str]:
    """Build provider configurations for a stored user config.

    Args:
        config: Stored provider configuration, or None.

    Returns:
        Provider configurations and the active profile name.
    """
    providers, profile, _ = _profiles_from_config(config)
    return providers, profile


async def build_user_provider_configs(
    db: AsyncSession,
    user_id: uuid.UUID,
) -> tuple[list[ProviderConfig], str]:
    """Build provider configurations for one user with global fallback.

    Args:
        db: Active database session.
        user_id: User UUID.

    Returns:
        Provider configurations and the active profile name.
    """
    return providers_from_config(await load_user_config(db, user_id))


def _probe_target(provider: str) -> tuple[str, dict[str, str]]:
    """Return the connectivity probe URL and auth header for a provider.

    Args:
        provider: Provider identifier.

    Returns:
        Probe URL and authorization header template.
    """
    if provider == "dashscope":
        return settings.dashscope_base_url.rstrip("/"), {}
    if provider == "fal":
        return "https://fal.run", {"__scheme__": "Key"}
    if provider == "nvidia":
        for config in settings.cloud_providers:
            if config.name == "nvidia":
                base = config.base_url.rstrip("/")
                if urlsplit(base).hostname == "ai.api.nvidia.com":
                    return "https://integrate.api.nvidia.com/v1/models", {}
                return base + "/models", {}
        return "https://integrate.api.nvidia.com/v1/models", {}
    base_url = (settings.openai_base_url or "https://api.openai.com/v1").rstrip("/")
    return f"{base_url}/models", {}


async def probe_provider(
    provider: str,
    api_key: str,
) -> tuple[bool, int | None, str]:
    """Check provider reachability without exposing the credential.

    Args:
        provider: Provider identifier.
        api_key: Effective plaintext credential.

    Returns:
        Reachable flag, HTTP status when one was received, and a safe detail.
    """
    url, options = _probe_target(provider)
    scheme = options.get("__scheme__", "Bearer")
    headers = {"Authorization": f"{scheme} {api_key}"}
    try:
        async with httpx.AsyncClient(
            timeout=_PROBE_TIMEOUT_SECONDS, follow_redirects=True
        ) as client:
            response = await client.get(url, headers=headers)
    except httpx.TimeoutException:
        return False, None, "Request timed out"
    except httpx.HTTPError:
        return False, None, "Connection failed"
    if response.status_code in (401, 403):
        return False, response.status_code, "Credential rejected"
    reachable = response.status_code < 500
    return reachable, response.status_code, f"HTTP {response.status_code}"


__all__ = [
    "PROVIDER_NAMES",
    "PROVIDER_PROFILES",
    "EffectiveProviderSettings",
    "ProviderName",
    "ProviderProfile",
    "build_user_provider_configs",
    "effective_provider_settings",
    "effective_settings_from_config",
    "load_user_config",
    "probe_provider",
    "providers_from_config",
    "update_user_config",
]
