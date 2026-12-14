"""Cloud AI vision provider routing each task across declared providers."""

from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import TYPE_CHECKING, Any, cast

from app.core.config import settings
from app.core.metrics import (
    record_provider_call,
    set_provider_circuit_breaker_state,
)
from app.providers.adapters import (
    CREDENTIALS_MISSING,
    RATE_LIMITED,
    TIMEOUT,
    AdapterError,
    MultiReferenceUnsupportedError,
    PromptUnsupportedError,
    UpstreamAsyncPendingError,
    VisionAdapter,
    build_adapters,
)
from app.providers.base import (
    AttemptOutcome,
    BaseVisionProvider,
    ProviderAttempt,
    TaskResult,
)
from app.providers.circuit_breaker import RedisCircuitBreaker
from app.providers.mock_provider import MockVisionProvider
from app.providers.redis_limiter import (
    RedisLeaseSemaphore,
    SemaphoreAcquireTimeoutError,
    provider_semaphore_key,
    user_semaphore_key,
)
from app.providers.tasks import ADAPTER_METHODS, VisionTask
from app.services.image_svc import alpha_mask_png, inspect_image_bytes
from app.services.provider_settings_svc import build_user_provider_configs

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    import uuid

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

NO_PROVIDER = "No provider declares this task"
DEFER_RETRY_THRESHOLD_SECONDS = 15.0

TaskOutput = bytes | list[bytes] | dict[str, bytes] | list[dict[str, Any]]


def _adapter_api_key(adapter: VisionAdapter) -> str | None:
    """Extract the adapter's API key attribute for key-hash bucket isolation.

    Args:
        adapter: Vision provider adapter instance.

    Returns:
        API key string if present, otherwise None.
    """
    key = getattr(adapter, "api_key", None) or getattr(adapter, "_api_key", None)
    return str(key) if key else None


class ProviderUnavailableError(RuntimeError):
    """Raised when every declared provider failed and mock fallback is disabled."""

    def __init__(self, reason: str) -> None:
        """Initialize the error with a credential-free fallback reason.

        Args:
            reason: Safe reason describing the final failed attempt.
        """
        super().__init__(reason)
        self.reason = reason


class ProviderTimeoutError(ProviderUnavailableError):
    """Raised when the final provider attempt exceeded its configured timeout."""


class ProviderRateLimitedError(ProviderUnavailableError):
    """Raised when every attempt was rejected by provider rate limiting."""

    def __init__(self, reason: str, retry_after: float | None = None) -> None:
        """Initialize the error with the provider-advertised delay.

        Args:
            reason: Safe reason describing the final failed attempt.
            retry_after: Delay in seconds requested by the provider, if any.
        """
        super().__init__(reason)
        self.retry_after = retry_after


class ProviderDeferredRetryError(ProviderRateLimitedError):
    """Raised when rate-limit delay exceeds the inline sleep threshold."""


class CloudAPIProvider(BaseVisionProvider):
    """Task-aware dispatcher trying declared providers, then the mock fallback."""

    def __init__(
        self,
        mock_fallback: BaseVisionProvider | None = None,
        adapters: list[VisionAdapter] | None = None,
        mode: str | None = None,
        strict: bool | None = None,
        profile: str | None = None,
        http_client: httpx.AsyncClient | None = None,
        redis_client: Any | None = None,  # ruff: ignore[any-type]
        circuit_breaker: RedisCircuitBreaker | None = None,
    ) -> None:
        """Initialize the dispatcher with its providers and fallback.

        Args:
            mock_fallback: Provider used when every remote attempt fails.
            adapters: Ordered adapters; defaults to the configured providers.
            mode: Routing mode (`mock`, `real`, or `hybrid`); defaults to settings.
            strict: Whether to fail instead of falling back to mock.
            profile: Provider profile name; defaults to settings.
            http_client: Optional shared HTTP/2 client reused across adapters.
            redis_client: Optional Redis client for semaphores and circuit breaker.
            circuit_breaker: Optional explicit circuit breaker instance.
        """
        self.mock_fallback = mock_fallback or MockVisionProvider(step_delay=0.0)
        self._http_client = http_client
        self._redis_client = redis_client
        self._circuit_breaker = circuit_breaker or RedisCircuitBreaker(
            redis_client=redis_client
        )
        self.adapters = (
            adapters
            if adapters is not None
            else build_adapters(settings.image_providers(), client=http_client)
        )
        self.mode = mode if mode is not None else settings.vision_provider_mode
        self.strict = strict if strict is not None else settings.vision_provider_strict
        self._profile = profile

    @classmethod
    async def for_user(
        cls,
        db: AsyncSession,
        user_id: uuid.UUID,
        *,
        http_client: httpx.AsyncClient | None = None,
        redis_client: Any | None = None,  # ruff: ignore[any-type]
    ) -> CloudAPIProvider:
        """Build a provider isolated to one user's BYOK configuration.

        Args:
            db: Active database session used to load the user's settings.
            user_id: Owner whose credentials and profile apply.
            http_client: Optional shared HTTP/2 client reused across adapters.
            redis_client: Optional Redis client for semaphores and circuit breaker.

        Returns:
            Provider router with per-user adapters; other users' keys are never
            included.
        """
        providers, profile = await build_user_provider_configs(db, user_id)
        return cls(
            adapters=build_adapters(providers, client=http_client),
            profile=profile,
            http_client=http_client,
            redis_client=redis_client,
        )

    async def run_task(
        self,
        task: VisionTask,
        *,
        user_id: uuid.UUID | str | None = None,
        **kwargs: Any,  # ruff: ignore[any-type] - heterogeneous args
    ) -> TaskResult:
        """Execute a task against providers that declare it, in priority order.

        Args:
            task: Visual task to execute.
            user_id: Optional owner used for the per-user concurrency limit.
            **kwargs: Task-specific arguments forwarded to the adapter method.

        Returns:
            Task output with provider provenance, fallback reason, and cost.

        Raises:
            MultiReferenceUnsupportedError: When reference images are supplied
                but no configured provider accepts them for this task.
            PromptUnsupportedError: When a provider cannot honor prompt guidance.
            UpstreamAsyncPendingError: When an upstream async task is pending poll.
            ProviderDeferredRetryError: When rate-limit retry_after exceeds 15s.
            ProviderRateLimitedError: When every attempt was rate limited.
            ProviderTimeoutError: When the final attempt timed out and mock is off.
            ProviderUnavailableError: When every provider failed and mock is off.
        """
        references = kwargs.get("reference_images")
        has_references = isinstance(references, list) and bool(references)
        candidates = self._adapters_for(task)
        if has_references:
            candidates = [
                adapter
                for adapter in candidates
                if task in adapter.multi_reference_tasks
            ]
            if not candidates:
                raise MultiReferenceUnsupportedError(task.value)

        if self.mode == "mock":
            if has_references:
                raise MultiReferenceUnsupportedError(task.value)
            result = await self.mock_fallback.run_task(task, **kwargs)
            return TaskResult(
                output=result.output,
                source="mock",
                fallback_reason="mock mode",
                cost=0.0,
            )

        if (
            task == VisionTask.DECOMPOSE_LAYERS
            and not candidates
            and self._can_compose_decompose()
        ):
            return await self._run_composite_decompose_layers(
                image_data=cast("bytes", kwargs["image_data"]),
                user_id=user_id,
            )

        last_reason = CREDENTIALS_MISSING if not candidates else NO_PROVIDER
        last_retry_after: float | None = None
        deferred_retry_after: float | None = None
        attempts: list[ProviderAttempt] = []
        for adapter in candidates:
            method = getattr(adapter, ADAPTER_METHODS[task])
            model = adapter.task_models.get(task, adapter.model)
            adapter_key = _adapter_api_key(adapter)
            allowed, is_probe = await self._circuit_breaker.before_call(
                adapter.name,
                adapter_key,
                probe_ttl_seconds=max(30, int(adapter.timeout_for(task))),
            )
            if not allowed:
                set_provider_circuit_breaker_state(adapter.name, "OPEN")
                record_provider_call(adapter.name, task.value, "circuit_open")
                attempts.append(
                    self._attempt(
                        task,
                        adapter.name,
                        model,
                        0,
                        "circuit_open",
                        time.perf_counter(),
                    )
                )
                continue
            if is_probe:
                set_provider_circuit_breaker_state(adapter.name, "HALF_OPEN")
            for attempt in range(adapter.max_retries + 1):
                started = time.perf_counter()
                try:
                    output: TaskOutput = await self._call_adapter(
                        adapter, method, task, kwargs, user_id
                    )
                except PromptUnsupportedError:
                    if is_probe:
                        await self._circuit_breaker.release_probe(
                            adapter.name, adapter_key
                        )
                    raise
                except UpstreamAsyncPendingError:
                    # Submit succeeded and upstream is processing asynchronously.
                    if is_probe:
                        await self._circuit_breaker.release_probe(
                            adapter.name, adapter_key
                        )
                    raise
                except SemaphoreAcquireTimeoutError:
                    # Local/user concurrency wait timeout must not poison provider CB.
                    if is_probe:
                        await self._circuit_breaker.release_probe(
                            adapter.name, adapter_key
                        )
                    record_provider_call(
                        adapter.name,
                        task.value,
                        "timeout",
                        time.perf_counter() - started,
                    )
                    last_reason = TIMEOUT
                    last_retry_after = None
                    attempts.append(
                        self._attempt(
                            task, adapter.name, model, attempt, "timeout", started
                        )
                    )
                    break
                except TimeoutError:
                    last_reason = TIMEOUT
                    last_retry_after = None
                    tripped = await self._circuit_breaker.record_failure(
                        adapter.name, adapter_key, is_probe=is_probe
                    )
                    if is_probe or tripped:
                        set_provider_circuit_breaker_state(adapter.name, "OPEN")
                    record_provider_call(
                        adapter.name,
                        task.value,
                        "timeout",
                        time.perf_counter() - started,
                    )
                    attempts.append(
                        self._attempt(
                            task, adapter.name, model, attempt, "timeout", started
                        )
                    )
                    if is_probe or attempt >= adapter.max_retries:
                        break
                    await self._backoff(attempt, None)
                    continue
                except AdapterError as exc:
                    last_reason = exc.reason
                    last_retry_after = exc.retry_after
                    outcome: AttemptOutcome = (
                        "rate_limited" if exc.reason == RATE_LIMITED else "failed"
                    )
                    record_provider_call(
                        adapter.name,
                        task.value,
                        "error",
                        time.perf_counter() - started,
                    )
                    attempts.append(
                        self._attempt(
                            task, adapter.name, model, attempt, outcome, started
                        )
                    )
                    if (
                        exc.reason == RATE_LIMITED
                        and exc.retry_after is not None
                        and exc.retry_after > DEFER_RETRY_THRESHOLD_SECONDS
                    ):
                        if is_probe:
                            await self._circuit_breaker.release_probe(
                                adapter.name, adapter_key
                            )
                        deferred_retry_after = self._compute_backoff_delay(
                            attempt, exc.retry_after
                        )
                        break
                    if exc.retryable:
                        tripped = await self._circuit_breaker.record_failure(
                            adapter.name, adapter_key, is_probe=is_probe
                        )
                        if is_probe or tripped:
                            set_provider_circuit_breaker_state(adapter.name, "OPEN")
                    elif is_probe:
                        await self._circuit_breaker.release_probe(
                            adapter.name, adapter_key
                        )
                    if is_probe or not exc.retryable or attempt >= adapter.max_retries:
                        break
                    await self._backoff(attempt, exc.retry_after)
                    continue
                await self._circuit_breaker.record_success(
                    adapter.name, adapter_key, is_probe=is_probe
                )
                set_provider_circuit_breaker_state(adapter.name, "CLOSED")
                record_provider_call(
                    adapter.name,
                    task.value,
                    "success",
                    time.perf_counter() - started,
                )
                attempts.append(
                    self._attempt(
                        task,
                        adapter.name,
                        model,
                        attempt,
                        "succeeded",
                        started,
                        used=True,
                    )
                )
                return TaskResult(
                    output=output,
                    source=f"cloud:{adapter.name}/{model}",
                    fallback_reason=None,
                    cost=adapter.cost_per_call,
                    attempts=tuple(attempts),
                )

        if deferred_retry_after is not None:
            raise ProviderDeferredRetryError(RATE_LIMITED, deferred_retry_after)

        if not self._mock_allowed or has_references:
            if last_reason == RATE_LIMITED:
                raise ProviderRateLimitedError(last_reason, last_retry_after)
            if last_reason == TIMEOUT:
                raise ProviderTimeoutError(last_reason)
            raise ProviderUnavailableError(last_reason)

        logger.info("All providers failed for %s; using MockVisionProvider", task)
        result = await self.mock_fallback.run_task(task, **kwargs)
        return TaskResult(
            output=result.output,
            source="mock",
            fallback_reason=last_reason,
            cost=0.0,
            attempts=tuple(attempts),
        )

    @staticmethod
    def _attempt(
        task: VisionTask,
        provider: str,
        model: str,
        attempt_index: int,
        outcome: AttemptOutcome,
        started: float,
        *,
        used: bool = False,
    ) -> ProviderAttempt:
        """Build one provider attempt record.

        Args:
            task: Visual task being executed.
            provider: Adapter name serving the attempt.
            model: Model identifier used for the task.
            attempt_index: Zero-based retry index for this adapter.
            outcome: Attempt result classification.
            started: `time.perf_counter()` value captured before the call.
            used: Whether this attempt produced the returned output.

        Returns:
            Immutable attempt record.
        """
        return ProviderAttempt(
            task=task.value,
            provider=provider,
            model=model,
            ordinal=attempt_index + 1,
            outcome=outcome,
            duration_ms=int((time.perf_counter() - started) * 1000),
            used=used,
        )

    async def _call_adapter(
        self,
        adapter: VisionAdapter,
        method: Callable[..., Awaitable[TaskOutput]],
        task: VisionTask,
        kwargs: dict[str, Any],
        user_id: uuid.UUID | str | None,
    ) -> TaskOutput:
        """Call one adapter attempt under the provider and user limits.

        Args:
            adapter: Adapter serving the call.
            method: Bound adapter method to invoke.
            task: Visual task being executed.
            kwargs: Task-specific arguments.
            user_id: Optional owner used for the per-user limit.

        Returns:
            Adapter output.
        """
        timeout = adapter.timeout_for(task)
        lease_ttl_ms = max(int(timeout * 1000) + 15_000, 60_000)
        provider_semaphore = RedisLeaseSemaphore(
            provider_semaphore_key(adapter.name, _adapter_api_key(adapter)),
            settings.provider_concurrency_limit,
            lease_ttl_ms=lease_ttl_ms,
            acquire_timeout=timeout,
            redis_client=self._redis_client,
        )
        if user_id is None:
            async with provider_semaphore:
                return await asyncio.wait_for(method(**kwargs), timeout=timeout)
        user_semaphore = RedisLeaseSemaphore(
            user_semaphore_key(user_id),
            settings.user_concurrency_limit,
            lease_ttl_ms=lease_ttl_ms,
            acquire_timeout=timeout,
            redis_client=self._redis_client,
        )
        async with user_semaphore, provider_semaphore:
            return await asyncio.wait_for(method(**kwargs), timeout=timeout)

    @staticmethod
    def _compute_backoff_delay(attempt: int, retry_after: float | None) -> float:
        """Compute bounded, jittered backoff delay in seconds.

        Args:
            attempt: Zero-based failed attempt index.
            retry_after: Provider-advertised delay, capped when present.

        Returns:
            Delay in seconds with jitter.
        """
        if retry_after is not None:
            return min(
                max(0.0, retry_after), settings.provider_retry_cap_seconds
            ) + random.uniform(0.0, 1.0)
        ceiling = min(
            settings.provider_retry_cap_seconds,
            settings.provider_retry_base_seconds * (2**attempt),
        )
        return ceiling / 2 + random.uniform(0, ceiling / 2)

    @classmethod
    async def _backoff(cls, attempt: int, retry_after: float | None) -> None:
        """Wait before retrying a retryable provider failure.

        Args:
            attempt: Zero-based failed attempt index.
            retry_after: Provider-advertised delay, capped and jittered when present.
        """
        delay = cls._compute_backoff_delay(attempt, retry_after)
        if delay > 0:
            await asyncio.sleep(delay)

    async def generate_image(
        self,
        prompt: str,
        width: int = 1024,
        height: int = 1024,
        count: int = 1,
        reference_images: list[bytes] | None = None,
    ) -> list[bytes]:
        """Generate images, discarding provenance.

        Args:
            prompt: Text prompt describing scene.
            width: Output width in pixels.
            height: Output height in pixels.
            count: Number of images.
            reference_images: Optional condition images in reference order.

        Returns:
            List of raw image bytes.
        """
        result = await self.run_task(
            VisionTask.GENERATE,
            prompt=prompt,
            width=width,
            height=height,
            count=count,
            reference_images=reference_images,
        )
        return cast("list[bytes]", result.output)

    async def remove_background(self, image_data: bytes) -> bytes:
        """Remove background through the task router.

        Args:
            image_data: Raw input image bytes.

        Returns:
            RGBA PNG bytes with transparent alpha.
        """
        result = await self.run_task(
            VisionTask.REMOVE_BACKGROUND, image_data=image_data
        )
        return cast("bytes", result.output)

    async def segment(
        self,
        image_data: bytes,
        points: list[dict[str, Any]],
        prompt: str | None = None,
    ) -> bytes:
        """Compute a segmentation mask through the task router.

        Args:
            image_data: Raw input image bytes.
            points: Positive and negative click points.
            prompt: Optional text description of the region to isolate.

        Returns:
            Alpha PNG mask bytes.
        """
        result = await self.run_task(
            VisionTask.SEGMENT,
            image_data=image_data,
            points=points,
            prompt=prompt,
        )
        return cast("bytes", result.output)

    async def decompose_layers(self, image_data: bytes) -> dict[str, bytes]:
        """Decompose layers through the task router.

        Args:
            image_data: Raw input image bytes.

        Returns:
            Mapping of layer roles to image bytes.
        """
        result = await self.run_task(VisionTask.DECOMPOSE_LAYERS, image_data=image_data)
        return cast("dict[str, bytes]", result.output)

    async def ocr(self, image_data: bytes) -> list[dict[str, Any]]:
        """Detect text boxes through the task router.

        Args:
            image_data: Raw input image bytes.

        Returns:
            Normalized text boxes, or an empty list when no text is found.
        """
        result = await self.run_task(VisionTask.OCR, image_data=image_data)
        return cast("list[dict[str, Any]]", result.output)

    async def inpaint(
        self,
        image_data: bytes,
        mask_data: bytes,
        prompt: str,
        reference_images: list[bytes] | None = None,
    ) -> bytes:
        """Inpaint image region through the task router.

        Args:
            image_data: Input image bytes.
            mask_data: Mask image bytes.
            prompt: Inpainting prompt.
            reference_images: Optional condition images in reference order.

        Returns:
            Inpainted image bytes.
        """
        result = await self.run_task(
            VisionTask.INPAINT,
            image_data=image_data,
            mask_data=mask_data,
            prompt=prompt,
            reference_images=reference_images,
        )
        return cast("bytes", result.output)

    async def relight(self, image_data: bytes, prompt: str) -> bytes:
        """Relight image through the task router.

        Args:
            image_data: Input image bytes.
            prompt: Lighting prompt.

        Returns:
            Relighted image bytes.
        """
        result = await self.run_task(
            VisionTask.RELIGHT, image_data=image_data, prompt=prompt
        )
        return cast("bytes", result.output)

    async def upscale(self, image_data: bytes, scale: float = 2.0) -> bytes:
        """Upscale image through the task router.

        Args:
            image_data: Input image bytes.
            scale: Upscale factor.

        Returns:
            Upscaled image bytes.
        """
        result = await self.run_task(
            VisionTask.UPSCALE, image_data=image_data, scale=scale
        )
        return cast("bytes", result.output)

    def capabilities(self) -> list[dict[str, object]]:
        """Report which providers serve each task and whether mock is the fallback.

        Returns:
            One credential-free row per visual task.
        """
        rows: list[dict[str, object]] = []
        for task in VisionTask:
            adapters = self._adapters_for(task)
            providers = [adapter.name for adapter in adapters]
            if task == VisionTask.DECOMPOSE_LAYERS and self._can_compose_decompose():
                remove_adapters = self._adapters_for(VisionTask.REMOVE_BACKGROUND)
                inpaint_adapters = self._adapters_for(VisionTask.INPAINT)
                providers = list(
                    dict.fromkeys(
                        [
                            *(adapter.name for adapter in remove_adapters),
                            *(adapter.name for adapter in inpaint_adapters),
                        ]
                    )
                )
            rows.append(
                {
                    "task": task.value,
                    "providers": providers,
                    "resolves_to_mock": self.mode == "mock"
                    or (not providers and self._mock_allowed),
                    "supports_multi_reference": self.mode != "mock"
                    and any(
                        task in adapter.multi_reference_tasks for adapter in adapters
                    ),
                }
            )
        return rows

    def _can_compose_decompose(self) -> bool:
        """Return whether decompose_layers can be composed across providers."""
        return (
            not self._adapters_for(VisionTask.DECOMPOSE_LAYERS)
            and bool(self._adapters_for(VisionTask.REMOVE_BACKGROUND))
            and bool(self._adapters_for(VisionTask.INPAINT))
        )

    async def _run_composite_decompose_layers(
        self,
        *,
        image_data: bytes,
        user_id: uuid.UUID | str | None = None,
    ) -> TaskResult:
        """Compose layer decomposition from remove_background and inpaint adapters.

        Args:
            image_data: Raw input image bytes.
            user_id: Optional owner used for per-user concurrency limits.

        Returns:
            TaskResult mapping `subject` and `background` PNG bytes.
        """
        remove_result = await self.run_task(
            VisionTask.REMOVE_BACKGROUND,
            user_id=user_id,
            image_data=image_data,
        )
        if remove_result.source == "mock":
            mock_result = await self.mock_fallback.run_task(
                VisionTask.DECOMPOSE_LAYERS, image_data=image_data
            )
            return TaskResult(
                output=mock_result.output,
                source="mock",
                fallback_reason=remove_result.fallback_reason,
                cost=0.0,
                attempts=remove_result.attempts,
            )

        subject = cast("bytes", remove_result.output)
        meta, _ = await asyncio.to_thread(inspect_image_bytes, image_data)
        mask = await asyncio.to_thread(alpha_mask_png, subject, meta.width, meta.height)
        inpaint_result = await self.run_task(
            VisionTask.INPAINT,
            user_id=user_id,
            image_data=image_data,
            mask_data=mask,
            prompt="Remove the foreground subject and repair the background naturally.",
        )
        combined_attempts = remove_result.attempts + inpaint_result.attempts
        if inpaint_result.source == "mock":
            mock_result = await self.mock_fallback.run_task(
                VisionTask.DECOMPOSE_LAYERS, image_data=image_data
            )
            return TaskResult(
                output=mock_result.output,
                source="mock",
                fallback_reason=inpaint_result.fallback_reason,
                cost=remove_result.cost,
                attempts=combined_attempts,
            )

        background = cast("bytes", inpaint_result.output)
        remove_source = remove_result.source.removeprefix("cloud:")
        inpaint_source = inpaint_result.source.removeprefix("cloud:")
        return TaskResult(
            output={"subject": subject, "background": background},
            source=f"cloud:composite({remove_source}+{inpaint_source})",
            fallback_reason=None,
            cost=remove_result.cost + inpaint_result.cost,
            attempts=combined_attempts,
        )

    @property
    def profile(self) -> str:
        """Active provider profile name.

        Returns:
            `budget`, `performance`, or `custom`.
        """
        return self._profile or settings.provider_profile

    def _adapters_for(self, task: VisionTask) -> list[VisionAdapter]:
        """Return adapters declaring support for one task, in priority order.

        Args:
            task: Visual task to route.

        Returns:
            Declaring adapters in attempt order.
        """
        return [adapter for adapter in self.adapters if task in adapter.supported_tasks]

    @property
    def _mock_allowed(self) -> bool:
        """Whether this routing mode may fall back to the mock provider."""
        return self.mode == "mock" or (self.mode == "hybrid" and not self.strict)
