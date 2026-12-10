"""Pydantic schemas for canvas visual observation and deterministic diagnostics."""

from __future__ import annotations

from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field


class TextLayoutIssue(BaseModel):
    """Detected boundary overflow or low-contrast issue on a visible text layer."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str = Field(description="Identifier of the affected text layer")
    layer_name: str = Field(description="Display name of the affected text layer")
    issue_type: Literal["out_of_bounds", "low_contrast"] = Field(
        description="Category of detected text layout issue"
    )
    contrast_ratio: float | None = Field(
        default=None,
        ge=0.0,
        description="WCAG luminance contrast ratio when issue_type is low_contrast",
    )
    detail: str = Field(description="Human-readable explanation of the layout issue")


class ImageDiagnostics(BaseModel):
    """Deterministic pyvips pixel statistics and text layout diagnostics."""

    model_config = ConfigDict(extra="forbid")

    mean_luma: float = Field(
        ge=0.0, le=1.0, description="Mean Rec.709 luminance in 0.0..1.0"
    )
    luma_std: float = Field(
        ge=0.0, le=1.0, description="Luminance standard deviation in 0.0..1.0"
    )
    highlight_clip_pct: float = Field(
        ge=0.0,
        le=100.0,
        description="Percentage of pixels with luminance above 0.98",
    )
    shadow_clip_pct: float = Field(
        ge=0.0,
        le=100.0,
        description="Percentage of pixels with luminance below 0.02",
    )
    channel_means: tuple[float, float, float] = Field(
        description="Normalized R, G, B channel means in 0.0..1.0"
    )
    sharpness_score: float = Field(
        ge=0.0, description="Non-negative Laplacian sharpness metric"
    )
    text_layout_issues: list[TextLayoutIssue] = Field(
        default_factory=list,
        description="Detected boundary overflow or low-contrast text issues",
    )

    def to_summary(self) -> str:
        """Format diagnostics into a concise summary block for LLM prompts.

        Returns:
            Compact multi-metric summary string including any text layout issues.
        """
        r_mean, g_mean, b_mean = self.channel_means
        summary = (
            "Image diagnostics: "
            f"luma={self.mean_luma:.2f} (std={self.luma_std:.2f}), "
            f"highlight_clip={self.highlight_clip_pct:.1f}%, "
            f"shadow_clip={self.shadow_clip_pct:.1f}%, "
            f"rgb_means=({r_mean:.2f}, {g_mean:.2f}, {b_mean:.2f}), "
            f"sharpness={self.sharpness_score:.3f}"
        )
        if self.text_layout_issues:
            issues = "; ".join(
                f"{issue.layer_name}({issue.layer_id}): "
                f"{issue.issue_type} - {issue.detail}"
                for issue in self.text_layout_issues
            )
            summary = f"{summary}\nText layout issues: {issues}"
        return summary


class CanvasObservation(BaseModel):
    """Rendered canvas thumbnail, selection metadata, and image diagnostics."""

    model_config = ConfigDict(extra="forbid")

    thumbnail_b64: str | None = Field(
        default=None, description="Base64-encoded JPEG thumbnail of the canvas"
    )
    mime_type: str = Field(
        default="image/jpeg", description="MIME type of the encoded thumbnail"
    )
    width: int | None = Field(
        default=None, ge=1, description="Thumbnail width in pixels"
    )
    height: int | None = Field(
        default=None, ge=1, description="Thumbnail height in pixels"
    )
    diagnostics: ImageDiagnostics | None = Field(
        default=None, description="Deterministic image and text layout diagnostics"
    )
    mask_asset_id: uuid.UUID | None = Field(
        default=None, description="Active selection mask asset UUID if overlaid"
    )
    cached: bool = Field(
        default=False, description="Whether the thumbnail was served from Redis cache"
    )
