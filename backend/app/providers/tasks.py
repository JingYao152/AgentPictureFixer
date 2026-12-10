"""Visual task identifiers shared by provider configuration and routing."""

from __future__ import annotations

from enum import StrEnum


class VisionTask(StrEnum):
    """Every asynchronous visual operation a provider can serve."""

    GENERATE = "generate"
    REMOVE_BACKGROUND = "remove_background"
    SEGMENT = "segment"
    DECOMPOSE_LAYERS = "decompose_layers"
    OCR = "ocr"
    INPAINT = "inpaint"
    RELIGHT = "relight"
    UPSCALE = "upscale"


# Adapter method names used by the task router.
ADAPTER_METHODS: dict[VisionTask, str] = {
    VisionTask.GENERATE: "generate",
    VisionTask.REMOVE_BACKGROUND: "remove_background",
    VisionTask.SEGMENT: "segment",
    VisionTask.DECOMPOSE_LAYERS: "decompose_layers",
    VisionTask.OCR: "ocr",
    VisionTask.INPAINT: "inpaint",
    VisionTask.RELIGHT: "relight",
    VisionTask.UPSCALE: "upscale",
}
