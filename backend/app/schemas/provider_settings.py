"""Provider BYOK settings request and response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ProviderName = Literal["dashscope", "fal", "nvidia", "openai"]
ProviderProfile = Literal["budget", "performance", "custom"]


class ProviderCredentialUpdate(BaseModel):
    """Credential and model override for one provider."""

    model_config = ConfigDict(extra="forbid")

    api_key: str | None = Field(
        default=None,
        max_length=512,
        description="Plaintext API key; an empty string clears the stored key",
    )
    model: str | None = Field(
        default=None,
        max_length=200,
        description="Optional model identifier override; empty clears it",
    )


class UpdateProviderSettingsRequest(BaseModel):
    """Payload for storing BYOK credentials and selecting a profile."""

    model_config = ConfigDict(extra="forbid")

    profile: ProviderProfile | None = Field(
        default=None, description="Provider routing profile"
    )
    providers: dict[ProviderName, ProviderCredentialUpdate] = Field(
        default_factory=dict,
        description="Per-provider credential and model updates",
    )


class ProviderSettingsEntry(BaseModel):
    """Masked view of one provider's effective configuration."""

    model_config = ConfigDict(extra="forbid")

    provider: ProviderName = Field(description="Provider identifier")
    has_key: bool = Field(description="Whether an effective credential exists")
    masked_key: str | None = Field(
        default=None, description="Masked credential preview, never the full key"
    )
    source: Literal["user", "global", "none"] = Field(
        description="Where the effective credential comes from"
    )
    model: str | None = Field(default=None, description="Effective model identifier")


class ProviderSettingsResponse(BaseModel):
    """Effective BYOK settings for the authenticated user."""

    model_config = ConfigDict(extra="forbid")

    profile: ProviderProfile = Field(description="Active provider profile")
    providers: list[ProviderSettingsEntry] = Field(
        description="One masked entry per supported provider"
    )
    updated_at: datetime | None = Field(
        default=None, description="Last settings update timestamp"
    )


class ProviderConnectivityRequest(BaseModel):
    """Payload selecting the provider to verify."""

    model_config = ConfigDict(extra="forbid")

    provider: ProviderName = Field(description="Provider identifier to verify")


class ProviderConnectivityResponse(BaseModel):
    """Connectivity test outcome without credential material."""

    model_config = ConfigDict(extra="forbid")

    provider: ProviderName = Field(description="Provider identifier")
    configured: bool = Field(description="Whether an effective credential exists")
    reachable: bool = Field(description="Whether the provider endpoint responded")
    status_code: int | None = Field(
        default=None, description="HTTP status returned by the provider, if any"
    )
    detail: str = Field(description="Credential-free outcome description")
