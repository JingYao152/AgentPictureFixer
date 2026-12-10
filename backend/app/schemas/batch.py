"""Pydantic schemas for multi-image batch processing pipelines."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.layer_doc import ColorAdjustments
from app.schemas.style_preset import STYLE_PRESETS

MAX_BATCH_ITEMS = 20
MAX_BATCH_STEPS = 5

BatchStepType = Literal[
    "remove_background",
    "replace_background",
    "apply_style_preset",
    "adjust_color",
    "resize_aspect",
    "upscale",
]

BatchAspectRatio = Literal["1:1", "4:5", "9:16", "16:9", "4:3"]

BATCH_ASPECT_DIMENSIONS: dict[BatchAspectRatio, tuple[int, int]] = {
    "1:1": (1080, 1080),
    "4:5": (1080, 1350),
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "4:3": (1440, 1080),
}

_VALID_PRESET_IDS: frozenset[str] = frozenset(p.id for p in STYLE_PRESETS)


class BatchStepSpec(BaseModel):
    """Single ordered operation executed on every image in a batch."""

    model_config = ConfigDict(extra="forbid")

    step_type: BatchStepType = Field(description="Pipeline operation identifier")
    prompt: str | None = Field(
        default=None,
        max_length=400,
        description="Background scene description for replace_background",
    )
    preset_id: str | None = Field(
        default=None,
        description="Built-in style preset ID for apply_style_preset",
    )
    adjustments: ColorAdjustments | None = Field(
        default=None,
        description="Explicit color adjustments for adjust_color",
    )
    aspect_ratio: BatchAspectRatio | None = Field(
        default=None,
        description="Target aspect ratio for resize_aspect",
    )
    scale: float | None = Field(
        default=None,
        ge=1.5,
        le=4.0,
        description="Super-resolution scale factor for upscale",
    )

    @model_validator(mode="after")
    def _validate_step_params(self) -> BatchStepSpec:
        """Ensure step-specific required fields are valid.

        Returns:
            The validated BatchStepSpec instance.

        Raises:
            ValueError: If a required step parameter is missing or invalid.
        """
        if self.step_type == "replace_background":
            if not (self.prompt and self.prompt.strip()):
                raise ValueError("replace_background requires a non-empty prompt")
        elif self.step_type == "apply_style_preset":
            if not self.preset_id or self.preset_id not in _VALID_PRESET_IDS:
                raise ValueError(
                    f"apply_style_preset requires one of: {sorted(_VALID_PRESET_IDS)}"
                )
        elif self.step_type == "adjust_color":
            if self.adjustments is None:
                raise ValueError("adjust_color requires an adjustments object")
        elif self.step_type == "resize_aspect":
            if self.aspect_ratio is None:
                raise ValueError("resize_aspect requires an aspect_ratio")
        elif self.step_type == "upscale" and self.scale is None:
            self.scale = 2.0
        return self


class CreateBatchJobRequest(BaseModel):
    """Request body for POST /api/batch-jobs."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(
        default="Batch Job",
        min_length=1,
        max_length=200,
        description="Display title for this batch run",
    )
    asset_ids: list[uuid.UUID] = Field(
        description="Ordered list of 1 to 20 owned source asset UUIDs"
    )
    steps: list[BatchStepSpec] = Field(
        min_length=1,
        max_length=MAX_BATCH_STEPS,
        description="Ordered list of 1 to 5 editing pipeline steps",
    )
    filenames: dict[str, str] = Field(
        default_factory=dict,
        description="Optional map of asset UUID string to original filename",
    )
    brand_kit_id: uuid.UUID | None = Field(
        default=None,
        description="Optional Brand Kit UUID applied across all items",
    )
    apply_brand_logo: bool = Field(
        default=False,
        description="Whether to composite the Brand Kit logo onto each output",
    )


class BatchJobItemResponse(BaseModel):
    """Serialized status of a single image inside a batch job."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    item_index: int
    source_asset_id: uuid.UUID
    output_asset_id: uuid.UUID | None = None
    source_filename: str
    status: str
    progress: int
    error_code: str | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class BatchJobResponse(BaseModel):
    """Summary representation of a batch job."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    status: str
    pipeline_steps: list[BatchStepSpec]
    brand_kit_id: uuid.UUID | None = None
    apply_brand_logo: bool = False
    total_items: int
    completed_items: int
    failed_items: int
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None = None


class BatchJobDetailResponse(BatchJobResponse):
    """Full batch job representation including every per-item status row."""

    items: list[BatchJobItemResponse] = Field(default_factory=list)
