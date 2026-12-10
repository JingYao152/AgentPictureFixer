"""Pydantic schemas for user-scoped Brand Kit CRUD operations."""

from __future__ import annotations

from datetime import datetime
import re
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
MAX_PALETTE_COLORS = 8
MAX_REFERENCE_ASSETS = 4


def _normalize_palette(colors: list[str] | None) -> list[str] | None:
    """Validate and uppercase-normalize a list of #RRGGBB hex colors.

    Args:
        colors: Optional list of hex color strings.

    Returns:
        Normalized list of `#RRGGBB` strings, or None.

    Raises:
        ValueError: If any entry is not a valid 6-digit hex color.
    """
    if colors is None:
        return None
    normalized: list[str] = []
    for raw in colors:
        cleaned = raw.strip()
        if not _HEX_COLOR_RE.match(cleaned):
            raise ValueError(f"Invalid hex color '{raw}'; expected #RRGGBB")
        normalized.append(cleaned.upper())
    return normalized


class CreateBrandKitRequest(BaseModel):
    """Request body for POST /api/brand-kits."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=400)
    logo_asset_id: uuid.UUID | None = Field(default=None)
    palette: list[str] = Field(
        default_factory=list,
        max_length=MAX_PALETTE_COLORS,
        description="Up to 8 #RRGGBB brand colors",
    )
    primary_font: str = Field(default="Inter", min_length=1, max_length=100)
    style_prompt: str = Field(default="", max_length=2000)
    reference_asset_ids: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=MAX_REFERENCE_ASSETS,
        description="Up to 4 owned reference asset UUIDs",
    )

    @field_validator("name", "primary_font")
    @classmethod
    def _validate_non_blank_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be empty or whitespace")
        return cleaned

    @field_validator("palette")
    @classmethod
    def _validate_palette(cls, value: list[str]) -> list[str]:
        return _normalize_palette(value) or []


class UpdateBrandKitRequest(BaseModel):
    """Request body for PATCH /api/brand-kits/{brand_kit_id}."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=400)
    logo_asset_id: uuid.UUID | None = Field(default=None)
    palette: list[str] | None = Field(
        default=None,
        max_length=MAX_PALETTE_COLORS,
        description="Up to 8 #RRGGBB brand colors",
    )
    primary_font: str | None = Field(default=None, min_length=1, max_length=100)
    style_prompt: str | None = Field(default=None, max_length=2000)
    reference_asset_ids: list[uuid.UUID] | None = Field(
        default=None,
        max_length=MAX_REFERENCE_ASSETS,
        description="Up to 4 owned reference asset UUIDs",
    )

    @field_validator("name", "primary_font")
    @classmethod
    def _validate_optional_non_blank_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be empty or whitespace")
        return cleaned

    @field_validator("palette")
    @classmethod
    def _validate_palette(cls, value: list[str] | None) -> list[str] | None:
        return _normalize_palette(value)


class BrandKitResponse(BaseModel):
    """Serialized Brand Kit representation returned by /api/brand-kits."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str
    logo_asset_id: uuid.UUID | None = None
    palette: list[str]
    primary_font: str
    style_prompt: str
    reference_asset_ids: list[uuid.UUID]
    created_at: datetime
    updated_at: datetime
