# ruff: file-ignore[ambiguous-unicode-character-string, line-too-long]
"""Commercial export presets and single/batch export request schemas."""

from __future__ import annotations

import re
from typing import Literal, Self
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

RasterExportFormat = Literal["png", "jpeg", "webp"]
ExportFormat = Literal["png", "jpeg", "webp", "psd"]
ExportFitMode = Literal["contain", "cover", "stretch"]
ExportAiUpscale = Literal["none", "2x", "4x"]

_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


class ExportPreset(BaseModel):
    """Read-only commercial platform export specification."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(description="Stable preset identifier")
    platform: str = Field(description="Marketplace or social platform slug")
    name_en: str = Field(description="English display name")
    name_zh: str = Field(description="Simplified Chinese display name")
    description_en: str = Field(description="English preset summary")
    description_zh: str = Field(description="Simplified Chinese preset summary")
    width: int = Field(gt=0, le=8192, description="Target width in pixels")
    height: int = Field(gt=0, le=8192, description="Target height in pixels")
    format: RasterExportFormat = Field(description="Recommended output format")
    quality: int = Field(ge=1, le=100, description="Recommended compression quality")
    fit_mode: ExportFitMode = Field(description="Resize fit mode")
    background_color: str | None = Field(
        default=None,
        description="Optional #RRGGBB flatten background color",
    )


EXPORT_PRESETS: tuple[ExportPreset, ...] = (
    ExportPreset(
        id="amazon_main",
        platform="amazon",
        name_en="Amazon Main Image",
        name_zh="Amazon 主图",
        description_en="2000×2000 JPEG on pure white #FFFFFF background for zoom-ready Amazon listings.",
        description_zh="2000×2000 纯白底（#FFFFFF）JPEG，满足亚马逊主图高清放大规范。",
        width=2000,
        height=2000,
        format="jpeg",
        quality=92,
        fit_mode="contain",
        background_color="#FFFFFF",
    ),
    ExportPreset(
        id="taobao_main",
        platform="taobao",
        name_en="Taobao / Tmall Main",
        name_zh="淘宝 / 天猫主图",
        description_en="800×800 JPEG cover crop on clean #FFFFFF backdrop for Taobao product cards.",
        description_zh="800×800 居中裁切白底 JPEG，适配淘宝与天猫商品主图规格。",
        width=800,
        height=800,
        format="jpeg",
        quality=90,
        fit_mode="cover",
        background_color="#FFFFFF",
    ),
    ExportPreset(
        id="xiaohongshu_3_4",
        platform="xiaohongshu",
        name_en="Xiaohongshu 3:4 Cover",
        name_zh="小红书 3:4 封面",
        description_en="1242×1660 WebP cover crop optimized for vertical Xiaohongshu notes.",
        description_zh="1242×1660 竖版 WebP 封面，适配小红书高点击图文信息流。",
        width=1242,
        height=1660,
        format="webp",
        quality=90,
        fit_mode="cover",
        background_color=None,
    ),
    ExportPreset(
        id="xiaohongshu_1_1",
        platform="xiaohongshu",
        name_en="Xiaohongshu 1:1 Square",
        name_zh="小红书 1:1 方图",
        description_en="1080×1080 WebP square post format for Xiaohongshu carousel feeds.",
        description_zh="1080×1080 方形 WebP，适配小红书方图笔记与轮播详情。",
        width=1080,
        height=1080,
        format="webp",
        quality=90,
        fit_mode="cover",
        background_color=None,
    ),
    ExportPreset(
        id="shopify_hero",
        platform="shopify",
        name_en="Shopify Hero PNG",
        name_zh="Shopify 独立站主图",
        description_en="2048×2048 lossless PNG preserving transparency for Shopify storefronts.",
        description_zh="2048×2048 无损 PNG（保留透明通道），适配 Shopify 独立站高清主图。",
        width=2048,
        height=2048,
        format="png",
        quality=95,
        fit_mode="contain",
        background_color=None,
    ),
)

EXPORT_PRESET_MAP: dict[str, ExportPreset] = {
    preset.id: preset for preset in EXPORT_PRESETS
}


class ExportPresetCatalogResponse(BaseModel):
    """Response payload for GET /api/export/presets."""

    model_config = ConfigDict(extra="forbid")

    presets: list[ExportPreset] = Field(
        description="Built-in commercial export presets in display order"
    )


class SingleExportRequest(BaseModel):
    """Payload specifying single image export formatting and preset parameters."""

    model_config = ConfigDict(extra="forbid")

    format: ExportFormat | None = Field(
        default=None,
        description="Target image format; defaults to preset format or png",
    )
    scale: float = Field(
        default=1.0, ge=0.5, le=4.0, description="Resolution scale multiplier"
    )
    quality: int | None = Field(
        default=None,
        ge=1,
        le=100,
        description="Quality compression factor for JPEG/WebP",
    )
    preset_id: str | None = Field(
        default=None,
        description="Optional built-in commercial export preset identifier",
    )
    target_width: int | None = Field(
        default=None, ge=16, le=8192, description="Optional explicit output width"
    )
    target_height: int | None = Field(
        default=None, ge=16, le=8192, description="Optional explicit output height"
    )
    fit_mode: ExportFitMode | None = Field(
        default=None,
        description="Resize fit mode when target dimensions or preset are set",
    )
    background_color: str | None = Field(
        default=None,
        description="Optional #RRGGBB background color for flattening transparency",
    )
    ai_upscale: ExportAiUpscale = Field(
        default="none",
        description="Optional synchronous AI super-resolution factor (none, 2x, 4x)",
    )

    @field_validator("background_color")
    @classmethod
    def _validate_bg_color(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not _HEX_COLOR_RE.match(cleaned):
            raise ValueError(f"Invalid hex color '{value}'; expected #RRGGBB")
        return cleaned.upper()

    @model_validator(mode="after")
    def _require_paired_target_dimensions(self) -> Self:
        """Require target_width and target_height to be supplied together.

        Returns:
            Validated SingleExportRequest instance.

        Raises:
            ValueError: If only one of target_width or target_height is set.
        """
        if (self.target_width is None) != (self.target_height is None):
            raise ValueError(
                "target_width and target_height must both be provided together"
            )
        return self


class BatchExportRequest(BaseModel):
    """Payload specifying assets or revisions to bundle into a batch ZIP archive."""

    model_config = ConfigDict(extra="forbid")

    asset_ids: list[uuid.UUID] = Field(
        default_factory=list, description="Candidate asset UUIDs to package"
    )
    revision_numbers: list[int] = Field(
        default_factory=list, description="Revision numbers to render and package"
    )
    format: RasterExportFormat = Field(
        default="png", description="Output format in archive"
    )
    quality: int = Field(
        default=90, ge=1, le=100, description="Quality compression for JPEG/WebP"
    )
