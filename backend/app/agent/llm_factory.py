"""Unified ChatOpenAI client factory with HTTP/2 pooling and circuit breaker."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import importlib.util
import json
import logging
import time
from typing import TYPE_CHECKING, Any, ClassVar, Literal, Protocol

import httpx
from langchain_openai import ChatOpenAI
from openai import APIConnectionError, APIStatusError, APITimeoutError
from pydantic import SecretStr

from app.core.config import settings

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from langchain_core.language_models import LanguageModelInput
    from langchain_core.messages import AIMessage
    from langchain_core.runnables import Runnable

logger = logging.getLogger(__name__)

CircuitState = Literal["CLOSED", "OPEN", "HALF_OPEN"]

_DEFAULT_CONNECT_TIMEOUT = 5.0
_DEFAULT_READ_TIMEOUT = 25.0
_DEFAULT_WRITE_TIMEOUT = 10.0
_DEFAULT_POOL_TIMEOUT = 5.0
_DEFAULT_MAX_RETRIES = 1
_DEFAULT_MAX_CONNECTIONS = 200
_DEFAULT_MAX_KEEPALIVE_CONNECTIONS = 50
_DEFAULT_TURN_TIMEOUT = 45.0
_DEFAULT_VERIFY_TIMEOUT = 30.0
_DEFAULT_CIRCUIT_FAILURE_THRESHOLD = 5
_DEFAULT_CIRCUIT_COOLDOWN_SECONDS = 30.0
_breaker_clock: Callable[[], float] = time.monotonic


def set_circuit_breaker_clock(clock: Callable[[], float]) -> None:
    """Override the monotonic clock used by new circuit breakers (for tests).

    Args:
        clock: Callable returning monotonic seconds.
    """
    global _breaker_clock
    _breaker_clock = clock


class _AsyncInvokable[T_co](Protocol):
    """Protocol for async LLM/VLM runnables exposing `ainvoke`."""

    async def ainvoke(self, input: Any, **kwargs: Any) -> T_co:  # ruff: ignore[any-type]
        """Invoke the runnable asynchronously."""
        ...


def get_llm_timeout() -> httpx.Timeout:
    """Return the standardized per-call httpx.Timeout for LLM/VLM requests.

    Returns:
        Configured `httpx.Timeout(connect=5.0, read=25.0, write=10.0, pool=5.0)`.
    """
    connect = float(
        getattr(settings, "llm_connect_timeout_seconds", _DEFAULT_CONNECT_TIMEOUT)
    )
    read = float(getattr(settings, "llm_read_timeout_seconds", _DEFAULT_READ_TIMEOUT))
    write = float(
        getattr(settings, "llm_write_timeout_seconds", _DEFAULT_WRITE_TIMEOUT)
    )
    pool = float(getattr(settings, "llm_pool_timeout_seconds", _DEFAULT_POOL_TIMEOUT))
    return httpx.Timeout(connect=connect, read=read, write=write, pool=pool)


def get_llm_max_retries() -> int:
    """Return the bounded SDK retry count for LLM/VLM calls.

    Returns:
        Maximum retry count (default `1`).
    """
    return int(getattr(settings, "llm_max_retries", _DEFAULT_MAX_RETRIES))


def get_turn_timeout_seconds() -> float:
    """Return the outer turn budget in seconds for `create_turn` / `run_react_loop`.

    Returns:
        Outer turn timeout budget in seconds (default `45.0`).
    """
    return float(getattr(settings, "llm_turn_timeout_seconds", _DEFAULT_TURN_TIMEOUT))


def get_verify_timeout_seconds() -> float:
    """Return the outer verification budget in seconds for `verify_plan`.

    Returns:
        Outer verification timeout budget in seconds (default `30.0`).
    """
    return float(
        getattr(settings, "llm_verify_timeout_seconds", _DEFAULT_VERIFY_TIMEOUT)
    )


def normalize_base_url(base_url: str | None) -> str:
    """Normalize an OpenAI-compatible base URL for stable cache and breaker keys.

    Args:
        base_url: Optional API base URL string.

    Returns:
        Trimmed URL string without trailing slash (or empty string when unset).
    """
    return (base_url or "").strip().rstrip("/")


def hash_api_key(api_key: str) -> str:
    """Return a non-reversible 16-char SHA-256 prefix for API key cache isolation.

    Args:
        api_key: Raw API key string.

    Returns:
        16-character hexadecimal digest prefix.
    """
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]


def _http2_available() -> bool:
    """Return True when the optional `h2` HTTP/2 transport package is installed.

    Returns:
        True if `h2` can be imported, else False.
    """
    return importlib.util.find_spec("h2") is not None


def _tools_fingerprint(tools: Sequence[dict[str, Any]] | None) -> str:
    """Compute a stable fingerprint for bound tool schemas.

    Args:
        tools: Optional sequence of OpenAI tool schema dictionaries.

    Returns:
        16-character SHA-256 hex digest, or empty string when unbound.
    """
    if not tools:
        return ""
    serialized = json.dumps(
        list(tools), sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:16]


class LLMCircuitOpenError(RuntimeError):
    """Raised when the circuit breaker for an LLM endpoint is OPEN."""

    def __init__(
        self,
        model_name: str,
        base_url: str,
        retry_after_seconds: float,
    ) -> None:
        """Initialize the circuit-open error.

        Args:
            model_name: Target model identifier.
            base_url: Normalized endpoint base URL.
            retry_after_seconds: Remaining seconds until the next half-open probe.
        """
        super().__init__(
            f"LLM circuit breaker is OPEN for model={model_name!r} "
            f"(retry_after={retry_after_seconds:.1f}s)"
        )
        self.model_name = model_name
        self.base_url = base_url
        self.retry_after_seconds = max(0.0, retry_after_seconds)


def is_circuit_breaker_failure(exc: BaseException) -> bool:
    """Determine whether an exception counts toward tripping the circuit breaker.

    Only upstream 5xx errors, timeouts, and transport/connection errors trip the
    breaker. HTTP 4xx client/validation/auth errors NEVER trip the breaker.

    Args:
        exc: Exception raised by an LLM/VLM invocation.

    Returns:
        True if the failure indicates upstream unavailability or stall.
    """
    if isinstance(exc, LLMCircuitOpenError):
        return False

    if isinstance(
        exc,
        (
            TimeoutError,
            APITimeoutError,
            APIConnectionError,
            httpx.TimeoutException,
            httpx.ConnectError,
            httpx.RemoteProtocolError,
        ),
    ):
        return True

    if isinstance(exc, APIStatusError):
        status_code = getattr(exc, "status_code", None)
        if isinstance(status_code, int):
            return status_code >= 500
        return False

    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code >= 500

    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int):
        return status_code >= 500

    return False


@dataclass
class EndpointCircuitBreaker:
    """Per-(model, base_url) sliding-window circuit breaker."""

    model_name: str
    base_url: str
    failure_threshold: int = _DEFAULT_CIRCUIT_FAILURE_THRESHOLD
    cooldown_seconds: float = _DEFAULT_CIRCUIT_COOLDOWN_SECONDS
    clock: Callable[[], float] = time.monotonic
    state: CircuitState = "CLOSED"
    consecutive_failures: int = 0
    opened_at: float | None = None
    half_open_probe_in_flight: bool = False

    def before_call(self) -> None:
        """Gate an outgoing call, raising `LLMCircuitOpenError` when OPEN.

        Raises:
            LLMCircuitOpenError: When the circuit is OPEN or a HALF_OPEN probe
                is already in progress.
        """
        if self.state == "CLOSED":
            return

        now = self.clock()
        if self.state == "OPEN":
            opened_at = self.opened_at if self.opened_at is not None else now
            elapsed = now - opened_at
            if elapsed < self.cooldown_seconds:
                raise LLMCircuitOpenError(
                    self.model_name,
                    self.base_url,
                    self.cooldown_seconds - elapsed,
                )
            self.state = "HALF_OPEN"
            self.half_open_probe_in_flight = True
            return

        if self.half_open_probe_in_flight:
            raise LLMCircuitOpenError(self.model_name, self.base_url, 1.0)
        self.half_open_probe_in_flight = True

    def release_probe(self) -> None:
        """Release an in-flight HALF_OPEN probe slot without recording failure.

        Used when an awaited upstream call is cancelled (`asyncio.CancelledError`)
        so the breaker does not stay permanently wedged in `HALF_OPEN`.
        """
        if self.state == "HALF_OPEN":
            self.half_open_probe_in_flight = False

    def record_success(self) -> None:
        """Record a successful upstream call and close the circuit."""
        self.consecutive_failures = 0
        self.state = "CLOSED"
        self.opened_at = None
        self.half_open_probe_in_flight = False

    def record_failure(self, exc: BaseException) -> None:
        """Record an exception from an upstream call.

        Args:
            exc: Exception raised during the call.
        """
        was_half_open = self.state == "HALF_OPEN"
        if was_half_open:
            self.half_open_probe_in_flight = False

        if not is_circuit_breaker_failure(exc):
            if was_half_open:
                self.consecutive_failures = 0
                self.state = "CLOSED"
                self.opened_at = None
            return

        if was_half_open:
            self.state = "OPEN"
            self.opened_at = self.clock()
            self.consecutive_failures = self.failure_threshold
            logger.warning(
                "LLM circuit breaker re-opened after half-open probe failure: "
                "model=%s base_url=%s",
                self.model_name,
                self.base_url,
            )
            return

        self.consecutive_failures += 1
        if self.consecutive_failures >= self.failure_threshold:
            self.state = "OPEN"
            self.opened_at = self.clock()
            logger.warning(
                "LLM circuit breaker OPENED after %d consecutive failures: "
                "model=%s base_url=%s",
                self.consecutive_failures,
                self.model_name,
                self.base_url,
            )


ClientCacheKey = tuple[str, str, str, float, str]
BreakerKey = tuple[str, str]


class LLMClientFactory:
    """Process-wide factory for pooled HTTP/2 ChatOpenAI clients and breakers."""

    _http_client: ClassVar[httpx.AsyncClient | None] = None
    _client_cache: ClassVar[dict[ClientCacheKey, ChatOpenAI]] = {}
    _bound_cache: ClassVar[
        dict[ClientCacheKey, Runnable[LanguageModelInput, AIMessage]]
    ] = {}
    _breakers: ClassVar[dict[BreakerKey, EndpointCircuitBreaker]] = {}

    @classmethod
    def get_http_client(cls) -> httpx.AsyncClient:
        """Return the shared long-lived `httpx.AsyncClient` transport pool.

        Returns:
            Shared `httpx.AsyncClient` with HTTP/2 enabled when `h2` is installed.
        """
        if cls._http_client is None or cls._http_client.is_closed:
            max_connections = int(
                getattr(settings, "llm_max_connections", _DEFAULT_MAX_CONNECTIONS)
            )
            max_keepalive = int(
                getattr(
                    settings,
                    "llm_max_keepalive_connections",
                    _DEFAULT_MAX_KEEPALIVE_CONNECTIONS,
                )
            )
            cls._http_client = httpx.AsyncClient(
                http2=_http2_available(),
                limits=httpx.Limits(
                    max_connections=max_connections,
                    max_keepalive_connections=max_keepalive,
                ),
                timeout=get_llm_timeout(),
            )
        return cls._http_client

    @classmethod
    async def close_http_client(cls) -> None:
        """Close the shared `httpx.AsyncClient` and drop cached client references."""
        client = cls._http_client
        cls._http_client = None
        cls._client_cache.clear()
        cls._bound_cache.clear()
        if client is not None and not client.is_closed:
            await client.aclose()

    @classmethod
    def get_chat_model(
        cls,
        *,
        model_name: str,
        base_url: str | None = None,
        api_key: str | None = None,
        temperature: float = 0.0,
    ) -> ChatOpenAI:
        """Return a cached `ChatOpenAI` bound to the shared HTTP/2 transport pool.

        Args:
            model_name: Model identifier.
            base_url: Optional OpenAI-compatible base URL.
            api_key: Optional API key (defaults to `"local"` when omitted).
            temperature: Sampling temperature.

        Returns:
            Cached `ChatOpenAI` instance configured with standardized timeout
            and `max_retries=1`.
        """
        cleaned_model = model_name.strip()
        norm_url = normalize_base_url(base_url)
        resolved_key = api_key or "local"
        key: ClientCacheKey = (
            cleaned_model,
            norm_url,
            hash_api_key(resolved_key),
            float(temperature),
            "",
        )
        cached = cls._client_cache.get(key)
        if cached is not None:
            return cached

        http_client = cls.get_http_client()
        client = ChatOpenAI(
            model=cleaned_model,
            base_url=norm_url or None,
            api_key=SecretStr(resolved_key),
            temperature=temperature,
            timeout=get_llm_timeout(),
            max_retries=get_llm_max_retries(),
            http_async_client=http_client,
        )
        cls._client_cache[key] = client
        return client

    @classmethod
    def get_bound_chat_model(
        cls,
        *,
        model_name: str,
        tools: Sequence[dict[str, Any]],
        base_url: str | None = None,
        api_key: str | None = None,
        temperature: float = 0.0,
    ) -> Runnable[LanguageModelInput, AIMessage]:
        """Return a cached tool-bound `ChatOpenAI` runnable.

        Args:
            model_name: Model identifier.
            tools: OpenAI-compatible tool schema definitions to bind.
            base_url: Optional OpenAI-compatible base URL.
            api_key: Optional API key.
            temperature: Sampling temperature.

        Returns:
            Cached `Runnable` with tool schemas bound.
        """
        cleaned_model = model_name.strip()
        norm_url = normalize_base_url(base_url)
        resolved_key = api_key or "local"
        tools_fp = _tools_fingerprint(tools)
        key: ClientCacheKey = (
            cleaned_model,
            norm_url,
            hash_api_key(resolved_key),
            float(temperature),
            tools_fp,
        )
        cached = cls._bound_cache.get(key)
        if cached is not None:
            return cached

        base_model = cls.get_chat_model(
            model_name=cleaned_model,
            base_url=base_url,
            api_key=resolved_key,
            temperature=temperature,
        )
        bound = base_model.bind_tools(list(tools))
        cls._bound_cache[key] = bound
        return bound

    @classmethod
    def get_circuit_breaker(
        cls,
        model_name: str,
        base_url: str | None = None,
    ) -> EndpointCircuitBreaker:
        """Return the per-(model, base_url) circuit breaker.

        Args:
            model_name: Target model identifier.
            base_url: Optional endpoint base URL.

        Returns:
            `EndpointCircuitBreaker` instance for the endpoint.
        """
        key: BreakerKey = (model_name.strip(), normalize_base_url(base_url))
        breaker = cls._breakers.get(key)
        if breaker is None:
            threshold = int(
                getattr(
                    settings,
                    "llm_circuit_failure_threshold",
                    _DEFAULT_CIRCUIT_FAILURE_THRESHOLD,
                )
            )
            cooldown = float(
                getattr(
                    settings,
                    "llm_circuit_cooldown_seconds",
                    _DEFAULT_CIRCUIT_COOLDOWN_SECONDS,
                )
            )
            breaker = EndpointCircuitBreaker(
                model_name=key[0],
                base_url=key[1],
                failure_threshold=threshold,
                cooldown_seconds=cooldown,
                clock=_breaker_clock,
            )
            cls._breakers[key] = breaker
        return breaker

    @classmethod
    def clear_cache(cls, *, reset_breakers: bool = True) -> None:
        """Clear cached LLM clients (and optionally reset circuit breakers).

        Args:
            reset_breakers: When True, also clear all per-endpoint circuit breakers.
        """
        cls._client_cache.clear()
        cls._bound_cache.clear()
        if reset_breakers:
            cls._breakers.clear()


class CacheClearableCallable[**P, R]:
    """Callable wrapper exposing `.cache_clear()` backed by `LLMClientFactory`."""

    def __init__(self, fn: Callable[P, R]) -> None:
        """Initialize the wrapper around a factory function.

        Args:
            fn: Underlying factory callable.
        """
        self._fn = fn
        self.__name__ = getattr(fn, "__name__", "factory_fn")
        self.__doc__ = getattr(fn, "__doc__", None)

    def __call__(self, *args: P.args, **kwargs: P.kwargs) -> R:
        """Invoke the wrapped factory function.

        Args:
            *args: Positional arguments forwarded to the factory.
            **kwargs: Keyword arguments forwarded to the factory.

        Returns:
            Result returned by the wrapped factory function.
        """
        return self._fn(*args, **kwargs)

    def cache_clear(self) -> None:
        """Clear cached LLM clients and reset circuit breakers."""
        clear_llm_client_cache()


def factory_cached[**P, R](fn: Callable[P, R]) -> CacheClearableCallable[P, R]:
    """Decorate a model getter to expose `.cache_clear()` via `LLMClientFactory`.

    Args:
        fn: Model factory callable.

    Returns:
        Wrapped callable supporting `.cache_clear()`.
    """
    return CacheClearableCallable(fn)


def get_llm_http_client() -> httpx.AsyncClient:
    """Return the shared `httpx.AsyncClient` managed by `LLMClientFactory`.

    Returns:
        Shared `httpx.AsyncClient` instance.
    """
    return LLMClientFactory.get_http_client()


async def close_llm_http_client() -> None:
    """Close the shared `httpx.AsyncClient` managed by `LLMClientFactory`."""
    await LLMClientFactory.close_http_client()


async def startup() -> None:  # ruff: ignore[unused-async]
    """Lifespan startup hook that pre-warms the shared HTTP/2 `httpx.AsyncClient`."""
    LLMClientFactory.get_http_client()


async def shutdown() -> None:
    """Lifespan shutdown hook that closes the shared `httpx.AsyncClient`."""
    await close_llm_http_client()


def clear_llm_client_cache(*, reset_breakers: bool = True) -> None:
    """Clear all cached `ChatOpenAI` clients and (by default) circuit breakers.

    Args:
        reset_breakers: When True, also clear all circuit breaker states.
    """
    LLMClientFactory.clear_cache(reset_breakers=reset_breakers)


def get_circuit_breaker(
    model_name: str,
    base_url: str | None = None,
) -> EndpointCircuitBreaker:
    """Return the circuit breaker for `(model_name, base_url)`.

    Args:
        model_name: Target model identifier.
        base_url: Optional endpoint base URL.

    Returns:
        `EndpointCircuitBreaker` instance for the endpoint.
    """
    return LLMClientFactory.get_circuit_breaker(model_name, base_url)


async def invoke_llm_with_breaker[T_co](
    model: _AsyncInvokable[T_co],
    messages: object,
    *,
    model_name: str,
    base_url: str | None = None,
    **kwargs: object,
) -> T_co:
    """Invoke `await model.ainvoke(messages, **kwargs)` guarded by the circuit breaker.

    Args:
        model: Async LangChain runnable/model supporting `ainvoke`.
        messages: Prompt/message list passed to `ainvoke`.
        model_name: Model identifier for circuit-breaker keying.
        base_url: Optional base URL for circuit-breaker keying.
        **kwargs: Additional keyword arguments forwarded to `ainvoke`.

    Returns:
        Model response object returned by `ainvoke`.

    Raises:
        asyncio.CancelledError: If the awaited model call is cancelled.
    """
    breaker = LLMClientFactory.get_circuit_breaker(model_name, base_url)
    breaker.before_call()
    try:
        response = await model.ainvoke(messages, **kwargs)
    except asyncio.CancelledError:
        breaker.release_probe()
        raise
    except Exception as exc:
        breaker.record_failure(exc)
        raise
    breaker.record_success()
    return response
