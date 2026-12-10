"""Parameter schemas and specification definitions for all 28 editing tools."""

from __future__ import annotations

from typing import Literal, Self
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.layer_doc import FONT_COLOR_PATTERN, BlendMode, ColorAdjustments
from app.tools.registry import ToolCategory, ToolExecutionMode, ToolSpec, tool_registry

# ==============================================================================
# 1. Parameter Schemas for SYNC_DOCUMENT Tools (01 - 17)
# ==============================================================================


class CropCanvasParams(BaseModel):
    """Parameters for cropping the document canvas."""

    model_config = ConfigDict(extra="forbid")

    width: int = Field(gt=0, le=8192, description="Target canvas width in pixels")
    height: int = Field(gt=0, le=8192, description="Target canvas height in pixels")
    x: int = Field(default=0, description="Horizontal crop origin offset")
    y: int = Field(default=0, description="Vertical crop origin offset")


class FlipParams(BaseModel):
    """Parameters for horizontal or vertical flipping."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str | None = Field(
        default=None, description="Target layer ID, or active layer if omitted"
    )


class RotateLayerParams(BaseModel):
    """Parameters for layer rotation."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str = Field(description="Target layer ID")
    angle: float = Field(ge=-180.0, le=180.0, description="Rotation angle in degrees")


class ScaleLayerParams(BaseModel):
    """Parameters for layer scaling."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str = Field(description="Target layer ID")
    scale_x: float = Field(default=1.0, gt=0.0, le=10.0, description="Horizontal scale")
    scale_y: float = Field(default=1.0, gt=0.0, le=10.0, description="Vertical scale")


class MoveLayerParams(BaseModel):
    """Parameters for moving layer coordinates."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str = Field(description="Target layer ID")
    dx: int = Field(default=0, description="Horizontal delta translation in pixels")
    dy: int = Field(default=0, description="Vertical delta translation in pixels")


class AdjustColorParams(ColorAdjustments):
    """Parameters for 11 non-destructive color adjustments."""

    layer_id: str = Field(description="Target layer ID")


class LayerTargetParams(BaseModel):
    """Generic single-layer target parameters."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str = Field(description="Target layer ID")


class SetOpacityParams(BaseModel):
    """Parameters for setting layer opacity."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str = Field(description="Target layer ID")
    opacity: float = Field(ge=0.0, le=1.0, description="Normalized opacity 0.0 to 1.0")


class ToggleVisibilityParams(BaseModel):
    """Parameters for toggling layer visibility."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str = Field(description="Target layer ID")
    visible: bool | None = Field(default=None, description="Explicit visibility state")


class ReorderLayerParams(BaseModel):
    """Parameters for moving layer order."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str = Field(description="Target layer ID")
    direction: Literal["up", "down", "top", "bottom"] = Field(
        description="Stacking order direction"
    )


class AddTextLayerParams(BaseModel):
    """Parameters for creating a text layer."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(default="", max_length=2000, description="Text content")
    font_family: str = Field(
        default="Inter", min_length=1, max_length=100, description="Font family name"
    )
    font_size: int = Field(default=32, gt=0, le=1000, description="Font size in points")
    font_color: str = Field(
        default="#FFFFFF", pattern=FONT_COLOR_PATTERN, description="Hex or rgba color"
    )
    x: float = Field(default=0.0, description="Layer X position on canvas")
    y: float = Field(default=0.0, description="Layer Y position on canvas")
    name: str | None = Field(
        default=None, max_length=100, description="Optional layer display name"
    )


class UpdateTextLayerParams(BaseModel):
    """Parameters for updating an existing text layer."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str = Field(min_length=1, description="Target text layer ID")
    text: str | None = Field(default=None, max_length=2000, description="Text content")
    font_family: str | None = Field(
        default=None, min_length=1, max_length=100, description="Font family name"
    )
    font_size: int | None = Field(
        default=None, gt=0, le=1000, description="Font size in points"
    )
    font_color: str | None = Field(
        default=None, pattern=FONT_COLOR_PATTERN, description="Hex or rgba color"
    )


class RevertRevisionParams(BaseModel):
    """Parameters for reverting the canvas to a prior revision."""

    model_config = ConfigDict(extra="forbid")

    target_revision_number: int | None = Field(
        default=None,
        ge=0,
        description=(
            "Optional revision number to revert to; omits to undo the last edit"
        ),
    )


class SetBlendModeParams(BaseModel):
    """Parameters for setting a layer's compositing blend mode."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str = Field(min_length=1, description="Target layer ID")
    blend_mode: BlendMode = Field(description="Compositing blend mode")


class ApplyLayerMaskParams(BaseModel):
    """Parameters for binding, inverting, or clearing a layer alpha mask."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str = Field(min_length=1, description="Target layer ID")
    mask_asset_id: uuid.UUID | None = Field(
        default=None, description="Owned mask asset UUID to bind"
    )
    clear: bool = Field(default=False, description="Clear the layer mask")
    inverted: bool = Field(default=False, description="Invert mask alpha")

    @model_validator(mode="after")
    def _require_mask_target(self) -> Self:
        """Require exactly one of a mask asset or an explicit clear.

        Returns:
            Validated instance.

        Raises:
            ValueError: The parameters are contradictory or incomplete.
        """
        if self.clear and self.mask_asset_id is not None:
            raise ValueError("clear and mask_asset_id are mutually exclusive")
        if not self.clear and self.mask_asset_id is None:
            raise ValueError("mask_asset_id is required unless clear is true")
        return self


# ==============================================================================
# 2. Parameter Schemas for ASYNC_WORKER Tools (16 - 26)
# ==============================================================================


class RemoveBackgroundParams(BaseModel):
    """Parameters for AI background removal."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str | None = Field(
        default=None, description="Target layer ID to remove background from"
    )


class DecomposeLayersParams(BaseModel):
    """Parameters for multi-layer decomposition."""

    model_config = ConfigDict(extra="forbid")

    source_asset_id: uuid.UUID | None = Field(
        default=None, description="Asset UUID to decompose into layers"
    )
    include_text: bool = Field(
        default=False,
        description="Extract editable text layers with OCR and remove original text",
    )


class ExtractObjectParams(BaseModel):
    """Parameters for extracting a segmented object to a new layer."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str = Field(min_length=1, description="Source layer ID")
    prompt: str | None = Field(
        default=None, max_length=1000, description="Optional text hint"
    )
    mask_asset_id: uuid.UUID | None = Field(
        default=None, description="Optional pre-existing mask asset UUID"
    )


class SelectRegionParams(BaseModel):
    """Parameters for prompt-based region selection."""

    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(
        min_length=1, max_length=1000, description="Text prompt describing region"
    )
    layer_id: str | None = Field(
        default=None, min_length=1, description="Target layer ID"
    )


class EraseSelectionParams(BaseModel):
    """Parameters for object removal and background fill."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str = Field(description="Target layer ID")
    mask_asset_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Optional mask asset UUID defining erase zone; "
            "uses active or upstream selection when omitted"
        ),
    )
    prompt: str | None = Field(
        default=None,
        max_length=1000,
        description=(
            "Optional description of the object to remove or the removal intent; "
            "passed to the inpainting provider"
        ),
    )


class ReplaceSelectionParams(BaseModel):
    """Parameters for generative inpainting within selection."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str = Field(description="Target layer ID")
    mask_asset_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Optional mask asset UUID defining redraw zone; "
            "uses active or upstream selection when omitted"
        ),
    )
    prompt: str = Field(min_length=1, description="Prompt guiding inpainting")
    reference_layer_ids: list[str] = Field(
        default_factory=list,
        max_length=4,
        description="Canvas layer IDs whose pixels condition the edit (up to 4)",
    )


class GenerateImageParams(BaseModel):
    """Parameters for text-to-image generation."""

    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, description="Text prompt for image synthesis")
    width: int = Field(default=1024, gt=0, le=4096, description="Output width")
    height: int = Field(default=1024, gt=0, le=4096, description="Output height")
    count: int = Field(default=1, ge=1, le=8, description="Number of images")
    reference_layer_ids: list[str] = Field(
        default_factory=list,
        max_length=4,
        description="Canvas layer IDs passed as visual references (up to 4)",
    )


class ReplaceBackgroundParams(BaseModel):
    """Parameters for smart background replacement."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str = Field(description="Foreground subject layer ID")
    prompt: str = Field(min_length=1, description="Prompt for new background scene")
    reference_layer_ids: list[str] = Field(
        default_factory=list,
        max_length=4,
        description="Canvas layer IDs passed as style or content references (up to 4)",
    )


class RelightParams(BaseModel):
    """Parameters for scene relighting."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str | None = Field(
        default=None, description="Target layer ID, or active layer if omitted"
    )
    prompt: str = Field(
        default="studio lighting",
        min_length=1,
        max_length=1000,
        description="Lighting description",
    )


class UpscaleParams(BaseModel):
    """Parameters for super-resolution upscaling."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str | None = Field(
        default=None, description="Target layer ID, or active layer if omitted"
    )
    scale: float = Field(default=2.0, ge=1.0, le=4.0, description="Upscale factor")


class OutpaintUpscaleParams(BaseModel):
    """Parameters for generative outpainting and upscaling."""

    model_config = ConfigDict(extra="forbid")

    target_width: int = Field(gt=0, le=8192, description="Target canvas width")
    target_height: int = Field(gt=0, le=8192, description="Target canvas height")
    scale: float = Field(default=2.0, ge=1.0, le=4.0, description="Upscale factor")
    prompt: str | None = Field(default=None, description="Optional outpaint context")

    @model_validator(mode="after")
    def validate_scaled_bounds(self) -> Self:
        """Enforce maximum canvas limit on scaled outpaint dimensions.

        Returns:
            Validated instance.

        Raises:
            ValueError: If target width or height scaled exceeds 8192 pixels.
        """
        if (
            self.target_width * self.scale > 8192
            or self.target_height * self.scale > 8192
        ):
            raise ValueError(
                "Scaled outpaint dimensions must not exceed maximum canvas size of 8192"
            )
        return self


class ReplaceTextRegionParams(BaseModel):
    """Parameters for erasing a text region and inserting an editable text layer."""

    model_config = ConfigDict(extra="forbid")

    layer_id: str | None = Field(
        default=None, description="Target raster layer ID; defaults to active/base"
    )
    target_text: str | None = Field(
        default=None,
        max_length=500,
        description="Text substring to locate via OCR when bbox/mask are omitted",
    )
    replacement_text: str = Field(
        min_length=1,
        max_length=500,
        description="New text content placed as an editable text layer",
    )
    mask_asset_id: uuid.UUID | None = Field(
        default=None,
        description="Optional owned binary mask asset UUID localizing the text region",
    )
    bbox: list[int] | None = Field(
        default=None,
        min_length=4,
        max_length=4,
        description="Optional explicit [x, y, width, height] bounding box in pixels",
    )
    font_family: str | None = Field(
        default=None, max_length=100, description="Optional override font family"
    )
    font_color: str | None = Field(
        default=None,
        pattern=r"^#[0-9A-Fa-f]{6}$",
        description="Optional override #RRGGBB text color",
    )
    font_size: int | None = Field(
        default=None, ge=8, le=300, description="Optional override font size in px"
    )
    preserve_style: bool = Field(
        default=True,
        description="Sample text color and estimate font size from source pixels",
    )

    @field_validator("font_family")
    @classmethod
    def _validate_font_family(cls, value: str | None) -> str | None:
        """Reject whitespace-only font_family overrides and strip outer spaces.

        Args:
            value: Optional font family override string.

        Returns:
            Stripped font family name, or None if omitted.

        Raises:
            ValueError: If value contains only whitespace.
        """
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("font_family must not be empty or whitespace")
        return cleaned

    @model_validator(mode="after")
    def _require_localization_source(self) -> ReplaceTextRegionParams:
        """Ensure replacement_text is non-blank and a localization hint exists.

        Returns:
            Validated ReplaceTextRegionParams instance.

        Raises:
            ValueError: If replacement_text is blank, no localization hint is
                provided, or bbox dimensions <= 0.
        """
        if not self.replacement_text.strip():
            raise ValueError("replacement_text must not be empty or whitespace")
        self.replacement_text = self.replacement_text.strip()
        has_text = bool(self.target_text and self.target_text.strip())
        has_mask = self.mask_asset_id is not None
        has_bbox = self.bbox is not None
        if not (has_text or has_mask or has_bbox):
            raise ValueError(
                "replace_text_region requires at least one of target_text, "
                "mask_asset_id, or bbox"
            )
        if self.bbox is not None and (self.bbox[2] <= 0 or self.bbox[3] <= 0):
            raise ValueError("bbox width and height must be positive integers")
        return self


# ==============================================================================
# 3. Registration of All 29 Tools
# ==============================================================================

ALL_TOOLS: list[tuple[str, ToolCategory, ToolExecutionMode, str, type[BaseModel]]] = [
    # 01 - 17 SYNC_DOCUMENT
    (
        "crop_canvas",
        "geometry",
        "SYNC_DOCUMENT",
        "Crop canvas dimensions",
        CropCanvasParams,
    ),
    (
        "flip_horizontal",
        "geometry",
        "SYNC_DOCUMENT",
        "Flip layer or canvas horizontally",
        FlipParams,
    ),
    (
        "flip_vertical",
        "geometry",
        "SYNC_DOCUMENT",
        "Flip layer or canvas vertically",
        FlipParams,
    ),
    (
        "rotate_layer",
        "geometry",
        "SYNC_DOCUMENT",
        "Rotate layer by angle in degrees",
        RotateLayerParams,
    ),
    (
        "scale_layer",
        "geometry",
        "SYNC_DOCUMENT",
        "Scale layer dimensions proportionally",
        ScaleLayerParams,
    ),
    (
        "move_layer",
        "geometry",
        "SYNC_DOCUMENT",
        "Translate layer by dx and dy pixels",
        MoveLayerParams,
    ),
    (
        "adjust_color",
        "color",
        "SYNC_DOCUMENT",
        "Adjust 11 color parameters",
        AdjustColorParams,
    ),
    (
        "reset_color",
        "color",
        "SYNC_DOCUMENT",
        "Reset all 11 color adjustments to zero",
        LayerTargetParams,
    ),
    (
        "set_layer_opacity",
        "layer",
        "SYNC_DOCUMENT",
        "Set layer opacity between 0.0 and 1.0",
        SetOpacityParams,
    ),
    (
        "toggle_layer_visibility",
        "layer",
        "SYNC_DOCUMENT",
        "Toggle layer visibility state",
        ToggleVisibilityParams,
    ),
    (
        "reorder_layer",
        "layer",
        "SYNC_DOCUMENT",
        "Move layer order up, down, top, or bottom",
        ReorderLayerParams,
    ),
    (
        "delete_layer",
        "layer",
        "SYNC_DOCUMENT",
        "Delete target layer from document tree",
        LayerTargetParams,
    ),
    (
        "add_text_layer",
        "text",
        "SYNC_DOCUMENT",
        "Create a text layer with content, font, size, and color",
        AddTextLayerParams,
    ),
    (
        "update_text_layer",
        "text",
        "SYNC_DOCUMENT",
        "Update an existing text layer's content, font, size, or color",
        UpdateTextLayerParams,
    ),
    (
        "set_blend_mode",
        "layer",
        "SYNC_DOCUMENT",
        "Set a layer's compositing blend mode",
        SetBlendModeParams,
    ),
    (
        "apply_layer_mask",
        "layer",
        "SYNC_DOCUMENT",
        "Bind, invert, or clear a non-destructive layer alpha mask",
        ApplyLayerMaskParams,
    ),
    (
        "revert_revision",
        "layer",
        "SYNC_DOCUMENT",
        "Revert canvas to a prior revision or undo the last edit",
        RevertRevisionParams,
    ),
    # 18 - 28 ASYNC_WORKER
    (
        "remove_background",
        "segmentation",
        "ASYNC_WORKER",
        "Remove background preserving foreground subject",
        RemoveBackgroundParams,
    ),
    (
        "decompose_layers",
        "layer",
        "ASYNC_WORKER",
        "Decompose into subject and background; optionally extract OCR text layers",
        DecomposeLayersParams,
    ),
    (
        "extract_object_to_layer",
        "segmentation",
        "ASYNC_WORKER",
        "Extract segmented object into separate new layer",
        ExtractObjectParams,
    ),
    (
        "select_region_by_prompt",
        "segmentation",
        "ASYNC_WORKER",
        "Create selection mask guided by text prompt",
        SelectRegionParams,
    ),
    (
        "erase_selection",
        "inpaint",
        "ASYNC_WORKER",
        "Erase masked object and inpaint background",
        EraseSelectionParams,
    ),
    (
        "replace_selection",
        "inpaint",
        "ASYNC_WORKER",
        "Inpaint new content into masked selection",
        ReplaceSelectionParams,
    ),
    (
        "generate_image",
        "generate",
        "ASYNC_WORKER",
        "Synthesize images from text prompt",
        GenerateImageParams,
    ),
    (
        "replace_background",
        "generate",
        "ASYNC_WORKER",
        "Replace background with newly generated scene",
        ReplaceBackgroundParams,
    ),
    (
        "outpaint_and_upscale",
        "generate",
        "ASYNC_WORKER",
        "Outpaint canvas boundaries and upscale 2x-4x",
        OutpaintUpscaleParams,
    ),
    (
        "relight",
        "color",
        "ASYNC_WORKER",
        "Relight the scene from a lighting prompt",
        RelightParams,
    ),
    (
        "upscale",
        "generate",
        "ASYNC_WORKER",
        "Upscale the active layer by a scale factor",
        UpscaleParams,
    ),
    (
        "replace_text_region",
        "text",
        "ASYNC_WORKER",
        "Erase a text region via OCR or bbox and insert an editable text layer",
        ReplaceTextRegionParams,
    ),
]


def register_all_tools() -> None:
    """Register all 29 unified editing tools into the global ToolRegistry."""
    for name, category, mode, desc, schema in ALL_TOOLS:
        spec = ToolSpec(
            name=name,
            category=category,
            execution_mode=mode,
            description=desc,
            params_schema=schema,
        )
        tool_registry.register(spec)


# Auto-register on import
register_all_tools()
