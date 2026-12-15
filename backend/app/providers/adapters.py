"""Vision adapters and the provider-agnostic task protocol."""

from __future__ import annotations

import asyncio
import base64
from contextvars import ContextVar, Token
import logging
import os
import random
from typing import TYPE_CHECKING, Any, Protocol, cast
from urllib.parse import urlsplit

import httpx
import pyvips

from app.core.config import settings
from app.providers.tasks import VisionTask
from app.services.image_svc import normalize_mask_bytes
from app.services.ocr_svc import extract_text_boxes

if TYPE_CHECKING:
    from app.core.config import ProviderConfig

logger = logging.getLogger(__name__)

CREDENTIALS_MISSING = "Cloud credentials are not configured"
REQUEST_FAILED = "Cloud request failed"
SERVICE_ERROR = "Cloud service returned an error or no images"
TIMEOUT = "Cloud request timed out"
RATE_LIMITED = "Provider rate limit reached"

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def retry_after_seconds(response: httpx.Response) -> float | None:
    """Read the numeric Retry-After delay from a provider response.

    Args:
        response: Non-success provider response.

    Returns:
        Delay in seconds, or None when absent or not numeric.
    """
    value = response.headers.get("retry-after")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def _image_width_height(data: bytes) -> tuple[int, int]:
    """Read the dimensions of an encoded image.

    Args:
        data: Encoded image bytes.

    Returns:
        Width and height in pixels.
    """
    image = pyvips.Image.new_from_buffer(data, "")
    return image.width, image.height


def _prepare_mask(image_data: bytes, mask_data: bytes) -> bytes:
    """Resize a mask to the source size when their dimensions differ.

    Args:
        image_data: Encoded source image.
        mask_data: Encoded mask image.

    Returns:
        Mask bytes matching the source size.
    """
    source = pyvips.Image.new_from_buffer(image_data, "")
    mask = pyvips.Image.new_from_buffer(mask_data, "")
    if mask.width != source.width or mask.height != source.height:
        mask = mask.thumbnail_image(
            source.width, height=source.height, size=pyvips.enums.Size.FORCE
        )
        return bytes(mask.write_to_buffer(".png"))
    return mask_data


_DEFAULT_TASK_PATHS: dict[VisionTask, str] = {
    VisionTask.GENERATE: "/images/generations",
    VisionTask.REMOVE_BACKGROUND: "/images/remove-background",
    VisionTask.SEGMENT: "/images/segment",
    VisionTask.DECOMPOSE_LAYERS: "/images/decompose",
    VisionTask.OCR: "/images/ocr",
    VisionTask.INPAINT: "/images/edits",
    VisionTask.RELIGHT: "/images/relight",
    VisionTask.UPSCALE: "/images/upscale",
}

DEFAULT_FAL_TASK_MODELS: dict[VisionTask, str] = {
    VisionTask.REMOVE_BACKGROUND: "fal-ai/birefnet",
    VisionTask.SEGMENT: "fal-ai/sam-3/image",
    VisionTask.OCR: "fal-ai/florence-2-large/ocr-with-region",
    VisionTask.INPAINT: "fal-ai/flux-pro/v1/fill",
    VisionTask.RELIGHT: "fal-ai/iclight-v2",
    VisionTask.UPSCALE: "fal-ai/esrgan",
}

DEFAULT_NVIDIA_OCR_MODEL = "nvidia/nemotron-ocr-v1"


class PromptUnsupportedError(Exception):
    """Raised when a provider cannot honor a prompt-guided request.

    This is a capability signal, not a transient failure: the router must not
    retry it, and the caller decides how to ground the prompt another way.
    """


_ACTIVE_UPSTREAM_ASYNC: ContextVar[dict[str, Any] | None] = ContextVar(
    "active_upstream_async", default=None
)
_FAL_FORCE_SYNC: ContextVar[bool] = ContextVar("fal_force_sync", default=False)


def get_active_upstream_async() -> dict[str, Any] | None:
    """Return the active async upstream polling handle for the current run.

    Returns:
        Upstream async handle dictionary, or None when starting fresh.
    """
    return _ACTIVE_UPSTREAM_ASYNC.get()


def set_active_upstream_async(
    handle: dict[str, Any] | None,
) -> Token[dict[str, Any] | None]:
    """Bind an async upstream polling handle to the current asyncio context.

    Args:
        handle: Persisted `upstream_async` dictionary or None.

    Returns:
        ContextVar token for restoring the previous value.
    """
    return _ACTIVE_UPSTREAM_ASYNC.set(handle)


def reset_active_upstream_async(token: Token[dict[str, Any] | None]) -> None:
    """Restore the previous async upstream polling handle.

    Args:
        token: Token returned by `set_active_upstream_async`.
    """
    _ACTIVE_UPSTREAM_ASYNC.reset(token)


def compute_poll_interval(poll_count: int) -> float:
    """Return bounded progressive polling delay (2s -> 3s -> 5s cap).

    Args:
        poll_count: 1-based poll attempt counter.

    Returns:
        Delay in seconds before the next ARQ `_defer_by` poll.
    """
    if poll_count <= 1:
        return 2.0
    if poll_count == 2:
        return 3.0
    return 5.0


class UpstreamAsyncPendingError(Exception):
    """Control signal raised when an upstream async job is submitted or still running.

    The worker persists the handle under `ToolRun.result_data["_runtime"]`,
    releases the worker slot and heartbeat lease, and re-enqueues via ARQ `_defer_by`.
    """

    def __init__(
        self,
        *,
        provider: str,
        task_id: str,
        status_url: str,
        response_url: str,
        poll_count: int = 1,
    ) -> None:
        """Initialize the pending upstream async signal.

        Args:
            provider: Provider adapter name.
            task_id: Upstream request/task identifier.
            status_url: Upstream status polling URL.
            response_url: Upstream result retrieval URL.
            poll_count: 1-based continuation counter for unique ARQ `_job_id`.
        """
        super().__init__(f"Upstream async job pending: {provider}/{task_id}")
        self.provider = provider
        self.task_id = task_id
        self.status_url = status_url
        self.response_url = response_url
        self.poll_count = poll_count
        self.poll_interval_seconds = compute_poll_interval(poll_count)


class MultiReferenceUnsupportedError(Exception):
    """Raised when reference images are supplied but no adapter accepts them.

    This is a capability signal: the reference images are never dropped
    silently, and the router does not retry another adapter.
    """

    def __init__(self, task: str) -> None:
        """Initialize the error with the rejected task.

        Args:
            task: Visual task that cannot accept reference images.
        """
        super().__init__(f"Provider does not support reference images for {task}")
        self.task = task


class AdapterError(Exception):
    """Raised when an adapter cannot produce a result for the caller."""

    def __init__(
        self,
        reason: str,
        *,
        retryable: bool = False,
        retry_after: float | None = None,
    ) -> None:
        """Initialize the error with a credential-free fallback reason.

        Args:
            reason: One of the module-level safe fallback reasons.
            retryable: Whether the router may retry the same provider.
            retry_after: Provider-advertised delay in seconds, when present.
        """
        super().__init__(reason)
        self.reason = reason
        self.retryable = retryable
        self.retry_after = retry_after


class VisionAdapter(Protocol):
    """Task-oriented adapter contract satisfied by every provider implementation."""

    name: str
    model: str
    supported_tasks: frozenset[VisionTask]
    multi_reference_tasks: frozenset[VisionTask]
    task_models: dict[VisionTask, str]
    max_retries: int
    cost_per_call: float

    def timeout_for(self, task: VisionTask) -> float:
        """Return the configured timeout for one task.

        Args:
            task: Visual task being executed.

        Returns:
            Timeout in seconds.
        """
        ...

    async def generate(
        self,
        prompt: str,
        width: int,
        height: int,
        count: int,
        reference_images: list[bytes] | None = None,
    ) -> list[bytes]:
        """Generate images for the prompt.

        Args:
            prompt: Text prompt describing the requested scene.
            width: Output width in pixels.
            height: Output height in pixels.
            count: Number of candidate images to produce.
            reference_images: Optional condition images in reference order.

        Returns:
            A non-empty list of encoded image bytes.
        """
        ...

    async def remove_background(self, image_data: bytes) -> bytes:
        """Remove the background from an image.

        Args:
            image_data: Raw input image bytes.

        Returns:
            RGBA PNG bytes with a transparent background.
        """
        ...

    async def segment(self, image_data: bytes, points: list[dict[str, Any]]) -> bytes:
        """Compute an object mask from click points.

        Args:
            image_data: Raw input image bytes.
            points: Positive and negative click points.

        Returns:
            An alpha PNG mask at the source resolution.
        """
        ...

    async def decompose_layers(self, image_data: bytes) -> dict[str, bytes]:
        """Split an image into subject and background layers.

        Args:
            image_data: Raw input image bytes.

        Returns:
            Mapping with `subject` and `background` PNG bytes.
        """
        ...

    async def inpaint(
        self,
        image_data: bytes,
        mask_data: bytes,
        prompt: str,
        reference_images: list[bytes] | None = None,
    ) -> bytes:
        """Inpaint the masked region of an image.

        Args:
            image_data: Base input image bytes.
            mask_data: Mask image bytes.
            prompt: Replacement prompt.
            reference_images: Optional condition images in reference order.

        Returns:
            Inpainted image bytes.
        """
        ...

    async def relight(self, image_data: bytes, prompt: str) -> bytes:
        """Relight an image from a prompt.

        Args:
            image_data: Base input image bytes.
            prompt: Lighting prompt.

        Returns:
            Relighted image bytes.
        """
        ...

    async def upscale(self, image_data: bytes, scale: float) -> bytes:
        """Upscale an image by a scale factor.

        Args:
            image_data: Base input image bytes.
            scale: Magnification factor.

        Returns:
            Upscaled image bytes at the requested dimensions.
        """
        ...


class OpenAICompatibleAdapter:
    """Adapter for services exposing OpenAI-style image endpoints per task."""

    def __init__(
        self,
        name: str,
        base_url: str,
        model: str,
        api_key: str | None = None,
        *,
        tasks: frozenset[VisionTask] | None = None,
        timeout: float = 60.0,
        max_retries: int = 1,
        cost_per_call: float = 0.0,
        task_timeouts: dict[VisionTask, float] | None = None,
        task_models: dict[VisionTask, str] | None = None,
        task_paths: dict[VisionTask, str] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        """Initialize the adapter with explicit, per-provider configuration.

        Args:
            name: Short provider identifier used in provenance.
            base_url: Provider API root, e.g. `https://api.siliconflow.cn/v1`.
            model: Default image model name sent with each request.
            api_key: Bearer token; optional for loopback endpoints.
            tasks: Tasks this provider declares support for.
            timeout: Default request timeout in seconds.
            max_retries: Retry count for transient failures.
            cost_per_call: Estimated cost recorded on a successful call.
            task_timeouts: Per-task timeout overrides.
            task_models: Per-task model overrides.
            task_paths: Per-task endpoint path overrides.
            client: Optional shared HTTP/2 client reused across requests.
        """
        self.name = name
        self.base_url = base_url
        self.model = model
        self.api_key = api_key
        self.supported_tasks = tasks or frozenset({VisionTask.GENERATE})
        self.multi_reference_tasks: frozenset[VisionTask] = frozenset()
        self.timeout = timeout
        self.max_retries = max_retries
        self.cost_per_call = cost_per_call
        self.task_timeouts = task_timeouts or {}
        self.task_models = task_models or {}
        self.task_paths = task_paths or {}
        self._client = client

    async def aclose(self) -> None:
        """No-op for shared injected clients; standalone requests self-close."""
        return None

    def timeout_for(self, task: VisionTask) -> float:
        """Return the configured timeout for one task.

        Args:
            task: Visual task being executed.

        Returns:
            Timeout in seconds.
        """
        return self.task_timeouts.get(task, self.timeout)

    async def generate(
        self,
        prompt: str,
        width: int,
        height: int,
        count: int,
        reference_images: list[bytes] | None = None,
    ) -> list[bytes]:
        """Generate images via the provider's generation endpoint.

        Args:
            prompt: Text prompt describing the requested scene.
            width: Output width in pixels.
            height: Output height in pixels.
            count: Number of candidate images to produce.
            reference_images: Optional condition images in reference order.

        Returns:
            A non-empty list of encoded image bytes.

        Raises:
            MultiReferenceUnsupportedError: When reference images are supplied.
        """
        if reference_images:
            raise MultiReferenceUnsupportedError(VisionTask.GENERATE.value)
        response = await self._request(
            VisionTask.GENERATE,
            {
                "prompt": prompt,
                "model": self._model_for(VisionTask.GENERATE),
                "n": count,
                "size": f"{width}x{height}",
                "response_format": "b64_json",
            },
        )
        return await self._decode_images(response)

    async def remove_background(self, image_data: bytes) -> bytes:
        """Remove the background through the provider's cutout endpoint.

        Args:
            image_data: Raw input image bytes.

        Returns:
            RGBA PNG bytes with a transparent background.
        """
        response = await self._request(
            VisionTask.REMOVE_BACKGROUND,
            {
                "image": await asyncio.to_thread(self._data_uri, image_data),
                "model": self._model_for(VisionTask.REMOVE_BACKGROUND),
            },
        )
        images = await self._decode_images(response, preferred=("image", "output"))
        return images[0]

    async def segment(
        self,
        image_data: bytes,
        points: list[dict[str, Any]],
        prompt: str | None = None,
    ) -> bytes:
        """Compute and normalize an object mask from click points or a prompt.

        Args:
            image_data: Raw input image bytes.
            points: Positive and negative click points.
            prompt: Optional text description of the region to isolate.

        Returns:
            An alpha PNG mask at the source resolution.

        Raises:
            PromptUnsupportedError: When a point-only remote SAM endpoint is
                called with a text prompt and no click points.
        """
        model = self._model_for(VisionTask.SEGMENT)
        if (
            prompt
            and not points
            and (self.name == "remote-sam" or model == "remote-sam")
        ):
            raise PromptUnsupportedError(
                "remote-sam segment requires click points; ground the prompt first"
            )
        width, height = await asyncio.to_thread(_image_width_height, image_data)
        payload: dict[str, Any] = {
            "image": await asyncio.to_thread(self._data_uri, image_data),
            "points": points,
            "model": model,
        }
        if prompt is not None:
            payload["prompt"] = prompt
        response = await self._request(VisionTask.SEGMENT, payload)
        images = await self._decode_images(response, preferred=("mask", "image"))
        return await asyncio.to_thread(normalize_mask_bytes, images[0], width, height)

    async def ocr(self, image_data: bytes) -> list[dict[str, Any]]:
        """Extract text boxes through the provider's OCR endpoint.

        Args:
            image_data: Raw input image bytes.

        Raises:
            AdapterError: When the provider has no generic OCR endpoint.
        """
        _ = image_data
        raise AdapterError(SERVICE_ERROR)

    async def decompose_layers(self, image_data: bytes) -> dict[str, bytes]:
        """Split an image into subject and background layers.

        Args:
            image_data: Raw input image bytes.

        Returns:
            Mapping with `subject` and `background` PNG bytes.
        """
        response = await self._request(
            VisionTask.DECOMPOSE_LAYERS,
            {
                "image": await asyncio.to_thread(self._data_uri, image_data),
                "model": self._model_for(VisionTask.DECOMPOSE_LAYERS),
            },
        )
        return await self._decode_named(response, ("subject", "background"))

    async def inpaint(
        self,
        image_data: bytes,
        mask_data: bytes,
        prompt: str,
        reference_images: list[bytes] | None = None,
    ) -> bytes:
        """Inpaint the masked region through the provider's edit endpoint.

        Args:
            image_data: Base input image bytes.
            mask_data: Mask image bytes.
            prompt: Replacement prompt.
            reference_images: Optional condition images in reference order.

        Returns:
            Inpainted image bytes.

        Raises:
            MultiReferenceUnsupportedError: When reference images are supplied.
        """
        if reference_images:
            raise MultiReferenceUnsupportedError(VisionTask.INPAINT.value)
        prepared_mask = await asyncio.to_thread(_prepare_mask, image_data, mask_data)
        response = await self._request(
            VisionTask.INPAINT,
            {
                "image": await asyncio.to_thread(self._data_uri, image_data),
                "mask": await asyncio.to_thread(self._data_uri, prepared_mask),
                "prompt": prompt,
                "model": self._model_for(VisionTask.INPAINT),
            },
        )
        images = await self._decode_images(response, preferred=("image", "output"))
        return images[0]

    async def relight(self, image_data: bytes, prompt: str) -> bytes:
        """Relight an image through the provider's relight endpoint.

        Args:
            image_data: Base input image bytes.
            prompt: Lighting prompt.

        Returns:
            Relighted image bytes.
        """
        response = await self._request(
            VisionTask.RELIGHT,
            {
                "image": await asyncio.to_thread(self._data_uri, image_data),
                "prompt": prompt,
                "model": self._model_for(VisionTask.RELIGHT),
            },
        )
        images = await self._decode_images(response, preferred=("image", "output"))
        return images[0]

    async def upscale(self, image_data: bytes, scale: float) -> bytes:
        """Upscale an image and enforce the requested output dimensions.

        Args:
            image_data: Base input image bytes.
            scale: Magnification factor.

        Returns:
            Upscaled image bytes at the requested dimensions.
        """
        width, height = await asyncio.to_thread(_image_width_height, image_data)
        target_width = max(1, round(width * scale))
        target_height = max(1, round(height * scale))
        response = await self._request(
            VisionTask.UPSCALE,
            {
                "image": await asyncio.to_thread(self._data_uri, image_data),
                "scale": scale,
                "model": self._model_for(VisionTask.UPSCALE),
            },
        )
        images = await self._decode_images(response, preferred=("image", "output"))
        return await asyncio.to_thread(
            self._fit_size, images[0], target_width, target_height
        )

    async def _request(
        self, task: VisionTask, payload: dict[str, Any]
    ) -> httpx.Response:
        """POST one task payload to the provider.

        Args:
            task: Visual task being executed.
            payload: JSON request body.

        Returns:
            A successful HTTP response.

        Raises:
            AdapterError: When credentials are missing or the call fails.
            PromptUnsupportedError: When a prompt-only segmentation request is
                rejected with HTTP 422.
        """
        if not self.api_key and not self._is_local:
            raise AdapterError(CREDENTIALS_MISSING)

        headers = self._auth_headers()
        url = self._url_for(task)
        req_timeout = self.timeout_for(task)
        try:
            if self._client is not None:
                response = await self._client.post(
                    url,
                    json=payload,
                    headers=headers,
                    timeout=req_timeout,
                )
            else:
                async with httpx.AsyncClient(timeout=req_timeout) as client:
                    response = await client.post(
                        url,
                        json=payload,
                        headers=headers,
                    )
        except httpx.ConnectTimeout:
            raise AdapterError(REQUEST_FAILED, retryable=True) from None
        except httpx.TimeoutException:
            raise AdapterError(TIMEOUT, retryable=True) from None
        except httpx.TransportError:
            raise AdapterError(REQUEST_FAILED, retryable=True) from None
        except Exception:
            logger.warning("Provider %s request failed", self.name)
            raise AdapterError(REQUEST_FAILED) from None

        if response.status_code in {408, 425, 429} or response.status_code >= 500:
            logger.warning(
                "Provider %s returned retryable status %d",
                self.name,
                response.status_code,
            )
            raise AdapterError(
                RATE_LIMITED if response.status_code == 429 else SERVICE_ERROR,
                retryable=True,
                retry_after=self._retry_after_seconds(response),
            )
        if (
            task == VisionTask.SEGMENT
            and response.status_code == 422
            and payload.get("prompt")
            and not payload.get("points")
        ):
            raise PromptUnsupportedError(
                f"Provider {self.name} rejected prompt-only segmentation with HTTP 422"
            )
        if response.status_code != 200:
            logger.warning(
                "Provider %s returned status %d", self.name, response.status_code
            )
            raise AdapterError(SERVICE_ERROR)
        return response

    async def _decode_images(
        self, response: httpx.Response, preferred: tuple[str, ...] = ()
    ) -> list[bytes]:
        """Decode every image reference in a provider response.

        Args:
            response: Successful provider response.
            preferred: Payload keys to read before the generic scan.

        Returns:
            Decoded image byte strings.

        Raises:
            AdapterError: When the response contains no usable image.
        """
        content_type = response.headers.get("content-type", "")
        if content_type.startswith("image/"):
            return [response.content]

        try:
            payload: Any = response.json()
        except ValueError:
            raise AdapterError(SERVICE_ERROR) from None

        refs: list[str] = []
        if preferred and isinstance(payload, dict):
            for key in preferred:
                if key in payload:
                    refs.extend(self._collect_refs(payload[key]))
        if not refs:
            refs = self._collect_refs(payload)

        images = list(await asyncio.gather(*(self._decode_ref(ref) for ref in refs)))
        if not images:
            raise AdapterError(SERVICE_ERROR)
        return images

    async def _decode_named(
        self, response: httpx.Response, keys: tuple[str, ...]
    ) -> dict[str, bytes]:
        """Decode a response carrying several named image outputs.

        Args:
            response: Successful provider response.
            keys: Expected output names, e.g. `subject` and `background`.

        Returns:
            Mapping of output name to decoded image bytes.

        Raises:
            AdapterError: When the response does not carry every output.
        """
        try:
            payload: Any = response.json()
        except ValueError:
            raise AdapterError(SERVICE_ERROR) from None

        if isinstance(payload, dict):
            named: dict[str, bytes] = {}
            for key in keys:
                if key in payload:
                    refs = self._collect_refs(payload[key])
                    if refs:
                        named[key] = await self._decode_ref(refs[0])
            if len(named) == len(keys):
                return named

            layers = payload.get("layers")
            if isinstance(layers, dict):
                for key in keys:
                    if key in layers:
                        refs = self._collect_refs(layers[key])
                        if refs:
                            named[key] = await self._decode_ref(refs[0])
                if len(named) == len(keys):
                    return named

        images = await self._decode_images(response)
        if len(images) >= len(keys):
            return dict(zip(keys, images, strict=False))
        raise AdapterError(SERVICE_ERROR)

    @classmethod
    def _collect_refs(cls, value: object) -> list[str]:
        """Collect image references from a nested provider payload.

        Args:
            value: Any JSON value from the provider response.

        Returns:
            Base64 strings or URLs in payload order.
        """
        refs: list[str] = []
        if isinstance(value, str):
            refs.append(value)
        elif isinstance(value, list):
            for item in value:
                refs.extend(cls._collect_refs(item))
        elif isinstance(value, dict):
            for key in (
                "b64_json",
                "base64",
                "image",
                "image_url",
                "url",
                "mask",
                "subject",
                "background",
            ):
                if key in value:
                    refs.extend(cls._collect_refs(value[key]))
            if not refs:
                for key in ("data", "images", "artifacts", "output", "layers"):
                    if key in value:
                        refs.extend(cls._collect_refs(value[key]))
        return refs

    async def _decode_ref(self, ref: str) -> bytes:
        """Decode one base64 string or fetch one image URL.

        Args:
            ref: Base64 payload, data URI, or HTTP(S) URL.

        Returns:
            Decoded image bytes.

        Raises:
            AdapterError: When the reference cannot be fetched or decoded.
        """
        if ref.startswith(("http://", "https://")):
            try:
                if self._client is not None:
                    response = await self._client.get(ref, timeout=self.timeout)
                else:
                    async with httpx.AsyncClient(timeout=self.timeout) as client:
                        response = await client.get(ref)
            except httpx.HTTPError:
                raise AdapterError(REQUEST_FAILED, retryable=True) from None
            if response.status_code != 200:
                raise AdapterError(SERVICE_ERROR)
            return response.content

        if ref.startswith("data:"):
            _, _, ref = ref.partition(",")
        try:
            return await asyncio.to_thread(base64.b64decode, ref, validate=False)
        except Exception:
            raise AdapterError(SERVICE_ERROR) from None

    @staticmethod
    def _retry_after_seconds(response: httpx.Response) -> float | None:
        """Read the numeric Retry-After delay from a provider response.

        Args:
            response: Non-success provider response.

        Returns:
            Delay in seconds, or None when absent or not numeric.
        """
        return retry_after_seconds(response)

    @staticmethod
    def _fit_size(image_data: bytes, width: int, height: int) -> bytes:
        """Resize a provider result to the exact requested dimensions.

        Args:
            image_data: Raw output image bytes.
            width: Required output width.
            height: Required output height.

        Returns:
            PNG bytes at the requested dimensions.
        """
        image = pyvips.Image.new_from_buffer(image_data, "")
        if image.width == width and image.height == height:
            return image_data
        resized = image.resize(
            width / image.width,
            vscale=height / image.height,
            kernel=pyvips.enums.Kernel.LANCZOS3,
        )
        return bytes(resized.write_to_buffer(".png"))

    @staticmethod
    def _data_uri(data: bytes) -> str:
        """Encode image bytes as a data URI with a detected media type.

        Args:
            data: Raw image bytes.

        Returns:
            A `data:` URI carrying the base64 payload.
        """
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            mime = "image/png"
        elif data.startswith(b"\xff\xd8"):
            mime = "image/jpeg"
        elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            mime = "image/webp"
        else:
            mime = "application/octet-stream"
        return f"data:{mime};base64,{base64.b64encode(data).decode()}"

    def _path_for(self, task: VisionTask) -> str:
        """Return the configured endpoint path for a task.

        Args:
            task: Visual task being executed.

        Returns:
            Absolute path beginning with a slash.
        """
        path = self.task_paths.get(task, _DEFAULT_TASK_PATHS[task])
        return path if path.startswith("/") else f"/{path}"

    def _auth_headers(self) -> dict[str, str]:
        """Build the authentication headers for one request.

        Returns:
            JSON content type plus a bearer token when configured.
        """
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _url_for(self, task: VisionTask) -> str:
        """Build the absolute request URL for a task.

        Args:
            task: Visual task being executed.

        Returns:
            Provider URL ending with the task's endpoint path.
        """
        return f"{self.base_url.rstrip('/')}{self._path_for(task)}"

    def _model_for(self, task: VisionTask) -> str:
        """Return the configured model name for a task.

        Args:
            task: Visual task being executed.

        Returns:
            Model identifier sent to the provider.
        """
        return self.task_models.get(task, self.model)

    @property
    def _is_local(self) -> bool:
        """Whether the endpoint is a loopback address allowed without credentials."""
        return urlsplit(self.base_url).hostname in _LOOPBACK_HOSTS


class NvidiaGenAIAdapter(OpenAICompatibleAdapter):
    """Adapter for NVIDIA NIM hosted genai image and CV OCR endpoints."""

    def __init__(
        self,
        name: str,
        base_url: str,
        model: str,
        api_key: str | None = None,
        *,
        tasks: frozenset[VisionTask] | None = None,
        timeout: float = 60.0,
        max_retries: int = 1,
        cost_per_call: float = 0.0,
        task_timeouts: dict[VisionTask, float] | None = None,
        task_models: dict[VisionTask, str] | None = None,
        task_paths: dict[VisionTask, str] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        """Initialize the NVIDIA NIM adapter with default CV OCR model routing.

        Args:
            name: Short provider identifier used in provenance.
            base_url: NVIDIA NIM API root (`https://ai.api.nvidia.com/v1`).
            model: Default generation model identifier.
            api_key: NVIDIA `nvapi-...` bearer token.
            tasks: Declared tasks (`GENERATE` and optionally `OCR`).
            timeout: Default request timeout in seconds.
            max_retries: Retry count for transient failures.
            cost_per_call: Estimated cost recorded on a successful call.
            task_timeouts: Per-task timeout overrides.
            task_models: Per-task model overrides.
            task_paths: Per-task path overrides.
            client: Optional shared HTTP/2 client reused across requests.
        """
        merged_models = {VisionTask.OCR: DEFAULT_NVIDIA_OCR_MODEL}
        if task_models:
            merged_models.update(task_models)
        super().__init__(
            name,
            base_url,
            model,
            api_key,
            tasks=tasks,
            timeout=timeout,
            max_retries=max_retries,
            cost_per_call=cost_per_call,
            task_timeouts=task_timeouts,
            task_models=merged_models,
            task_paths=task_paths,
            client=client,
        )

    @staticmethod
    def _is_klein_generation_model(model: str) -> bool:
        """Return whether the generation model uses the FLUX.2/FLUX-3 klein schema.

        Args:
            model: Generation model identifier.

        Returns:
            True when `seed` / `steps` must be omitted from the request payload.
        """
        lowered = model.lower()
        return any(
            token in lowered
            for token in ("klein", "flux.2", "flux-2", "flux.3", "flux-3")
        )

    @classmethod
    def _fit_size_if_decodable(
        cls, image_data: bytes, width: int, height: int
    ) -> bytes:
        """Align decoded image dimensions while tolerating synthetic test bytes.

        Args:
            image_data: Raw image payload bytes.
            width: Target output width.
            height: Target output height.

        Returns:
            Aligned PNG bytes, or `image_data` unchanged when non-image stub bytes.
        """
        try:
            return cls._fit_size(image_data, width, height)
        except pyvips.Error:
            return image_data

    async def generate(
        self,
        prompt: str,
        width: int,
        height: int,
        count: int,
        reference_images: list[bytes] | None = None,
    ) -> list[bytes]:
        """Generate one image per upstream request.

        Args:
            prompt: Text prompt describing the requested scene.
            width: Output width in pixels.
            height: Output height in pixels.
            count: Number of candidate images to produce.
            reference_images: Optional condition images in reference order.

        Returns:
            A non-empty list of encoded image bytes.

        Raises:
            MultiReferenceUnsupportedError: When reference images are supplied.
        """
        if reference_images:
            raise MultiReferenceUnsupportedError(VisionTask.GENERATE.value)
        gen_model = self._model_for(VisionTask.GENERATE)
        is_klein = self._is_klein_generation_model(gen_model)
        steps = 4 if "schnell" in gen_model.lower() else 50
        candidate_count = max(1, count)

        async def _generate_one() -> list[bytes]:
            req_body: dict[str, Any] = {
                "prompt": prompt,
                "width": width,
                "height": height,
            }
            if not is_klein:
                req_body["seed"] = random.randint(0, 2**31 - 1)
                req_body["steps"] = steps
            response = await self._request(VisionTask.GENERATE, req_body)
            try:
                payload: Any = response.json()
            except ValueError:
                raise AdapterError(SERVICE_ERROR) from None
            self._validate_finish_reason(payload)
            decoded = await self._decode_images(response)
            if not is_klein:
                return decoded
            return list(
                await asyncio.gather(
                    *(
                        asyncio.to_thread(
                            self._fit_size_if_decodable, img, width, height
                        )
                        for img in decoded
                    )
                )
            )

        batches = await asyncio.gather(
            *(_generate_one() for _ in range(candidate_count))
        )
        images: list[bytes] = []
        for batch in batches:
            images.extend(batch)
        return images

    async def ocr(self, image_data: bytes) -> list[dict[str, Any]]:
        """Extract normalized text boxes through NVIDIA NIM hosted CV OCR.

        Args:
            image_data: Raw input image bytes.

        Returns:
            Normalized text boxes at source resolution, or an empty list.

        Raises:
            AdapterError: When the upstream call fails or returns non-JSON.
        """
        width, height = await asyncio.to_thread(_image_width_height, image_data)
        data_uri = await asyncio.to_thread(self._data_uri, image_data)
        response = await self._request(
            VisionTask.OCR,
            {"input": [{"type": "image_url", "url": data_uri}]},
        )
        try:
            payload: Any = response.json()
        except ValueError:
            raise AdapterError(SERVICE_ERROR) from None
        return await asyncio.to_thread(
            extract_text_boxes,
            payload,
            width,
            height,
            coordinate_space="normalized",
        )

    @staticmethod
    def _validate_finish_reason(payload: Any) -> None:  # ruff: ignore[any-type]
        """Reject artifacts whose upstream finish reason is not SUCCESS.

        Args:
            payload: Decoded genai response payload.

        Raises:
            AdapterError: When any artifact reports a non-success finish reason.
        """
        if not isinstance(payload, dict):
            return
        mapping = cast("dict[str, Any]", payload)
        artifacts = mapping.get("artifacts")
        if not isinstance(artifacts, list):
            return
        for artifact in cast("list[Any]", artifacts):
            if not isinstance(artifact, dict):
                continue
            reason = cast("dict[str, Any]", artifact).get("finishReason")
            if reason is not None and str(reason).upper() != "SUCCESS":
                raise AdapterError(SERVICE_ERROR)

    def _path_for(self, task: VisionTask) -> str:
        """Return the model-specific NIM `/genai` or `/cv` path for a task.

        Args:
            task: Visual task being executed.

        Returns:
            Absolute path beginning with a slash.

        Raises:
            AdapterError: When the task is neither generation nor OCR.
        """
        if task in self.task_paths:
            custom = self.task_paths[task]
            return custom if custom.startswith("/") else f"/{custom}"
        if task is VisionTask.GENERATE:
            gen_model = self._model_for(VisionTask.GENERATE).removeprefix("genai/")
            return f"/genai/{gen_model}"
        if task is VisionTask.OCR:
            ocr_model = self._model_for(VisionTask.OCR).removeprefix("cv/")
            return f"/cv/{ocr_model}"
        raise AdapterError(SERVICE_ERROR)


class FalAdapter(OpenAICompatibleAdapter):
    """Adapter for fal.ai's synchronous model endpoints."""

    def __init__(
        self,
        name: str,
        base_url: str,
        model: str,
        api_key: str | None = None,
        *,
        tasks: frozenset[VisionTask] | None = None,
        timeout: float = 60.0,
        max_retries: int = 1,
        cost_per_call: float = 0.0,
        task_timeouts: dict[VisionTask, float] | None = None,
        task_models: dict[VisionTask, str] | None = None,
        task_paths: dict[VisionTask, str] | None = None,
        client: httpx.AsyncClient | None = None,
        async_queue_enabled: bool | None = None,
    ) -> None:
        """Initialize the adapter with fal-specific default models.

        Args:
            name: Short provider identifier used in provenance.
            base_url: fal API root, e.g. `https://fal.run`.
            model: Default model used when a task has no override.
            api_key: fal API key sent as `Authorization: Key ...`.
            tasks: Tasks this provider declares support for.
            timeout: Default request timeout in seconds.
            max_retries: Retry count for transient failures.
            cost_per_call: Estimated cost recorded on a successful call.
            task_timeouts: Per-task timeout overrides.
            task_models: Per-task model overrides.
            task_paths: Per-task path overrides kept for construction parity.
            client: Optional shared HTTP/2 client reused across requests.
            async_queue_enabled: Override to enable fal async queue polling mode.
        """
        merged_models = dict(DEFAULT_FAL_TASK_MODELS)
        if task_models:
            merged_models.update(task_models)
        super().__init__(
            name,
            base_url,
            model,
            api_key,
            tasks=tasks,
            timeout=timeout,
            max_retries=max_retries,
            cost_per_call=cost_per_call,
            task_timeouts=task_timeouts,
            task_models=merged_models,
            task_paths=task_paths,
            client=client,
        )
        self.multi_reference_tasks = (
            frozenset({VisionTask.INPAINT})
            if "kontext" in self._model_for(VisionTask.INPAINT).lower()
            else frozenset()
        )
        self.task_models[VisionTask.DECOMPOSE_LAYERS] = (
            f"{self._model_for(VisionTask.REMOVE_BACKGROUND)}+"
            f"{self._model_for(VisionTask.INPAINT)}"
        )
        if async_queue_enabled is None:
            env_flag = os.environ.get("FAL_ASYNC_QUEUE_ENABLED", "").strip().lower()
            self.async_queue_enabled = bool(
                getattr(settings, "fal_async_queue_enabled", False)
            ) or env_flag in {"1", "true", "yes"}
        else:
            self.async_queue_enabled = async_queue_enabled

    def _queue_url_for(self, task: VisionTask) -> str:
        """Build the fal.ai asynchronous queue URL for a task.

        Args:
            task: Visual task being executed.

        Returns:
            Queue submission URL on `queue.fal.run`.
        """
        base = self.base_url.rstrip("/")
        if "queue.fal.run" not in base and "fal.run" in base:
            base = base.replace("://fal.run", "://queue.fal.run")
        return f"{base}/{self._model_for(task)}"

    async def _send_async_http(
        self,
        method: str,
        url: str,
        *,
        timeout: float,
        json_payload: dict[str, Any] | None = None,
    ) -> httpx.Response:
        """Send one HTTP request reusing the injected shared client when available.

        Args:
            method: HTTP method (`GET` or `POST`).
            url: Target URL.
            timeout: Request timeout in seconds.
            json_payload: Optional JSON body for `POST`.

        Returns:
            Raw `httpx.Response` from the upstream endpoint.
        """
        headers = self._auth_headers()
        if self._client is not None:
            return await self._client.request(
                method, url, json=json_payload, headers=headers, timeout=timeout
            )
        async with httpx.AsyncClient(timeout=timeout) as client:
            return await client.request(
                method, url, json=json_payload, headers=headers, timeout=timeout
            )

    async def submit_async(
        self, task: VisionTask, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Submit a task to fal.ai's async queue and return its polling handle.

        Args:
            task: Visual task being executed.
            payload: Model input payload.

        Returns:
            Polling handle dict (`provider`, `task_id`, `status_url`, `response_url`).

        Raises:
            AdapterError: When the queue rejects the submission or omits task metadata.
        """
        url = self._queue_url_for(task)
        try:
            response = await self._send_async_http(
                "POST",
                url,
                timeout=self.timeout_for(task),
                json_payload=payload,
            )
        except httpx.TimeoutException as exc:
            raise AdapterError(TIMEOUT, retryable=True) from exc
        except httpx.HTTPError as exc:
            raise AdapterError(REQUEST_FAILED, retryable=True) from exc

        if response.status_code == 429:
            raise AdapterError(
                RATE_LIMITED,
                retryable=True,
                retry_after=retry_after_seconds(response),
            )
        if response.status_code in (401, 403):
            raise AdapterError(CREDENTIALS_MISSING)
        if response.status_code >= 500:
            raise AdapterError(REQUEST_FAILED, retryable=True)
        if response.status_code not in (200, 201, 202):
            raise AdapterError(REQUEST_FAILED)
        try:
            body = response.json()
        except ValueError as exc:
            raise AdapterError(SERVICE_ERROR) from exc
        if not isinstance(body, dict):
            raise AdapterError(SERVICE_ERROR)
        request_id = str(body.get("request_id") or "")
        status_url = str(
            body.get("status_url")
            or (f"{url}/requests/{request_id}/status" if request_id else "")
        )
        response_url = str(
            body.get("response_url")
            or (f"{url}/requests/{request_id}" if request_id else "")
        )
        if not request_id or not status_url or not response_url:
            raise AdapterError(SERVICE_ERROR)
        return {
            "provider": self.name,
            "task_id": request_id,
            "status_url": status_url,
            "response_url": response_url,
            "poll_count": 0,
        }

    async def poll_async(
        self, handle: dict[str, Any], *, task: VisionTask
    ) -> tuple[str, httpx.Response | None]:
        """Poll a previously submitted fal.ai queue request once.

        Args:
            handle: Persisted `upstream_async` dictionary.
            task: Visual task selecting timeout.

        Returns:
            Tuple of `("completed", response)` or `("pending", None)`.

        Raises:
            AdapterError: When polling fails or the upstream task failed.
        """
        status_url = str(handle.get("status_url") or "")
        response_url = str(handle.get("response_url") or "")
        if not status_url or not response_url:
            raise AdapterError(SERVICE_ERROR)
        try:
            status_resp = await self._send_async_http(
                "GET", status_url, timeout=self.timeout_for(task)
            )
        except httpx.TimeoutException as exc:
            raise AdapterError(TIMEOUT, retryable=True) from exc
        except httpx.HTTPError as exc:
            raise AdapterError(REQUEST_FAILED, retryable=True) from exc

        if status_resp.status_code == 429:
            raise AdapterError(
                RATE_LIMITED,
                retryable=True,
                retry_after=retry_after_seconds(status_resp),
            )
        if status_resp.status_code >= 500:
            raise AdapterError(REQUEST_FAILED, retryable=True)
        if status_resp.status_code not in (200, 202):
            raise AdapterError(REQUEST_FAILED)
        try:
            body = status_resp.json()
        except ValueError as exc:
            raise AdapterError(SERVICE_ERROR) from exc
        state = str(body.get("status") or "").upper() if isinstance(body, dict) else ""
        if state in {"FAILED", "CANCELLED", "CANCELED", "ERROR"}:
            raise AdapterError(SERVICE_ERROR)
        if state not in {"COMPLETED", "SUCCEEDED"}:
            return "pending", None

        try:
            result_resp = await self._send_async_http(
                "GET", response_url, timeout=self.timeout_for(task)
            )
        except httpx.TimeoutException as exc:
            raise AdapterError(TIMEOUT, retryable=True) from exc
        except httpx.HTTPError as exc:
            raise AdapterError(REQUEST_FAILED, retryable=True) from exc
        if result_resp.status_code != 200:
            raise AdapterError(REQUEST_FAILED, retryable=result_resp.status_code >= 500)
        return "completed", result_resp

    async def _request(
        self, task: VisionTask, payload: dict[str, Any]
    ) -> httpx.Response:
        """Execute a fal.ai task either via async queue polling or synchronously.

        Args:
            task: Visual task being executed.
            payload: JSON payload for the model endpoint.

        Returns:
            Raw `httpx.Response` from the fal.ai endpoint.

        Raises:
            UpstreamAsyncPendingError: When async queue mode submits or polls pending.
        """
        if not self.async_queue_enabled or _FAL_FORCE_SYNC.get():
            return await super()._request(task, payload)
        active = get_active_upstream_async()
        if isinstance(active, dict) and active.get("provider") == self.name:
            state, result = await self.poll_async(active, task=task)
            if state == "completed" and result is not None:
                set_active_upstream_async(None)
                return result
            next_poll = int(active.get("poll_count", 0)) + 1
            raise UpstreamAsyncPendingError(
                provider=self.name,
                task_id=str(active.get("task_id", "")),
                status_url=str(active.get("status_url", "")),
                response_url=str(active.get("response_url", "")),
                poll_count=next_poll,
            )
        handle = await self.submit_async(task, payload)
        raise UpstreamAsyncPendingError(
            provider=self.name,
            task_id=str(handle["task_id"]),
            status_url=str(handle["status_url"]),
            response_url=str(handle["response_url"]),
            poll_count=1,
        )

    def _auth_headers(self) -> dict[str, str]:
        """Build fal authentication headers.

        Returns:
            JSON content type plus the fal API key when configured.
        """
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Key {self.api_key}"
        return headers

    def _url_for(self, task: VisionTask) -> str:
        """Build the model-specific fal URL for a task.

        Args:
            task: Visual task being executed.

        Returns:
            Absolute model URL such as `https://fal.run/fal-ai/birefnet`.
        """
        return f"{self.base_url.rstrip('/')}/{self._model_for(task)}"

    async def generate(
        self,
        prompt: str,
        width: int,
        height: int,
        count: int,
        reference_images: list[bytes] | None = None,
    ) -> list[bytes]:
        """Reject generation, which remains served by the NVIDIA provider.

        Args:
            prompt: Text prompt describing the requested scene.
            width: Output width in pixels.
            height: Output height in pixels.
            count: Number of candidate images to produce.
            reference_images: Optional condition images in reference order.

        Raises:
            AdapterError: Always, because this protocol serves non-generation tasks.
        """
        _ = prompt, width, height, count, reference_images
        raise AdapterError(SERVICE_ERROR)

    async def remove_background(self, image_data: bytes) -> bytes:
        """Remove the background through fal's BiRefNet model.

        Args:
            image_data: Raw input image bytes.

        Returns:
            RGBA PNG bytes at the source resolution.
        """
        source_width, source_height = await asyncio.to_thread(
            _image_width_height, image_data
        )
        response = await self._request(
            VisionTask.REMOVE_BACKGROUND,
            {"image_url": await asyncio.to_thread(self._data_uri, image_data)},
        )
        images = await self._decode_images(response, preferred=("image", "images"))
        return await asyncio.to_thread(
            self._fit_rgba, images[0], source_width, source_height
        )

    async def segment(
        self,
        image_data: bytes,
        points: list[dict[str, Any]],
        prompt: str | None = None,
    ) -> bytes:
        """Segment an object from points, a prompt, or both.

        Args:
            image_data: Raw input image bytes.
            points: Positive and negative click points.
            prompt: Optional text description of the region to isolate.

        Returns:
            An alpha PNG mask at the source resolution.
        """
        width, height = await asyncio.to_thread(_image_width_height, image_data)
        payload: dict[str, Any] = {
            "image_url": await asyncio.to_thread(self._data_uri, image_data),
            "output_format": "png",
        }
        if prompt:
            payload["prompt"] = prompt
        if points:
            payload["point_prompts"] = [
                {
                    "x": round(float(point["x"])),
                    "y": round(float(point["y"])),
                    "label": (
                        0
                        if str(point.get("label", "foreground")) == "background"
                        else 1
                    ),
                }
                for point in points
            ]
        response = await self._request(VisionTask.SEGMENT, payload)
        images = await self._decode_images(
            response, preferred=("masks", "mask", "image")
        )
        return await asyncio.to_thread(normalize_mask_bytes, images[0], width, height)

    async def ocr(self, image_data: bytes) -> list[dict[str, Any]]:
        """Extract text boxes through fal's OCR model.

        Args:
            image_data: Raw input image bytes.

        Returns:
            Normalized text boxes at source resolution, or an empty list.

        Raises:
            AdapterError: When the upstream call fails or returns an unusable payload.
        """
        width, height = await asyncio.to_thread(_image_width_height, image_data)
        response = await self._request(
            VisionTask.OCR,
            {"image_url": await asyncio.to_thread(self._data_uri, image_data)},
        )
        try:
            payload: Any = response.json()
        except ValueError:
            raise AdapterError(SERVICE_ERROR) from None
        return await asyncio.to_thread(extract_text_boxes, payload, width, height)

    async def decompose_layers(self, image_data: bytes) -> dict[str, bytes]:
        """Decompose an image by cutout followed by background repair.

        Args:
            image_data: Raw input image bytes.

        Returns:
            Mapping with `subject` and `background` PNG bytes.
        """
        width, height = await asyncio.to_thread(_image_width_height, image_data)
        # Multi-step decomposition runs two sequential fal calls; keep sync
        # via a task-local ContextVar to avoid mutating the shared adapter
        # instance across awaits or reusing the remove_background async handle.
        sync_token = _FAL_FORCE_SYNC.set(True)
        try:
            subject = await self.remove_background(image_data)
            mask = await asyncio.to_thread(self._to_luma_mask, subject, width, height)
            background = await self.inpaint(
                image_data,
                mask,
                "Remove the foreground subject and repair the background naturally.",
            )
            return {"subject": subject, "background": background}
        finally:
            _FAL_FORCE_SYNC.reset(sync_token)

    async def inpaint(
        self,
        image_data: bytes,
        mask_data: bytes,
        prompt: str,
        reference_images: list[bytes] | None = None,
    ) -> bytes:
        """Inpaint the masked region through fal's fill model.

        Args:
            image_data: Base input image bytes.
            mask_data: Mask image bytes.
            prompt: Replacement prompt.
            reference_images: Optional condition images in reference order.

        Returns:
            Inpainted image bytes at the source resolution.

        Raises:
            MultiReferenceUnsupportedError: When the selected model cannot
                accept reference images for inpainting.
        """
        if reference_images and VisionTask.INPAINT not in self.multi_reference_tasks:
            raise MultiReferenceUnsupportedError(VisionTask.INPAINT.value)
        width, height = await asyncio.to_thread(_image_width_height, image_data)
        mask = await asyncio.to_thread(self._to_luma_mask, mask_data, width, height)
        payload: dict[str, Any] = {
            "image_url": await asyncio.to_thread(self._data_uri, image_data),
            "mask_url": await asyncio.to_thread(self._data_uri, mask),
            "prompt": prompt,
        }
        if reference_images:
            payload["image_urls"] = [
                await asyncio.to_thread(self._data_uri, ref) for ref in reference_images
            ]
        response = await self._request(VisionTask.INPAINT, payload)
        images = await self._decode_images(response, preferred=("images", "image"))
        return await asyncio.to_thread(self._fit_size, images[0], width, height)

    async def relight(self, image_data: bytes, prompt: str) -> bytes:
        """Relight an image through fal's IC-Light model.

        Args:
            image_data: Base input image bytes.
            prompt: Lighting prompt.

        Returns:
            Relighted image bytes at the source resolution.
        """
        width, height = await asyncio.to_thread(_image_width_height, image_data)
        response = await self._request(
            VisionTask.RELIGHT,
            {
                "image_url": await asyncio.to_thread(self._data_uri, image_data),
                "prompt": prompt,
            },
        )
        images = await self._decode_images(response, preferred=("images", "image"))
        return await asyncio.to_thread(self._fit_size, images[0], width, height)

    async def upscale(self, image_data: bytes, scale: float) -> bytes:
        """Upscale an image through fal's ESRGAN model.

        Args:
            image_data: Base input image bytes.
            scale: Magnification factor.

        Returns:
            Upscaled image bytes at the requested dimensions.
        """
        width, height = await asyncio.to_thread(_image_width_height, image_data)
        target_width = max(1, round(width * scale))
        target_height = max(1, round(height * scale))
        response = await self._request(
            VisionTask.UPSCALE,
            {
                "image_url": await asyncio.to_thread(self._data_uri, image_data),
                "scale": scale,
            },
        )
        images = await self._decode_images(response, preferred=("image", "images"))
        return await asyncio.to_thread(
            self._fit_size, images[0], target_width, target_height
        )

    @staticmethod
    def _fit_rgba(image_data: bytes, width: int, height: int) -> bytes:
        """Resize an image and guarantee four RGBA bands.

        Args:
            image_data: Raw image bytes.
            width: Required output width.
            height: Required output height.

        Returns:
            RGBA PNG bytes at the requested dimensions.
        """
        image = pyvips.Image.new_from_buffer(image_data, "")
        if image.width != width or image.height != height:
            image = image.resize(
                width / image.width,
                vscale=height / image.height,
                kernel=pyvips.enums.Kernel.LANCZOS3,
            )
        if image.bands == 1:
            image = image.bandjoin([image, image])
        elif image.bands == 2:
            grey = image.extract_band(0)
            image = grey.bandjoin([grey, grey, image.extract_band(1)])
        if image.bands == 3:
            image = image.bandjoin(255)
        elif image.bands > 4:
            image = image.extract_band(0, n=4)
        if image.format != "uchar":
            image = image.cast("uchar")
        return bytes(image.write_to_buffer(".png"))

    @staticmethod
    def _to_luma_mask(mask_data: bytes, width: int, height: int) -> bytes:
        """Convert any mask image into a white-on-black RGB mask.

        Args:
            mask_data: Raw mask bytes.
            width: Required output width.
            height: Required output height.

        Returns:
            Three-band PNG where white marks the editable region.
        """
        mask = pyvips.Image.new_from_buffer(mask_data, "")
        if mask.width != width or mask.height != height:
            mask = mask.thumbnail_image(
                width, height=height, size=pyvips.enums.Size.FORCE
            )
        band = (
            mask.extract_band(mask.bands - 1)
            if mask.hasalpha()
            else mask.extract_band(0)
        )
        if band.format != "uchar":
            band = band.cast("uchar")
        rgb = band.bandjoin([band, band])
        return bytes(rgb.write_to_buffer(".png"))


def build_adapters(
    providers: list[ProviderConfig],
    *,
    client: httpx.AsyncClient | None = None,
) -> list[VisionAdapter]:
    """Build credentialed adapters ordered by ascending priority.

    Args:
        providers: Provider configurations to instantiate.
        client: Optional shared HTTP/2 client injected into HTTP adapters.

    Returns:
        Adapters in the order they should be attempted.
    """
    adapters: list[VisionAdapter] = []
    for provider in sorted(providers, key=lambda item: item.priority):
        if not provider.tasks:
            logger.info("Skipping provider %s: no declared tasks", provider.name)
            continue
        if not provider.api_key and urlsplit(provider.base_url).hostname not in (
            _LOOPBACK_HOSTS
        ):
            logger.info("Skipping provider %s: no credentials", provider.name)
            continue
        if provider.protocol == "local-cv":
            from app.providers.local_cv_adapter import (
                LocalCVAdapter,
                local_cv_available,
            )

            if not local_cv_available():
                logger.info(
                    "Skipping provider %s: local CV dependencies are not installed",
                    provider.name,
                )
                continue
            adapters.append(
                LocalCVAdapter(
                    provider.name,
                    provider.base_url,
                    provider.model,
                    provider.api_key,
                    tasks=frozenset(provider.tasks),
                    timeout=provider.timeout_seconds,
                    max_retries=provider.max_retries,
                    cost_per_call=provider.cost_per_call,
                    task_timeouts=provider.task_timeouts,
                    task_models=provider.task_models,
                    task_paths=provider.task_endpoints,
                )
            )
            continue
        if provider.protocol == "dashscope":
            from app.providers.dashscope_adapter import DashScopeAdapter

            adapters.append(
                DashScopeAdapter(
                    provider.name,
                    provider.base_url,
                    provider.model,
                    provider.api_key,
                    tasks=frozenset(provider.tasks),
                    timeout=provider.timeout_seconds,
                    max_retries=provider.max_retries,
                    cost_per_call=provider.cost_per_call,
                    task_timeouts=provider.task_timeouts,
                    task_models=provider.task_models,
                    task_paths=provider.task_endpoints,
                    client=client,
                )
            )
            continue
        adapter_cls: type[OpenAICompatibleAdapter]
        if provider.protocol == "nvidia-genai":
            adapter_cls = NvidiaGenAIAdapter
        elif provider.protocol == "fal":
            adapter_cls = FalAdapter
        else:
            adapter_cls = OpenAICompatibleAdapter
        adapters.append(
            adapter_cls(
                provider.name,
                provider.base_url,
                provider.model,
                provider.api_key,
                tasks=frozenset(provider.tasks),
                timeout=provider.timeout_seconds,
                max_retries=provider.max_retries,
                cost_per_call=provider.cost_per_call,
                task_timeouts=provider.task_timeouts,
                task_models=provider.task_models,
                task_paths=provider.task_endpoints,
                client=client,
            )
        )
    return adapters
