"""Transport-level contract tests for the NVIDIA genai adapter."""

from __future__ import annotations

import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
from typing import TYPE_CHECKING

import pytest

from app.providers.adapters import (
    RATE_LIMITED,
    SERVICE_ERROR,
    TIMEOUT,
    AdapterError,
    NvidiaGenAIAdapter,
)

if TYPE_CHECKING:
    from collections.abc import Iterator


class _StubHandler(BaseHTTPRequestHandler):
    """Serve deterministic responses keyed by the first path segment."""

    def do_POST(self) -> None:
        """Return the status or payload selected by the request path."""
        mode = self.path.split("/")[1]
        self.rfile.read(int(self.headers.get("content-length", "0")))
        if mode == "slow":
            time.sleep(1.0)
            self._json({"artifacts": []})
            return
        status = {"403": 403, "404": 404, "429": 429}.get(mode, 200)
        if mode == "non-json":
            self.send_response(200)
            self.send_header("content-type", "text/plain")
            self.end_headers()
            self.wfile.write(b"not json")
            return
        payload: dict[str, object] = {"detail": mode}
        if mode == "empty":
            payload = {"artifacts": []}
        elif mode == "bad-reason":
            payload = {
                "artifacts": [
                    {
                        "base64": base64.b64encode(b"image").decode(),
                        "finishReason": "CONTENT_FILTERED",
                    }
                ]
            }
        self._json(payload, status=status)

    def _json(self, payload: dict[str, object], *, status: int = 200) -> None:
        """Write a JSON response.

        Args:
            payload: JSON body.
            status: HTTP status code.
        """
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        """Silence access logging.

        Args:
            format: Unused printf-style format string.
            *args: Unused format arguments.
        """
        del format, args


@pytest.fixture(scope="module")
def stub_url() -> Iterator[str]:
    """Run the stub server for the module.

    Yields:
        Base URL whose first path segment selects the response mode.
    """
    server = ThreadingHTTPServer(("127.0.0.1", 0), _StubHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join(timeout=5)


def _adapter(stub_url: str, mode: str, *, timeout: float = 2.0) -> NvidiaGenAIAdapter:
    """Build an adapter pointed at one stub mode.

    Args:
        stub_url: Stub server root.
        mode: First path segment selecting the response.
        timeout: Request timeout in seconds.

    Returns:
        Configured adapter.
    """
    return NvidiaGenAIAdapter(
        "nvidia",
        f"{stub_url}/{mode}",
        "black-forest-labs/flux.1-dev",
        "nvapi-test",
        timeout=timeout,
    )


@pytest.mark.parametrize("mode", ["403", "404"])
@pytest.mark.asyncio
async def test_nvidia_adapter_maps_auth_and_not_found_errors(
    stub_url: str, mode: str
) -> None:
    """Authorization and not-found errors are non-retryable service errors."""
    with pytest.raises(AdapterError) as exc:
        await _adapter(stub_url, mode).generate("a cat", 256, 256, 1)

    assert exc.value.reason == SERVICE_ERROR
    assert exc.value.retryable is False


@pytest.mark.asyncio
async def test_nvidia_adapter_marks_rate_limit_retryable(stub_url: str) -> None:
    """HTTP 429 surfaces as a retryable rate-limit error."""
    with pytest.raises(AdapterError) as exc:
        await _adapter(stub_url, "429").generate("a cat", 256, 256, 1)

    assert exc.value.reason == RATE_LIMITED
    assert exc.value.retryable is True


@pytest.mark.asyncio
async def test_nvidia_adapter_maps_timeout(stub_url: str) -> None:
    """A slow upstream maps to the timeout reason."""
    with pytest.raises(AdapterError) as exc:
        await _adapter(stub_url, "slow", timeout=0.1).generate("a cat", 256, 256, 1)

    assert exc.value.reason == TIMEOUT
    assert exc.value.retryable is True


@pytest.mark.parametrize("mode", ["empty", "non-json"])
@pytest.mark.asyncio
async def test_nvidia_adapter_rejects_unusable_payloads(
    stub_url: str, mode: str
) -> None:
    """Empty artifacts and non-JSON bodies map to a service error."""
    with pytest.raises(AdapterError) as exc:
        await _adapter(stub_url, mode).generate("a cat", 256, 256, 1)

    assert exc.value.reason == SERVICE_ERROR


@pytest.mark.asyncio
async def test_nvidia_adapter_rejects_failed_finish_reason(stub_url: str) -> None:
    """A non-success finish reason must not be returned as a valid image."""
    with pytest.raises(AdapterError) as exc:
        await _adapter(stub_url, "bad-reason").generate("a cat", 256, 256, 1)

    assert exc.value.reason == SERVICE_ERROR
