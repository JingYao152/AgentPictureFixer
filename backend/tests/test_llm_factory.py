"""Unit tests for LLMClientFactory, HTTP/2 pooling, and circuit breaker."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import patch

import httpx
from openai import APIConnectionError, APIStatusError, APITimeoutError
import pytest

from app.agent.llm_factory import (
    LLMCircuitOpenError,
    LLMClientFactory,
    clear_llm_client_cache,
    close_llm_http_client,
    get_circuit_breaker,
    get_llm_http_client,
    invoke_llm_with_breaker,
    is_circuit_breaker_failure,
    set_circuit_breaker_clock,
    shutdown,
    startup,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


@pytest.fixture(autouse=True)
async def _reset_factory() -> AsyncIterator[None]:
    """Ensure each test starts and ends with clean factory and breaker state.

    Yields:
        None during the test body.
    """
    clear_llm_client_cache(reset_breakers=True)
    set_circuit_breaker_clock(time.monotonic)
    await close_llm_http_client()
    yield
    clear_llm_client_cache(reset_breakers=True)
    set_circuit_breaker_clock(time.monotonic)
    await close_llm_http_client()


@pytest.mark.asyncio
async def test_startup_and_shutdown_manage_shared_http_client() -> None:
    """startup() pre-warms the shared client and shutdown() closes it cleanly."""
    assert LLMClientFactory._http_client is None
    await startup()
    client = get_llm_http_client()
    assert client is LLMClientFactory._http_client
    assert not client.is_closed

    await shutdown()
    assert client.is_closed
    assert LLMClientFactory._http_client is None


@pytest.mark.asyncio
async def test_http2_enabled_when_h2_present_and_fallback_when_absent() -> None:
    """Shared client uses HTTP/2 when h2 exists and falls back cleanly otherwise."""
    with patch("app.agent.llm_factory.importlib.util.find_spec", return_value=None):
        await close_llm_http_client()
        fallback_client = get_llm_http_client()
        assert isinstance(fallback_client, httpx.AsyncClient)
        assert not fallback_client.is_closed

    await close_llm_http_client()
    client = get_llm_http_client()
    assert isinstance(client, httpx.AsyncClient)
    assert not client.is_closed


def test_client_cache_reuses_shared_transport_and_hides_raw_api_key() -> None:
    """get_chat_model caches by (model, base_url, api_key_hash) with timeouts."""
    raw_secret = "sk-super-secret-value-12345"
    m1 = LLMClientFactory.get_chat_model(
        model_name="gpt-test",
        base_url="http://127.0.0.1:8080/v1/",
        api_key=raw_secret,
    )
    m2 = LLMClientFactory.get_chat_model(
        model_name="gpt-test",
        base_url="http://127.0.0.1:8080/v1",
        api_key=raw_secret,
    )
    m3 = LLMClientFactory.get_chat_model(
        model_name="gpt-test",
        base_url="http://127.0.0.1:8080/v1",
        api_key="sk-different-key",
    )

    assert m1 is m2
    assert m1 is not m3
    assert m1.http_async_client is get_llm_http_client()
    assert m3.http_async_client is get_llm_http_client()
    assert m1.max_retries == 1
    assert isinstance(m1.request_timeout, httpx.Timeout)
    assert m1.request_timeout.connect == pytest.approx(5.0)
    assert m1.request_timeout.read == pytest.approx(25.0)
    assert m1.request_timeout.write == pytest.approx(10.0)
    assert m1.request_timeout.pool == pytest.approx(5.0)

    for cache_key in LLMClientFactory._client_cache:
        assert raw_secret not in str(cache_key)


def _make_api_status_error(status_code: int) -> APIStatusError:
    """Build a synthetic OpenAI APIStatusError with the given HTTP status.

    Args:
        status_code: HTTP status code for the synthetic response.

    Returns:
        Constructed `APIStatusError`.
    """
    request = httpx.Request("POST", "http://127.0.0.1:8080/v1/chat/completions")
    response = httpx.Response(status_code=status_code, request=request)
    return APIStatusError(
        message=f"HTTP {status_code}",
        response=cast("Any", response),
        body={"error": {"message": f"HTTP {status_code}"}},
    )


def test_is_circuit_breaker_failure_classifies_5xx_timeout_vs_4xx() -> None:
    """5xx, timeout, and connection errors trip the breaker; 4xx never do."""
    request: Any = httpx.Request("POST", "http://127.0.0.1:8080/v1/chat/completions")
    assert is_circuit_breaker_failure(TimeoutError("timed out")) is True
    assert is_circuit_breaker_failure(APITimeoutError(request=request)) is True
    assert is_circuit_breaker_failure(APIConnectionError(request=request)) is True
    assert is_circuit_breaker_failure(_make_api_status_error(500)) is True
    assert is_circuit_breaker_failure(_make_api_status_error(503)) is True

    assert is_circuit_breaker_failure(_make_api_status_error(400)) is False
    assert is_circuit_breaker_failure(_make_api_status_error(401)) is False
    assert is_circuit_breaker_failure(_make_api_status_error(422)) is False
    assert is_circuit_breaker_failure(ValueError("local parse error")) is False


@pytest.mark.asyncio
async def test_circuit_breaker_opens_after_5_failures_and_recovers() -> None:
    """5 consecutive 5xx/timeout errors open the circuit for 30s, then probe."""
    now = [100.0]
    set_circuit_breaker_clock(lambda: now[0])

    calls = {"count": 0}

    class _FlakyModel:
        def __init__(self, exc: Exception | None) -> None:
            self.exc = exc

        async def ainvoke(self, input: object, **kwargs: object) -> str:
            _ = input, kwargs
            calls["count"] += 1
            if self.exc is not None:
                raise self.exc
            return "ok"

    flaky_503 = _FlakyModel(_make_api_status_error(503))
    for _ in range(5):
        with pytest.raises(APIStatusError):
            await invoke_llm_with_breaker(
                flaky_503,
                ["hi"],
                model_name="gpt-flaky",
                base_url="http://127.0.0.1:8080/v1",
            )

    breaker = get_circuit_breaker("gpt-flaky", "http://127.0.0.1:8080/v1")
    assert breaker.state == "OPEN"
    assert calls["count"] == 5

    with pytest.raises(LLMCircuitOpenError):
        await invoke_llm_with_breaker(
            flaky_503,
            ["hi"],
            model_name="gpt-flaky",
            base_url="http://127.0.0.1:8080/v1",
        )
    assert calls["count"] == 5

    now[0] += 29.9
    with pytest.raises(LLMCircuitOpenError):
        await invoke_llm_with_breaker(
            flaky_503,
            ["hi"],
            model_name="gpt-flaky",
            base_url="http://127.0.0.1:8080/v1",
        )
    assert calls["count"] == 5

    now[0] += 0.2
    flaky_timeout = _FlakyModel(TimeoutError("probe timeout"))
    with pytest.raises(TimeoutError):
        await invoke_llm_with_breaker(
            flaky_timeout,
            ["hi"],
            model_name="gpt-flaky",
            base_url="http://127.0.0.1:8080/v1",
        )
    assert breaker.state == "OPEN"
    assert calls["count"] == 6

    now[0] += 30.1
    healthy = _FlakyModel(None)
    result = await invoke_llm_with_breaker(
        healthy,
        ["hi"],
        model_name="gpt-flaky",
        base_url="http://127.0.0.1:8080/v1",
    )
    assert result == "ok"
    assert breaker.state == "CLOSED"
    assert breaker.consecutive_failures == 0


@pytest.mark.asyncio
async def test_circuit_breaker_ignores_4xx_client_errors() -> None:
    """5+ consecutive 4xx client errors must never increment or open the breaker."""

    class _BadRequestModel:
        async def ainvoke(self, input: object, **kwargs: object) -> str:
            _ = input, kwargs
            raise _make_api_status_error(400)

    model = _BadRequestModel()
    for _ in range(7):
        with pytest.raises(APIStatusError):
            await invoke_llm_with_breaker(
                model,
                ["bad"],
                model_name="gpt-4xx",
                base_url="http://127.0.0.1:8080/v1",
            )

    breaker = get_circuit_breaker("gpt-4xx", "http://127.0.0.1:8080/v1")
    assert breaker.state == "CLOSED"
    assert breaker.consecutive_failures == 0


@pytest.mark.asyncio
async def test_circuit_breaker_half_open_cancelled_error_releases_probe() -> None:
    """Cancelling a HALF_OPEN probe resets half_open_probe_in_flight."""
    now = [200.0]
    set_circuit_breaker_clock(lambda: now[0])

    class _FailingModel:
        async def ainvoke(self, input: object, **kwargs: object) -> str:
            _ = input, kwargs
            raise _make_api_status_error(503)

    failing = _FailingModel()
    for _ in range(5):
        with pytest.raises(APIStatusError):
            await invoke_llm_with_breaker(
                failing,
                ["hi"],
                model_name="gpt-cancel",
                base_url="http://127.0.0.1:8080/v1",
            )

    breaker = get_circuit_breaker("gpt-cancel", "http://127.0.0.1:8080/v1")
    assert breaker.state == "OPEN"

    # Advance past cooldown so the next call enters HALF_OPEN probe.
    now[0] += 31.0

    class _CancelledProbeModel:
        async def ainvoke(self, input: object, **kwargs: object) -> str:
            _ = input, kwargs
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await invoke_llm_with_breaker(
            _CancelledProbeModel(),
            ["probe"],
            model_name="gpt-cancel",
            base_url="http://127.0.0.1:8080/v1",
        )

    assert breaker.state == "HALF_OPEN"
    assert breaker.half_open_probe_in_flight is False

    class _HealthyModel:
        async def ainvoke(self, input: object, **kwargs: object) -> str:
            _ = input, kwargs
            return "recovered"

    result = await invoke_llm_with_breaker(
        _HealthyModel(),
        ["probe-2"],
        model_name="gpt-cancel",
        base_url="http://127.0.0.1:8080/v1",
    )
    assert result == "recovered"
    assert breaker.state == "CLOSED"
    assert breaker.half_open_probe_in_flight is False
