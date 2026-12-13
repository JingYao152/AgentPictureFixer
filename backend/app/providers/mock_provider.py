"""Mock vision provider implementing procedural image operations via pyvips."""

from __future__ import annotations

import asyncio
from typing import Any, ClassVar

import pyvips

from app.providers.base import BaseVisionProvider


def _linear_factors(
    image: pyvips.Image, red: float, green: float, blue: float
) -> float | list[float]:
    """Return linear coefficients matching the image band count.

    Args:
        image: Image whose bands will be scaled.
        red: Red multiplier.
        green: Green multiplier.
        blue: Blue multiplier.

    Returns:
        A scalar for one-band images, RGB for three-band images, and RGBA
        with an unchanged alpha for four-band images.
    """
    if image.bands == 1:
        return red
    if image.bands == 4:
        return [red, green, blue, 1.0]
    return [red, green, blue]


class MockVisionProvider(BaseVisionProvider):
    """Zero-cost vision provider generating synthetic images using pyvips."""

    # Default simulated processing delay in seconds for realistic UI testing
    DEFAULT_DELAY_SECONDS: ClassVar[float] = 0.05
    source_name: ClassVar[str] = "mock"

    def __init__(self, step_delay: float = DEFAULT_DELAY_SECONDS) -> None:
        """Initialize mock vision provider.

        Args:
            step_delay: Simulated delay in seconds per generation step.
        """
        self.step_delay = step_delay

    async def generate_image(
        self,
        prompt: str,
        width: int = 1024,
        height: int = 1024,
        count: int = 1,
        reference_images: list[bytes] | None = None,
    ) -> list[bytes]:
        """Generate mock gradient images with procedural color bands.

        Args:
            prompt: Text prompt describing the requested visual scene.
            width: Output width in pixels.
            height: Output height in pixels.
            count: Number of candidate images to produce.
            reference_images: Accepted for interface parity; the mock ignores
                conditions because it never stands in for a conditioned result.

        Returns:
            A list of raw PNG encoded image bytes.
        """
        _ = prompt, reference_images
        results: list[bytes] = []
        for i in range(count):
            if self.step_delay > 0:
                await asyncio.sleep(self.step_delay)

            # Generate smooth gradient image
            x, y = pyvips.Image.xyz(width, height).bandsplit()
            hue_offset = (i * 60) % 255
            r = ((x / width * 200 + hue_offset) % 255).cast("uchar")
            g = ((y / height * 180 + 40) % 255).cast("uchar")
            b = (((x + y) / (width + height) * 220) % 255).cast("uchar")

            image = r.bandjoin([g, b])
            png_bytes = bytes(image.write_to_buffer(".png"))
            results.append(png_bytes)

        return results

    async def remove_background(self, image_data: bytes) -> bytes:
        """Create transparent cutout by applying central elliptical alpha mask.

        Args:
            image_data: Raw input image bytes (PNG, JPEG, WebP).

        Returns:
            RGBA PNG bytes with transparent alpha background.
        """
        if self.step_delay > 0:
            await asyncio.sleep(self.step_delay)

        image = pyvips.Image.new_from_buffer(image_data, "")
        width: int = image.width
        height: int = image.height

        rgb = image.extract_band(0, n=3) if image.bands >= 3 else image

        # Generate center mask
        x, y = pyvips.Image.xyz(width, height).bandsplit()
        cx, cy = width / 2.0, height / 2.0
        rx, ry = width * 0.38, height * 0.38
        dist = (((x - cx) / max(rx, 1.0)) ** 2 + ((y - cy) / max(ry, 1.0)) ** 2) ** 0.5
        alpha_mask = (dist < 1.0).ifthenelse(255, 0).cast("uchar")

        rgba = (
            rgb.copy(interpretation="srgb")
            .cast("uchar")
            .bandjoin(alpha_mask)
            .copy(interpretation="srgb")
        )
        return bytes(rgba.write_to_buffer(".png"))

    async def segment(
        self,
        image_data: bytes,
        points: list[dict[str, Any]],
        prompt: str | None = None,
    ) -> bytes:
        """Synthesize an elliptical mask around positive click points.

        Args:
            image_data: Raw input image bytes.
            points: Click points with `x`, `y`, and optional `label` keys.
            prompt: Optional text prompt; ignored by the mock provider.

        Returns:
            An RGBA PNG mask whose alpha channel isolates the clicked regions.
        """
        _ = prompt
        if self.step_delay > 0:
            await asyncio.sleep(self.step_delay)

        image = pyvips.Image.new_from_buffer(image_data, "")
        width: int = image.width
        height: int = image.height
        x, y = pyvips.Image.xyz(width, height).bandsplit()
        mask = pyvips.Image.black(width, height).cast("uchar")

        positives = [
            point
            for point in points
            if str(point.get("label", "foreground")) != "background"
        ]
        if not positives:
            positives = [{"x": width / 2.0, "y": height / 2.0}]

        rx, ry = max(width * 0.2, 1.0), max(height * 0.2, 1.0)
        for point in positives:
            norm_x = (x - float(point["x"])) / rx
            norm_y = (y - float(point["y"])) / ry
            ellipse = (
                (((norm_x**2 + norm_y**2) ** 0.5) < 1.0)
                .ifthenelse(255, 0)
                .cast("uchar")
            )
            mask = (mask | ellipse).cast("uchar")

        for point in points:
            if str(point.get("label", "foreground")) != "background":
                continue
            norm_x = (x - float(point["x"])) / rx
            norm_y = (y - float(point["y"])) / ry
            keep = (
                (((norm_x**2 + norm_y**2) ** 0.5) >= 1.0)
                .ifthenelse(255, 0)
                .cast("uchar")
            )
            mask = (mask & keep).cast("uchar")

        rgb = (
            pyvips.Image.black(width, height)
            .new_from_image([255, 255, 255])
            .copy(interpretation="srgb")
            .cast("uchar")
        )
        rgba_mask = rgb.bandjoin(mask).copy(interpretation="srgb")
        return bytes(rgba_mask.write_to_buffer(".png"))

    async def ocr(self, image_data: bytes) -> list[dict[str, Any]]:
        """Return no text boxes so the mock never fabricates text.

        Args:
            image_data: Raw input image bytes.

        Returns:
            An empty list.
        """
        _ = image_data
        if self.step_delay > 0:
            await asyncio.sleep(self.step_delay)
        return []

    async def decompose_layers(self, image_data: bytes) -> dict[str, bytes]:
        """Decompose image into foreground subject and blurred background layers.

        Args:
            image_data: Raw input image bytes.

        Returns:
            Dictionary mapping layer roles ('subject', 'background') to PNG bytes.
        """
        if self.step_delay > 0:
            await asyncio.sleep(self.step_delay)

        subject_bytes = await self.remove_background(image_data)

        # Background is generated by blurring original image
        image = pyvips.Image.new_from_buffer(image_data, "")
        blurred = image.gaussblur(8.0)
        bg_bytes = bytes(blurred.write_to_buffer(".png"))

        return {
            "subject": subject_bytes,
            "background": bg_bytes,
        }

    async def inpaint(
        self,
        image_data: bytes,
        mask_data: bytes,
        prompt: str,
        reference_images: list[bytes] | None = None,
    ) -> bytes:
        """Simulate inpainting by blending smooth noise or color into mask region.

        Args:
            image_data: Base input image bytes.
            mask_data: Mask image bytes indicating editable region.
            prompt: Replacement prompt guiding inpainting.
            reference_images: Accepted for interface parity; the mock ignores
                conditions because it never stands in for a conditioned result.

        Returns:
            Inpainted composite image bytes.
        """
        _ = prompt, reference_images
        if self.step_delay > 0:
            await asyncio.sleep(self.step_delay)

        base_img = pyvips.Image.new_from_buffer(image_data, "")
        mask_img = pyvips.Image.new_from_buffer(mask_data, "")

        if mask_img.width != base_img.width or mask_img.height != base_img.height:
            mask_img = mask_img.thumbnail_image(
                base_img.width,
                height=base_img.height,
                size=pyvips.enums.Size.FORCE,
            )

        # Ensure single band mask
        single_mask = mask_img.extract_band(0) if mask_img.bands > 1 else mask_img
        norm_mask = (single_mask > 128).cast("uchar")

        # Inpainted content is a warm tinted blur of the base image
        blurred = base_img.gaussblur(15.0)
        infill = blurred * _linear_factors(blurred, 1.1, 1.0, 0.9)
        infill = infill.cast("uchar")

        # Composite using mask
        result = norm_mask.ifthenelse(infill, base_img)
        return bytes(result.write_to_buffer(".png"))

    async def relight(self, image_data: bytes, prompt: str) -> bytes:
        """Apply simulated ambient warmth relighting.

        Args:
            image_data: Base input image bytes.
            prompt: Lighting environment prompt.

        Returns:
            Relighted image bytes.
        """
        _ = prompt
        if self.step_delay > 0:
            await asyncio.sleep(self.step_delay)

        image = pyvips.Image.new_from_buffer(image_data, "")
        # Apply warm highlight boost
        relit = image * _linear_factors(image, 1.15, 1.05, 0.95)
        clipped = (relit < 255).ifthenelse(relit, 255).cast("uchar")
        return bytes(clipped.write_to_buffer(".png"))

    async def upscale(self, image_data: bytes, scale: float = 2.0) -> bytes:
        """Upscale image using high-quality Lanczos3 interpolation.

        Args:
            image_data: Base input image bytes.
            scale: Magnification factor (e.g. 2.0 or 4.0).

        Returns:
            Upscaled high-resolution image bytes.
        """
        if self.step_delay > 0:
            await asyncio.sleep(self.step_delay)

        image = pyvips.Image.new_from_buffer(image_data, "")
        rescaled = image.resize(scale, kernel="lanczos3")
        return bytes(rescaled.write_to_buffer(".png"))
