"""Core schema definitions for non-destructive multi-layer canvas documents."""

from __future__ import annotations

from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field

# Hex (#RGB / #RGBA / #RRGGBB / #RRGGBBAA) or rgb()/rgba() functional notation.
FONT_COLOR_PATTERN = (
    r"^(?:#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})"
    r"|rgba?\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}\s*(?:,\s*(?:0|1|0?\.\d+)\s*)?\))$"
)

# Blend modes supported by both Konva and pyvips.
BlendMode = Literal["normal", "multiply", "screen", "overlay", "soft_light"]


class ColorAdjustments(BaseModel):
    """Non-destructive 11-parameter color grading settings rendered via WebGL2."""

    model_config = ConfigDict(extra="forbid")

    exposure: float = Field(default=0.0, ge=-1.0, le=1.0, description="Exposure offset")
    contrast: float = Field(
        default=0.0, ge=-1.0, le=1.0, description="Contrast adjustment"
    )
    highlights: float = Field(
        default=0.0, ge=-1.0, le=1.0, description="Highlights adjustment"
    )
    shadows: float = Field(
        default=0.0, ge=-1.0, le=1.0, description="Shadows adjustment"
    )
    temperature: float = Field(
        default=0.0, ge=-1.0, le=1.0, description="Color temperature (warm/cool)"
    )
    tint: float = Field(
        default=0.0, ge=-1.0, le=1.0, description="Tint (green/magenta)"
    )
    saturation: float = Field(
        default=0.0, ge=-1.0, le=1.0, description="Color saturation"
    )
    vibrance: float = Field(default=0.0, ge=-1.0, le=1.0, description="Smart vibrance")
    sharpen: float = Field(
        default=0.0, ge=0.0, le=1.0, description="Edge sharpening strength"
    )
    clarity: float = Field(
        default=0.0, ge=-1.0, le=1.0, description="Midtone contrast/clarity"
    )
    vignette: float = Field(
        default=0.0, ge=-1.0, le=1.0, description="Corner vignette effect"
    )


class CropBox(BaseModel):
    """Normalized or pixel crop rectangle relative to the layer asset."""

    model_config = ConfigDict(extra="forbid")

    x: float = Field(
        default=0.0, ge=0.0, description="X coordinate of top-left crop corner"
    )
    y: float = Field(
        default=0.0, ge=0.0, description="Y coordinate of top-left crop corner"
    )
    width: float = Field(gt=0.0, description="Width of crop box")
    height: float = Field(gt=0.0, description="Height of crop box")
    aspect_ratio: str | None = Field(
        default=None, description="Preset ratio string (e.g. 1:1, 4:5)"
    )


class Transform2D(BaseModel):
    """Non-destructive affine transform state for a single canvas layer."""

    model_config = ConfigDict(extra="forbid")

    x: float = Field(default=0.0, description="X position offset on canvas")
    y: float = Field(default=0.0, description="Y position offset on canvas")
    scale_x: float = Field(
        default=1.0, gt=0.01, le=20.0, description="Horizontal scale factor"
    )
    scale_y: float = Field(
        default=1.0, gt=0.01, le=20.0, description="Vertical scale factor"
    )
    rotation: float = Field(
        default=0.0, ge=-180.0, le=180.0, description="Rotation in degrees"
    )
    flip_x: bool = Field(
        default=False, description="Whether layer is horizontally flipped"
    )
    flip_y: bool = Field(
        default=False, description="Whether layer is vertically flipped"
    )
    crop: CropBox | None = Field(default=None, description="Optional active crop box")


def generate_layer_id() -> str:
    """Generate a unique random layer identifier with prefix.

    Returns:
        A unique string identifier prefixed with layer_.
    """
    return f"layer_{uuid.uuid4().hex[:8]}"


class LayerNode(BaseModel):
    """Represents an individual raster or OCR text layer in the document tree."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(
        default_factory=generate_layer_id, description="Unique layer identifier"
    )
    name: str = Field(description="Display name of the layer")
    kind: Literal["raster", "text"] = Field(
        default="raster", description="Type of layer node"
    )
    role: Literal["base", "subject", "background", "object", "text", "reference"] = (
        Field(default="base", description="Semantic role of the layer")
    )
    asset_id: uuid.UUID | None = Field(
        default=None, description="Associated asset UUID for raster layers"
    )
    text_content: str | None = Field(
        default=None, description="Content string for text layers"
    )
    font_family: str = Field(
        default="Inter", min_length=1, max_length=100, description="Font family name"
    )
    font_size: int = Field(default=32, gt=0, le=1000, description="Font size in points")
    font_color: str = Field(
        default="#FFFFFF",
        pattern=FONT_COLOR_PATTERN,
        description="Hex or rgba font color",
    )
    visible: bool = Field(default=True, description="Whether the layer is rendered")
    locked: bool = Field(
        default=False, description="Whether the layer is locked against edits"
    )
    opacity: float = Field(
        default=1.0, ge=0.0, le=1.0, description="Layer opacity from 0.0 to 1.0"
    )
    blend_mode: BlendMode = Field(
        default="normal", description="Compositing blend mode against lower layers"
    )
    mask_asset_id: uuid.UUID | None = Field(
        default=None, description="Owned mask asset modulating layer alpha"
    )
    mask_inverted: bool = Field(
        default=False, description="Whether the layer mask alpha is inverted"
    )
    z_index: int = Field(default=0, description="Layer stacking order")
    transform: Transform2D = Field(
        default_factory=Transform2D, description="Affine transform state"
    )
    adjustments: ColorAdjustments = Field(
        default_factory=ColorAdjustments, description="11 color adjustments"
    )
    source_hash: str | None = Field(
        default=None,
        description="Stable hash of source asset and mask for extraction idempotency",
    )
    simulated: bool = Field(
        default=False,
        description="Whether the layer content came from the mock provider",
    )


class LayerDocument(BaseModel):
    """Root JSONB document stored per Revision in PostgreSQL."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = Field(
        default="1.0", description="Schema version identifier"
    )
    canvas_width: int = Field(
        default=1080, gt=0, le=8192, description="Total canvas width in pixels"
    )
    canvas_height: int = Field(
        default=1080, gt=0, le=8192, description="Total canvas height in pixels"
    )
    active_layer_id: str | None = Field(
        default=None, description="Currently selected layer id"
    )
    layers: list[LayerNode] = Field(
        default_factory=lambda: list[LayerNode](),
        description="Ordered layer list from bottom to top",
    )
