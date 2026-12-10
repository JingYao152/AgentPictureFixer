"""Strict-mode worker test with an isolated queue and a 403 upstream."""

from __future__ import annotations

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from typing import TYPE_CHECKING, cast
from urllib.parse import urlsplit

import pytest
import redis

from app.core.config import settings
from app.core.errors import ErrorCode
from tests.e2e.helpers import (
    create_session,
    fetch_tool_run,
    insert_queued_tool_run,
    wait_for,
)

if TYPE_CHECKING:
    from tests.e2e.helpers import LiveUser

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(
        os.getenv("E2E") != "1",
        reason="Set E2E=1 to run strict worker end-to-end tests",
    ),
]

BACKEND_ROOT = Path(__file__).resolve().parents[2]


class _DenyHandler(BaseHTTPRequestHandler):
    """Always return 403 with a JSON body."""

    def do_POST(self) -> None:
        """Reject every request."""
        self.rfile.read(int(self.headers.get("content-length", "0")))
        body = json.dumps({"detail": "denied"}).encode()
        self.send_response(403)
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


class _StubServer:
    """Threaded 403 stub server."""

    def __init__(self) -> None:
        """Start the server on an ephemeral port."""
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _DenyHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self) -> str:
        """Provider base URL for the stub."""
        return f"http://127.0.0.1:{self.server.server_port}/deny"

    def stop(self) -> None:
        """Stop the server."""
        self.server.shutdown()
        self.thread.join(timeout=5)


class _EventCollector:
    """Collect Redis Pub/Sub events for one session."""

    def __init__(self, redis_dsn: str, session_id: str) -> None:
        """Initialize the collector.

        Args:
            redis_dsn: Redis DSN for the isolated worker queue.
            session_id: Session UUID string.
        """
        self.redis_dsn = redis_dsn
        self.session_id = session_id
        self.events: list[dict[str, object]] = []
        self.ready = threading.Event()
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        """Start collecting."""
        self.thread.start()

    def stop(self) -> None:
        """Stop collecting and wait for the thread."""
        self.stop_event.set()
        self.thread.join(timeout=5)

    def _run(self) -> None:
        """Read messages until stopped."""
        client = redis.Redis.from_url(self.redis_dsn)
        pubsub = client.pubsub()
        pubsub.subscribe(f"session:{self.session_id}:events")
        self.ready.set()
        while not self.stop_event.is_set():
            message = pubsub.get_message(timeout=0.5)
            if message and message.get("type") == "message":
                raw = message.get("data")
                if isinstance(raw, bytes):
                    raw = raw.decode()
                self.events.append(json.loads(str(raw)))
        pubsub.close()
        client.close()


def _test_redis_dsn() -> str:
    """Return the isolated Redis database DSN.

    Returns:
        Redis URL pointing at database 15.
    """
    parts = urlsplit(settings.redis_url)
    return f"{parts.scheme}://{parts.hostname}:{parts.port or 6379}/15"


def _redis_client(redis_dsn: str) -> redis.Redis:
    """Build a synchronous Redis client.

    Args:
        redis_dsn: Redis DSN.

    Returns:
        Connected client.
    """
    return redis.Redis.from_url(redis_dsn, socket_connect_timeout=2.0)


def _worker_ready(redis_dsn: str) -> bool:
    """Return whether the isolated worker registered its health key.

    Args:
        redis_dsn: Redis DSN.

    Returns:
        True when the health key exists.
    """
    client = _redis_client(redis_dsn)
    try:
        return bool(client.exists("arq:queue:health-check"))
    finally:
        client.close()


def _enqueue(redis_dsn: str, session_id: str, tool_run_id: str) -> None:
    """Enqueue the job on the isolated queue.

    Args:
        redis_dsn: Redis DSN.
        session_id: Session UUID string.
        tool_run_id: Tool run UUID string.
    """
    from arq import create_pool
    from arq.connections import RedisSettings

    async def enqueue() -> None:
        pool = await create_pool(RedisSettings.from_dsn(redis_dsn))
        try:
            await pool.enqueue_job(
                "execute_tool_job",
                session_id,
                tool_run_id,
                "generate_image",
                {"prompt": "strict failure", "count": 1},
                _job_id=tool_run_id,
            )
        finally:
            await pool.aclose()

    asyncio.run(enqueue())


def test_strict_worker_fails_without_mock(live_user: LiveUser) -> None:
    """A strict worker fails the run and emits an error event."""
    session_id = create_session(live_user, title="Strict worker")
    tool_run_id = insert_queued_tool_run(
        session_id, "generate_image", {"prompt": "strict failure", "count": 1}
    )

    stub = _StubServer()
    redis_dsn = _test_redis_dsn()
    redis_client = _redis_client(redis_dsn)
    redis_client.flushdb()
    redis_client.close()

    collector = _EventCollector(redis_dsn, session_id)
    collector.start()
    assert collector.ready.wait(5)

    provider_config = json.dumps(
        [
            {
                "name": "stub",
                "base_url": stub.base_url,
                "model": "black-forest-labs/flux.1-dev",
                "api_key": "test-key",
                "priority": 1,
                "tasks": ["generate"],
                "protocol": "nvidia-genai",
                "timeout_seconds": 10,
                "max_retries": 0,
            }
        ]
    )
    environment = {
        **os.environ,
        "REDIS_URL": redis_dsn,
        "CLOUD_PROVIDERS": provider_config,
        "PROVIDER_PROFILE": "custom",
        "VISION_PROVIDER_MODE": "hybrid",
        "VISION_PROVIDER_STRICT": "true",
        "OPENAI_BASE_URL": "https://invalid.test/v1",
        "OPENAI_API_KEY": "",
    }
    arq_binary = Path(sys.executable).with_name("arq")
    log_file = tempfile.NamedTemporaryFile(  # ruff: ignore[open-file-with-context-handler] - kept open for worker output
        delete=False, suffix=".log"
    )
    process: subprocess.Popen[bytes] | None = None
    completed = False

    try:
        process = subprocess.Popen(
            [str(arq_binary), "app.worker.worker.WorkerSettings"],
            cwd=BACKEND_ROOT,
            env=environment,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        wait_for(lambda: _worker_ready(redis_dsn), timeout=600, description="worker")
        _enqueue(redis_dsn, session_id, tool_run_id)

        def failed() -> dict[str, object] | None:
            run = fetch_tool_run(tool_run_id)
            if run and run["status"] == "failed":
                return run
            return None

        run = cast("dict[str, object]", wait_for(failed, timeout=600))
        assert run["error_code"] == ErrorCode.TASK_EXECUTION_FAILED
        completed = True
    finally:
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
        collector.stop()
        if not completed:
            log_file.flush()
            log_path = Path(log_file.name)
            print(log_path.read_text(errors="replace")[-4000:])
        log_file.close()
        client = _redis_client(redis_dsn)
        client.flushdb()
        client.close()
        stub.stop()

    error_events = [
        event for event in collector.events if event.get("event_type") == "error"
    ]
    assert error_events, collector.events
