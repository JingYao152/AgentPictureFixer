"""Abstract base vision provider defining visual AI generation and editing contracts."""

from __future__ import annotations

import abc
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar, Literal, cast

from app.providers.tasks import VisionTask

if TYPE_CHECKING:
    import uuid

AttemptOutcome = Literal[
    "succeeded", "timeout", "rate_limited", "failed", "circuit_open"
]


@dataclass(frozen=True, slots=True)
class ProviderAttempt:
    """One provider call attempt with its timing and outcome."""

    task: str
    provider: str
    model: str
    ordinal: int
    outcome: AttemptOutcome
    duration_ms: int
    used: bool = False


@dataclass(frozen=True, slots=True)
class TaskResult:
    """Outcome of one visual task, including provenance and estimated cost."""

    output: bytes | list[bytes] | dict[str, bytes] | list[dict[str, Any]]
    source: str
    fallback_reason: str | None = None
    cost: float = 0.0
    attempts: tuple[ProviderAttempt, ...] = ()


class BaseVisionProvider(abc.ABC):
    """Abstract interface for pluggable vision AI providers."""

    supported_tasks: ClassVar[frozenset[VisionTask]] = frozenset(VisionTask)
    source_name: ClassVar[str] = "local"

    @abc.abstractmethod
    async def generate_image(
        self,
        prompt: str,
        width: int = 1024,
        height: int = 1024,
        count: int = 1,
        reference_images: list[bytes] | None = None,
    ) -> list[bytes]:
        """Generate images based on text prompt.

        Args:
            prompt: Text prompt describing the requested visual scene.
            width: Output width in pixels.
            height: Output height in pixels.
            count: Number of candidate images to produce.
            reference_images: Optional canvas layer pixels used as visual
                conditions, in reference order.

        Returns:
            A list of raw PNG or JPEG encoded image bytes.
        """

    @abc.abstractmethod
    async def remove_background(self, image_data: bytes) -> bytes:
        """Remove background from image, preserving foreground with transparency.

        Args:
            image_data: Raw input image bytes (PNG, JPEG, WebP).

        Returns:
            RGBA PNG bytes with transparent alpha background.
        """

    @abc.abstractmethod
    async def segment(
        self,
        image_data: bytes,
        points: list[dict[str, Any]],
        prompt: str | None = None,
    ) -> bytes:
        """Compute an object mask from click points or a text prompt.

        Args:
            image_data: Raw input image bytes.
            points: Click points with `x`, `y`, and optional `label` keys.
            prompt: Optional text description of the region to isolate.

        Returns:
            An RGBA PNG mask whose alpha channel isolates the target object.
        """

    @abc.abstractmethod
    async def decompose_layers(self, image_data: bytes) -> dict[str, bytes]:
        """Decompose an image into separate semantic layers.

        Args:
            image_data: Raw input image bytes.

        Returns:
            Dictionary mapping layer roles ('subject', 'background') to PNG bytes.
        """

    @abc.abstractmethod
    async def ocr(self, image_data: bytes) -> list[dict[str, Any]]:
        """Detect text regions and return normalized bounding boxes.

        Args:
            image_data: Raw input image bytes.

        Returns:
            Text boxes carrying text, source-pixel coordinates, and optional
            confidence. An empty list is a valid result when no text is found.
        """

    @abc.abstractmethod
    async def inpaint(
        self,
        image_data: bytes,
        mask_data: bytes,
        prompt: str,
        reference_images: list[bytes] | None = None,
    ) -> bytes:
        """Inpaint an image within the specified mask area.

        Args:
            image_data: Base input image bytes.
            mask_data: Mask image bytes indicating editable region.
            prompt: Replacement prompt guiding inpainting.
            reference_images: Optional canvas layer pixels used as visual
                conditions, in reference order.

        Returns:
            Inpainted composite image bytes.
        """

    @abc.abstractmethod
    async def relight(self, image_data: bytes, prompt: str) -> bytes:
        """Apply ambient or directional relighting to an image.

        Args:
            image_data: Base input image bytes.
            prompt: Lighting environment prompt.

        Returns:
            Relighted image bytes.
        """

    @abc.abstractmethod
    async def upscale(self, image_data: bytes, scale: float = 2.0) -> bytes:
        """Super-resolve and upscale an image.

        Args:
            image_data: Base input image bytes.
            scale: Magnification factor (e.g. 2.0 or 4.0).

        Returns:
            Upscaled high-resolution image bytes.
        """

    async def run_task(
        self,
        task: VisionTask,
        *,
        user_id: uuid.UUID | str | None = None,
        **kwargs: Any,  # ruff: ignore[any-type] - heterogeneous args
    ) -> TaskResult:
        """Execute one declared task and attach local provenance.

        Args:
            task: Visual task to execute.
            user_id: Optional owner used by routing implementations for limits.
            **kwargs: Task-specific arguments forwarded to the provider method.

        Returns:
            Task output with source, fallback reason, and cost metadata.
        """
        _ = user_id
        output: bytes | list[bytes] | dict[str, bytes] | list[dict[str, Any]]
        match task:
            case VisionTask.GENERATE:
                output = await self.generate_image(**kwargs)
            case VisionTask.REMOVE_BACKGROUND:
                output = await self.remove_background(**kwargs)
            case VisionTask.SEGMENT:
                output = await self.segment(**kwargs)
            case VisionTask.DECOMPOSE_LAYERS:
                output = await self.decompose_layers(**kwargs)
            case VisionTask.OCR:
                output = await self.ocr(**kwargs)
            case VisionTask.INPAINT:
                output = await self.inpaint(**kwargs)
            case VisionTask.RELIGHT:
                output = await self.relight(**kwargs)
            case VisionTask.UPSCALE:
                output = await self.upscale(**kwargs)
        return TaskResult(output=output, source=self.source_name)

    async def generate_image_with_provenance(
        self,
        prompt: str,
        width: int = 1024,
        height: int = 1024,
        count: int = 1,
        reference_images: list[bytes] | None = None,
    ) -> tuple[list[bytes], str, str | None]:
        """Generate images with per-request provenance.

        Args:
            prompt: Text prompt describing the requested visual scene.
            width: Output width in pixels.
            height: Output height in pixels.
            count: Number of candidate images to produce.
            reference_images: Optional canvas layer pixels used as conditions.

        Returns:
            Image bytes, source, and optional fallback reason.
        """
        result = await self.run_task(
            VisionTask.GENERATE,
            prompt=prompt,
            width=width,
            height=height,
            count=count,
            reference_images=reference_images,
        )
        return cast("list[bytes]", result.output), result.source, result.fallback_reason
