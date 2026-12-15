"""DashScope adapter for budget-profile generation, inpainting, and relighting."""

from __future__ import annotations

import asyncio
import base64
import io
import os
from typing import Any

import httpx

from app.core.config import settings
from app.providers.adapters import (
    CREDENTIALS_MISSING,
    RATE_LIMITED,
    REQUEST_FAILED,
    SERVICE_ERROR,
    TIMEOUT,
    AdapterError,
    UpstreamAsyncPendingError,
    get_active_upstream_async,
    retry_after_seconds,
)
from app.providers.tasks import VisionTask
from app.services.image_svc import alpha_mask_png, mask_has_selection

_EDIT_PATH = "/api/v1/services/aigc/multimodal-generation/generation"
_MAX_EDGE = 2048
_MIN_EDGE = 512
_DEFAULT_TIMEOUT = 180.0


def _data_uri(image_data: bytes) -> str:
    """Encode image bytes as a PNG data URI.

    Args:
        image_data: Encoded source image.

    Returns:
        Data URI accepted by DashScope.
    """
    return f"data:image/png;base64,{base64.b64encode(image_data).decode()}"


def _fit_size(width: int, height: int) -> tuple[int, int]:
    """Clamp an image size into DashScope's edit bounds.

    Args:
        width: Requested width.
        height: Requested height.

    Returns:
        Width and height within [512, 2048], preserving aspect ratio.
    """
    scale = max(_MIN_EDGE / min(width, height), 1)
    width, height = int(width * scale), int(height * scale)
    long_edge = max(width, height)
    if long_edge > _MAX_EDGE:
        factor = _MAX_EDGE / long_edge
        width, height = int(width * factor), int(height * factor)
    return max(_MIN_EDGE, width), max(_MIN_EDGE, height)


def _png(image: Any) -> bytes:  # ruff: ignore[any-type] - optional Pillow image
    """Encode a Pillow image as PNG bytes.

    Args:
        image: Pillow image instance.

    Returns:
        PNG bytes.
    """
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _pillow() -> tuple[Any, Any]:
    """Import the Pillow modules used by the adapter.

    Returns:
        Tuple of the `PIL.Image` and `PIL.ImageFilter` modules.

    Raises:
        AdapterError: When Pillow is not installed.
    """
    try:
        from PIL import Image, ImageFilter  # pyright: ignore[reportMissingImports]
    except ImportError as exc:
        raise AdapterError(SERVICE_ERROR) from exc
    return Image, ImageFilter


def _resize_to_target_sync(image_data: bytes, width: int, height: int) -> bytes:
    """Align image bytes to target dimensions when upstream size differs.

    Args:
        image_data: Encoded image bytes returned by DashScope.
        width: Target pixel width.
        height: Target pixel height.

    Returns:
        Original bytes when dimensions already match, otherwise resized PNG bytes.
    """
    if width <= 0 or height <= 0:
        return image_data
    image_module, _ = _pillow()
    target_size = (width, height)
    with image_module.open(io.BytesIO(image_data)) as result:
        if result.size == target_size:
            return image_data
        resampling = getattr(image_module, "Resampling", image_module)
        lanczos = getattr(resampling, "LANCZOS", None)
        resized = (
            result.resize(target_size, resample=lanczos)
            if lanczos is not None
            else result.resize(target_size)
        )
        try:
            return _png(resized)
        finally:
            resized.close()


def _composite_inpaint_sync(
    image_data: bytes, edited: bytes, mask_data: bytes
) -> bytes:
    """Composite the edited pixels over the original image using a feathered mask.

    Args:
        image_data: Base input image bytes.
        edited: Edited image bytes returned by DashScope.
        mask_data: Raw mask image bytes.

    Returns:
        Composited PNG bytes at the original resolution.
    """
    image_module, filter_module = _pillow()
    with (
        image_module.open(io.BytesIO(image_data)) as raw_original,
        image_module.open(io.BytesIO(edited)) as raw_replacement,
    ):
        original = raw_original.convert("RGBA")
        replacement = raw_replacement.convert("RGBA")
    mask: Any = None
    composited: Any = None
    try:
        if replacement.size != original.size:
            resampling = getattr(image_module, "Resampling", image_module)
            lanczos = getattr(resampling, "LANCZOS", None)
            resized_rep = (
                replacement.resize(original.size, resample=lanczos)
                if lanczos is not None
                else replacement.resize(original.size)
            )
            replacement.close()
            replacement = resized_rep
        with image_module.open(
            io.BytesIO(alpha_mask_png(mask_data, original.width, original.height))
        ) as raw_mask:
            mask = raw_mask.convert("L")
        if mask.size != original.size:
            resized_mask = mask.resize(original.size)
            mask.close()
            mask = resized_mask
        blurred_mask = mask.filter(filter_module.GaussianBlur(2))
        mask.close()
        mask = blurred_mask
        composited = image_module.composite(replacement, original, mask)
        return _png(composited)
    finally:
        original.close()
        replacement.close()
        if mask is not None:
            mask.close()
        if composited is not None:
            composited.close()


def _align_size_sync(image_data: bytes, edited: bytes) -> bytes:
    """Align edited image dimensions to match the original image.

    Args:
        image_data: Base input image bytes.
        edited: Edited image bytes returned by DashScope.

    Returns:
        Edited image bytes at the original resolution.
    """
    image_module, _ = _pillow()
    with image_module.open(io.BytesIO(image_data)) as original:
        target_width, target_height = original.size
    return _resize_to_target_sync(edited, target_width, target_height)


def _classify_dashscope_code(code_val: object) -> tuple[str, bool] | None:
    """Map a DashScope string error code to an adapter reason and retryability.

    Args:
        code_val: Raw `code` field from a DashScope JSON body or `output` block.

    Returns:
        `(reason, retryable)` for non-empty error codes, or `None` when empty/null.
    """
    code = str(code_val).strip() if code_val is not None else ""
    if not code:
        return None
    lowered = code.lower()
    if lowered.startswith("throttling") or any(
        token in lowered
        for token in ("ratequota", "ratelimit", "limitrequests", "toomanyrequests")
    ):
        return RATE_LIMITED, True
    if lowered.startswith(("invalidapikey", "unauthorized", "accessdenied")):
        return CREDENTIALS_MISSING, False
    return SERVICE_ERROR, False


def _raise_for_dashscope_code(
    code_val: object, *, response: httpx.Response | None = None
) -> None:
    """Raise a categorized `AdapterError` when `code_val` is non-empty.

    Args:
        code_val: Raw `code` field from DashScope JSON.
        response: Optional HTTP response used to parse `Retry-After`.

    Raises:
        AdapterError: When `code_val` carries a non-empty error code.
    """
    classified = _classify_dashscope_code(code_val)
    if classified is None:
        return
    reason, retryable = classified
    retry_after = (
        retry_after_seconds(response)
        if reason == RATE_LIMITED and response is not None
        else None
    )
    raise AdapterError(reason, retryable=retryable, retry_after=retry_after)


def _raise_for_error_response(response: httpx.Response) -> None:
    """Map any non-2xx DashScope HTTP response to a categorized `AdapterError`.

    Args:
        response: Non-2xx HTTP response.

    Raises:
        AdapterError: Mapped `RATE_LIMITED`, `CREDENTIALS_MISSING`, or
            `REQUEST_FAILED` (marked `retryable=True` on 5xx).
    """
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
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        output = body.get("output")
        for candidate in (
            body.get("code"),
            output.get("code") if isinstance(output, dict) else None,
        ):
            classified = _classify_dashscope_code(candidate)
            if classified is not None and classified[0] in {
                RATE_LIMITED,
                CREDENTIALS_MISSING,
            }:
                _raise_for_dashscope_code(candidate, response=response)
    raise AdapterError(REQUEST_FAILED)


class DashScopeAdapter:
    """Task adapter for DashScope image generation, inpainting, and relighting."""

    def __init__(
        self,
        name: str,
        base_url: str,
        model: str,
        api_key: str | None = None,
        *,
        tasks: frozenset[VisionTask] | None = None,
        timeout: float = _DEFAULT_TIMEOUT,
        max_retries: int = 1,
        cost_per_call: float = 0.0,
        task_timeouts: dict[VisionTask, float] | None = None,
        task_models: dict[VisionTask, str] | None = None,
        task_paths: dict[VisionTask, str] | None = None,
        client: httpx.AsyncClient | None = None,
        async_enabled: bool | None = None,
    ) -> None:
        """Initialize the DashScope adapter.

        Args:
            name: Short provider identifier used in provenance.
            base_url: DashScope API root.
            model: Image-edit model identifier.
            api_key: DashScope bearer token.
            tasks: Tasks this provider declares support for.
            timeout: Default request timeout in seconds.
            max_retries: Retry count for transient failures.
            cost_per_call: Estimated cost recorded on a successful call.
            task_timeouts: Per-task timeout overrides.
            task_models: Per-task model overrides.
            task_paths: Unused path overrides kept for adapter parity.
            client: Optional pre-built HTTP client for tests.
            async_enabled: Override to enable `X-DashScope-Async` submit-and-poll mode.
        """
        _ = task_paths
        self.name = name
        self.model = model
        self.supported_tasks = tasks or frozenset(
            {VisionTask.GENERATE, VisionTask.INPAINT, VisionTask.RELIGHT}
        )
        self.multi_reference_tasks = self.supported_tasks & frozenset(
            {VisionTask.GENERATE, VisionTask.INPAINT}
        )
        self.task_models = task_models or {}
        self.max_retries = max_retries
        self.cost_per_call = cost_per_call
        self._timeout = timeout
        self._task_timeouts = task_timeouts or {}
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._client = client
        self._owns_client = client is None
        if async_enabled is None:
            env_flag = os.environ.get("DASHSCOPE_ASYNC_ENABLED", "").strip().lower()
            self.async_enabled = bool(
                getattr(settings, "dashscope_async_enabled", False)
            ) or env_flag in {"1", "true", "yes"}
        else:
            self.async_enabled = async_enabled

    def _get_client(self) -> httpx.AsyncClient:
        """Return the injected shared client or lazily create an owned client."""
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout)
            self._owns_client = True
        return self._client

    async def aclose(self) -> None:
        """Close the HTTP client only when owned by this adapter instance."""
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    def _auth_headers(self) -> dict[str, str]:
        """Build the authorization header for one request.

        Returns:
            Bearer header when a key is configured, otherwise an empty mapping.
        """
        return {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}

    def timeout_for(self, task: VisionTask) -> float:
        """Return the configured timeout for one task.

        Args:
            task: Visual task being executed.

        Returns:
            Timeout in seconds.
        """
        return self._task_timeouts.get(task, self._timeout)

    async def _edit(
        self,
        image_data: bytes,
        prompt: str,
        task: VisionTask = VisionTask.INPAINT,
        reference_images: list[bytes] | None = None,
    ) -> bytes:
        """Run one synchronous DashScope image edit.

        Args:
            image_data: Encoded source image.
            prompt: Edit instruction.
            task: Task selecting the model override.
            reference_images: Optional condition images in reference order.

        Returns:
            Edited image bytes.
        """
        encoded_source = await asyncio.to_thread(_data_uri, image_data)
        encoded_refs = await asyncio.gather(
            *(asyncio.to_thread(_data_uri, ref) for ref in reference_images or [])
        )
        content = [{"image": encoded_source}]
        content.extend({"image": uri} for uri in encoded_refs)
        content.append({"text": prompt})
        images = await self._request(
            content,
            self.task_models.get(task, self.model),
            task=task,
        )
        return images[0]

    async def _request(
        self,
        content: list[dict[str, str]],
        model: str,
        *,
        task: VisionTask = VisionTask.INPAINT,
        width: int | None = None,
        height: int | None = None,
        count: int = 1,
    ) -> list[bytes]:
        """Run one DashScope multimodal request and download every result.

        Args:
            content: Message content parts, either text-only for generation or
                image plus text for editing.
            model: Model identifier for the task.
            task: Visual task selecting the request timeout.
            width: Optional target width.
            height: Optional target height.
            count: Requested candidate count.

        Returns:
            Downloaded image bytes in response order.

        Raises:
            AdapterError: When the upstream rejects the request or returns no image.
            UpstreamAsyncPendingError: When async mode submits or polls pending.
        """
        parameters: dict[str, Any] = {"n": count, "watermark": False}
        if width is not None and height is not None:
            fitted_width, fitted_height = _fit_size(width, height)
            parameters["size"] = f"{fitted_width}*{fitted_height}"
        payload = {
            "model": model,
            "input": {
                "messages": [{"role": "user", "content": content}],
            },
            "parameters": parameters,
        }
        url = f"{self._base_url}{_EDIT_PATH}" if self._base_url else _EDIT_PATH
        if self.async_enabled:
            active = get_active_upstream_async()
            if isinstance(active, dict) and active.get("provider") == self.name:
                state, images = await self.poll_async(active, task=task)
                if state == "completed" and images is not None:
                    return images
                next_poll = int(active.get("poll_count", 0)) + 1
                raise UpstreamAsyncPendingError(
                    provider=self.name,
                    task_id=str(active.get("task_id", "")),
                    status_url=str(active.get("status_url", "")),
                    response_url=str(active.get("response_url", "")),
                    poll_count=next_poll,
                )
            handle = await self.submit_async(payload, task=task)
            raise UpstreamAsyncPendingError(
                provider=self.name,
                task_id=str(handle["task_id"]),
                status_url=str(handle["status_url"]),
                response_url=str(handle["response_url"]),
                poll_count=1,
            )
        try:
            response = await self._get_client().post(
                url,
                json=payload,
                headers=self._auth_headers(),
                timeout=self.timeout_for(task),
            )
        except httpx.TimeoutException as exc:
            raise AdapterError(TIMEOUT, retryable=True) from exc
        except httpx.HTTPError as exc:
            raise AdapterError(REQUEST_FAILED, retryable=True) from exc
        if response.status_code != 200:
            _raise_for_error_response(response)
        try:
            body = response.json()
        except ValueError as exc:
            raise AdapterError(SERVICE_ERROR) from exc
        if not isinstance(body, dict):
            raise AdapterError(SERVICE_ERROR)
        _raise_for_dashscope_code(body.get("code"), response=response)
        output = body.get("output")
        if not isinstance(output, dict):
            raise AdapterError(SERVICE_ERROR)
        _raise_for_dashscope_code(output.get("code"), response=response)
        choices = output.get("choices")
        if not isinstance(choices, list):
            raise AdapterError(SERVICE_ERROR)
        urls: list[str] = []
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            message = choice.get("message")
            if not isinstance(message, dict):
                continue
            parts = message.get("content")
            if not isinstance(parts, list):
                continue
            for item in parts:
                if isinstance(item, dict) and isinstance(item.get("image"), str):
                    urls.append(item["image"])
        if not urls:
            raise AdapterError(SERVICE_ERROR)
        return list(await asyncio.gather(*(self._download(url) for url in urls)))

    async def submit_async(
        self, payload: dict[str, Any], *, task: VisionTask = VisionTask.INPAINT
    ) -> dict[str, Any]:
        """Submit an async DashScope job with `X-DashScope-Async: enable`.

        Args:
            payload: DashScope request JSON body.
            task: Visual task selecting timeout.

        Returns:
            Polling handle dict (`provider`, `task_id`, `status_url`, `response_url`).

        Raises:
            AdapterError: When submission fails or `output.task_id` is absent.
        """
        url = f"{self._base_url}{_EDIT_PATH}" if self._base_url else _EDIT_PATH
        headers = {**self._auth_headers(), "X-DashScope-Async": "enable"}
        try:
            response = await self._get_client().post(
                url,
                json=payload,
                headers=headers,
                timeout=self.timeout_for(task),
            )
        except httpx.TimeoutException as exc:
            raise AdapterError(TIMEOUT, retryable=True) from exc
        except httpx.HTTPError as exc:
            raise AdapterError(REQUEST_FAILED, retryable=True) from exc
        if response.status_code not in (200, 201, 202):
            _raise_for_error_response(response)
        try:
            body = response.json()
        except ValueError as exc:
            raise AdapterError(SERVICE_ERROR) from exc
        if not isinstance(body, dict):
            raise AdapterError(SERVICE_ERROR)
        _raise_for_dashscope_code(body.get("code"), response=response)
        output = body.get("output")
        if not isinstance(output, dict):
            raise AdapterError(SERVICE_ERROR)
        _raise_for_dashscope_code(output.get("code"), response=response)
        task_id = str(output.get("task_id") or "")
        if not task_id:
            raise AdapterError(SERVICE_ERROR)
        status_url = f"{self._base_url}/api/v1/tasks/{task_id}"
        return {
            "provider": self.name,
            "task_id": task_id,
            "status_url": status_url,
            "response_url": status_url,
            "poll_count": 0,
        }

    async def poll_async(
        self, handle: dict[str, Any], *, task: VisionTask = VisionTask.INPAINT
    ) -> tuple[str, list[bytes] | None]:
        """Poll a DashScope async task once and download results on completion.

        Args:
            handle: Persisted `upstream_async` dictionary.
            task: Visual task selecting timeout.

        Returns:
            Tuple of `("completed", images)` or `("pending", None)`.

        Raises:
            AdapterError: When polling fails or DashScope reports task failure.
        """
        status_url = str(handle.get("status_url") or "")
        if not status_url:
            raise AdapterError(SERVICE_ERROR)
        try:
            response = await self._get_client().get(
                status_url,
                headers=self._auth_headers(),
                timeout=self.timeout_for(task),
            )
        except httpx.TimeoutException as exc:
            raise AdapterError(TIMEOUT, retryable=True) from exc
        except httpx.HTTPError as exc:
            raise AdapterError(REQUEST_FAILED, retryable=True) from exc
        if response.status_code != 200:
            _raise_for_error_response(response)
        try:
            body = response.json()
        except ValueError as exc:
            raise AdapterError(SERVICE_ERROR) from exc
        if not isinstance(body, dict):
            raise AdapterError(SERVICE_ERROR)
        _raise_for_dashscope_code(body.get("code"), response=response)
        output = body.get("output")
        if not isinstance(output, dict):
            raise AdapterError(SERVICE_ERROR)
        _raise_for_dashscope_code(output.get("code"), response=response)
        task_status = str(output.get("task_status") or "").upper()
        if task_status in {"FAILED", "CANCELED", "CANCELLED", "UNKNOWN"}:
            raise AdapterError(SERVICE_ERROR)
        if task_status != "SUCCEEDED":
            return "pending", None

        urls: list[str] = []
        choices = output.get("choices")
        if isinstance(choices, list):
            for choice in choices:
                if not isinstance(choice, dict):
                    continue
                message = choice.get("message")
                parts = message.get("content") if isinstance(message, dict) else None
                if isinstance(parts, list):
                    for item in parts:
                        if isinstance(item, dict) and isinstance(
                            item.get("image"), str
                        ):
                            urls.append(item["image"])
        results = output.get("results")
        if not urls and isinstance(results, list):
            for item in results:
                if isinstance(item, dict):
                    candidate = item.get("url") or item.get("image")
                    if isinstance(candidate, str):
                        urls.append(candidate)
        if not urls:
            raise AdapterError(SERVICE_ERROR)
        return "completed", list(
            await asyncio.gather(*(self._download(url) for url in urls))
        )

    async def _download(self, url: str) -> bytes:
        """Download a DashScope result URL immediately.

        Args:
            url: Temporary result URL.

        Returns:
            Image bytes.

        Raises:
            AdapterError: When the download fails.
        """
        try:
            response = await self._get_client().get(url, timeout=60.0)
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
        if response.status_code >= 500:
            raise AdapterError(REQUEST_FAILED, retryable=True)
        if response.status_code != 200 or not response.content:
            raise AdapterError(REQUEST_FAILED)
        return response.content

    async def inpaint(
        self,
        image_data: bytes,
        mask_data: bytes,
        prompt: str,
        reference_images: list[bytes] | None = None,
    ) -> bytes:
        """Edit the full image, then composite only the masked region back.

        Args:
            image_data: Base input image bytes.
            mask_data: Mask image bytes whose alpha marks the editable region.
            prompt: Replacement prompt.
            reference_images: Optional condition images in reference order.

        Returns:
            Composited image bytes at the source resolution.
        """
        if not await asyncio.to_thread(mask_has_selection, mask_data):
            return image_data
        edited = await self._edit(image_data, prompt, reference_images=reference_images)
        return await asyncio.to_thread(
            _composite_inpaint_sync, image_data, edited, mask_data
        )

    async def upscale(self, image_data: bytes, scale: float) -> bytes:
        """Reject upscaling, which the local CV provider serves.

        Args:
            image_data: Base input image bytes.
            scale: Magnification factor.

        Raises:
            AdapterError: Always.
        """
        _ = image_data, scale
        raise AdapterError(SERVICE_ERROR)

    async def generate(
        self,
        prompt: str,
        width: int,
        height: int,
        count: int,
        reference_images: list[bytes] | None = None,
    ) -> list[bytes]:
        """Generate images from a text prompt and optional reference images.

        Args:
            prompt: Text prompt.
            width: Output width.
            height: Output height.
            count: Candidate count.
            reference_images: Optional condition images in reference order.

        Returns:
            Generated image bytes in response order.
        """
        encoded_refs = await asyncio.gather(
            *(asyncio.to_thread(_data_uri, ref) for ref in reference_images or [])
        )
        content = [{"image": uri} for uri in encoded_refs]
        content.append({"text": prompt})
        images = await self._request(
            content,
            self.task_models.get(VisionTask.GENERATE, self.model),
            task=VisionTask.GENERATE,
            width=width,
            height=height,
            count=count,
        )
        needs_alignment = bool(reference_images) or (
            width > 0 and height > 0 and _fit_size(width, height) != (width, height)
        )
        if not needs_alignment:
            return images
        return list(
            await asyncio.gather(
                *(
                    asyncio.to_thread(_resize_to_target_sync, image, width, height)
                    for image in images
                )
            )
        )

    async def remove_background(self, image_data: bytes) -> bytes:
        """Reject background removal, served by local CV.

        Args:
            image_data: Encoded source image.

        Raises:
            AdapterError: Always.
        """
        _ = image_data
        raise AdapterError(SERVICE_ERROR)

    async def segment(
        self,
        image_data: bytes,
        points: list[dict[str, Any]],
        prompt: str | None = None,
    ) -> bytes:
        """Reject segmentation, served by local CV.

        Args:
            image_data: Encoded source image.
            points: Click points.
            prompt: Optional text prompt.

        Raises:
            AdapterError: Always.
        """
        _ = image_data, points, prompt
        raise AdapterError(SERVICE_ERROR)

    async def decompose_layers(self, image_data: bytes) -> dict[str, bytes]:
        """Reject decomposition, served by local CV.

        Args:
            image_data: Encoded source image.

        Raises:
            AdapterError: Always.
        """
        _ = image_data
        raise AdapterError(SERVICE_ERROR)

    async def ocr(self, image_data: bytes) -> list[dict[str, Any]]:
        """Reject OCR, served by local CV.

        Args:
            image_data: Encoded source image.

        Raises:
            AdapterError: Always.
        """
        _ = image_data
        raise AdapterError(SERVICE_ERROR)

    async def relight(self, image_data: bytes, prompt: str) -> bytes:
        """Relight the image through DashScope and align output dimensions.

        Args:
            image_data: Encoded source image.
            prompt: Lighting prompt.

        Returns:
            Relighted image bytes matching the source dimensions.
        """
        edited = await self._edit(image_data, prompt, task=VisionTask.RELIGHT)
        return await asyncio.to_thread(_align_size_sync, image_data, edited)
