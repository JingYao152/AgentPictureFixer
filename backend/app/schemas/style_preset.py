"""Read-only built-in color style preset catalog shared by API and agent."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.layer_doc import ColorAdjustments


class StylePreset(BaseModel):
    """Named color recipe applied as a partial ColorAdjustments patch."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(description="Stable preset identifier")
    name_en: str = Field(description="English display name")
    name_zh: str = Field(description="Simplified Chinese display name")
    adjustments: ColorAdjustments = Field(
        description="Absolute adjustments; fields omitted by the recipe stay unchanged"
    )


class StylePresetCatalogResponse(BaseModel):
    """Built-in preset catalog exposed to the Inspector."""

    model_config = ConfigDict(extra="forbid")

    presets: list[StylePreset] = Field(description="Built-in presets in display order")


STYLE_PRESETS: tuple[StylePreset, ...] = (
    StylePreset(
        id="japanese-fresh",
        name_en="Japanese Fresh",
        name_zh="日系清新",
        adjustments=ColorAdjustments(
            temperature=-0.15,
            saturation=-0.10,
            exposure=0.10,
            highlights=0.20,
            shadows=0.15,
        ),
    ),
    StylePreset(
        id="cinematic",
        name_en="Cinematic",
        name_zh="电影感",
        adjustments=ColorAdjustments(
            contrast=0.30,
            temperature=0.10,
            saturation=-0.15,
            shadows=-0.20,
            vignette=0.40,
        ),
    ),
    StylePreset(
        id="retro-film",
        name_en="Retro Film",
        name_zh="复古胶片",
        adjustments=ColorAdjustments(
            temperature=0.20,
            contrast=0.15,
            saturation=-0.25,
            shadows=0.10,
            vignette=0.30,
        ),
    ),
)


def preset_patch(preset: StylePreset) -> dict[str, float]:
    """Return only the explicitly listed adjustments of a preset.

    Args:
        preset: Built-in preset whose patch should be extracted.

    Returns:
        Mapping of listed ColorAdjustments fields to their absolute values.
    """
    return {
        name: float(value)
        for name, value in preset.adjustments.model_dump(exclude_unset=True).items()
    }
