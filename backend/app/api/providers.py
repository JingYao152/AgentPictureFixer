"""Vision provider capability discovery and per-user BYOK settings."""

from __future__ import annotations

from typing import cast

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.core.database import get_db_session
from app.models.user import User
from app.providers.cloud_provider import CloudAPIProvider
from app.providers.tasks import VisionTask
from app.schemas.errors import ERROR_RESPONSES
from app.schemas.provider_settings import (
    ProviderConnectivityRequest,
    ProviderConnectivityResponse,
    ProviderName,
    ProviderProfile,
    ProviderSettingsEntry,
    ProviderSettingsResponse,
    UpdateProviderSettingsRequest,
)
from app.services.crypto_svc import mask_secret
from app.services.provider_settings_svc import (
    PROVIDER_NAMES,
    EffectiveProviderSettings,
    effective_provider_settings,
    effective_settings_from_config,
    probe_provider,
    update_user_config,
)

router = APIRouter(prefix="/providers", tags=["Providers"], responses=ERROR_RESPONSES)


def _settings_response(
    effective: EffectiveProviderSettings,
) -> ProviderSettingsResponse:
    """Render effective settings with masked credentials.

    Args:
        effective: Effective credentials and profile for one user.

    Returns:
        Response carrying only masked previews.
    """
    entries: list[ProviderSettingsEntry] = []
    for provider in PROVIDER_NAMES:
        key = effective.keys.get(provider)
        entries.append(
            ProviderSettingsEntry(
                provider=cast("ProviderName", provider),
                has_key=bool(key),
                masked_key=mask_secret(key) if key else None,
                source=effective.sources[provider],
                model=effective.models.get(provider) or None,
            )
        )
    return ProviderSettingsResponse(
        profile=cast("ProviderProfile", effective.profile),
        providers=entries,
        updated_at=effective.updated_at,
    )


class ProviderTaskCapability(BaseModel):
    """Credential-free routing status for one visual task."""

    model_config = ConfigDict(extra="forbid")

    task: VisionTask = Field(description="Visual task identifier")
    providers: list[str] = Field(
        description="Provider names declaring the task, in priority order"
    )
    resolves_to_mock: bool = Field(
        description="Whether the task currently resolves to the mock fallback"
    )
    supports_multi_reference: bool = Field(
        description="Whether any serving provider accepts reference images"
    )


class ProviderCapabilitiesResponse(BaseModel):
    """Routing mode and per-task provider availability."""

    model_config = ConfigDict(extra="forbid")

    mode: str = Field(description="Active routing mode: mock, real, or hybrid")
    profile: str = Field(
        description="Active provider profile: budget, performance, or custom"
    )
    tasks: list[ProviderTaskCapability] = Field(
        description="One capability row per supported visual task"
    )


@router.get(
    "/capabilities",
    response_model=ProviderCapabilitiesResponse,
    summary="List available visual tasks and their serving providers",
)
async def get_provider_capabilities(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> ProviderCapabilitiesResponse:
    """Report which providers serve each task without exposing credentials.

    Args:
        current_user: Authenticated user whose BYOK profile applies.
        db: Active database session.

    Returns:
        Routing mode and one capability row per visual task.
    """
    provider = await CloudAPIProvider.for_user(db, current_user.id)
    return ProviderCapabilitiesResponse(
        mode=provider.mode,
        profile=provider.profile,
        tasks=[
            ProviderTaskCapability.model_validate(row)
            for row in provider.capabilities()
        ],
    )


@router.get(
    "/settings",
    response_model=ProviderSettingsResponse,
    summary="Read masked per-user BYOK provider settings",
)
async def get_provider_settings(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> ProviderSettingsResponse:
    """Return the effective profile and masked credentials for the caller.

    Args:
        current_user: Authenticated user.
        db: Active database session.

    Returns:
        Masked provider settings; plaintext keys are never included.
    """
    effective = await effective_provider_settings(db, current_user.id)
    return _settings_response(effective)


@router.put(
    "/settings",
    response_model=ProviderSettingsResponse,
    summary="Store encrypted BYOK credentials and select a provider profile",
)
async def put_provider_settings(
    payload: UpdateProviderSettingsRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> ProviderSettingsResponse:
    """Encrypt submitted credentials and update the caller's provider profile.

    Args:
        payload: Profile and per-provider credential/model updates.
        current_user: Authenticated user.
        db: Active database session.

    Returns:
        Updated masked provider settings.
    """
    credentials = {
        provider: update.api_key
        for provider, update in payload.providers.items()
        if "api_key" in update.model_fields_set
    }
    models = {
        provider: update.model
        for provider, update in payload.providers.items()
        if "model" in update.model_fields_set
    }
    config = await update_user_config(
        db,
        current_user.id,
        profile=payload.profile,
        credentials=credentials,
        models=models,
    )
    await db.commit()
    return _settings_response(effective_settings_from_config(config))


@router.post(
    "/settings/test",
    response_model=ProviderConnectivityResponse,
    summary="Verify connectivity for a configured provider without revealing its key",
)
async def test_provider_settings(
    payload: ProviderConnectivityRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> ProviderConnectivityResponse:
    """Probe one provider using its effective credential.

    Args:
        payload: Provider to verify.
        current_user: Authenticated user.
        db: Active database session.

    Returns:
        Connectivity outcome with no credential material.
    """
    effective = await effective_provider_settings(db, current_user.id)
    api_key = effective.keys.get(payload.provider)
    if not api_key:
        return ProviderConnectivityResponse(
            provider=payload.provider,
            configured=False,
            reachable=False,
            detail="No credential configured for this provider",
        )
    reachable, status_code, detail = await probe_provider(payload.provider, api_key)
    return ProviderConnectivityResponse(
        provider=payload.provider,
        configured=True,
        reachable=reachable,
        status_code=status_code,
        detail=detail,
    )
