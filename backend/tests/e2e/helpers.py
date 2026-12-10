"""Helpers shared by live end-to-end tests."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import shutil
import threading
import time
from typing import TYPE_CHECKING
import uuid

import httpx
import pytest
import redis
from sqlalchemy import delete, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.models.revision import Revision
from app.models.tool_run import ToolRun
from app.models.user import User

if TYPE_CHECKING:
    from collections.abc import Callable

API_BASE_URL = "http://127.0.0.1:8000/api"
FRONTEND_URL = "http://127.0.0.1:5173"
WORKER_HEALTH_KEY = "arq:queue:health-check"
MAX_LIVE_GENERATIONS = 6
MAX_HEAVY_GENERATIONS = 20
STORAGE_ROOT = Path(__file__).resolve().parents[2] / "storage"

START_COMMANDS = (
    "just dev-backend; "
    "cd backend && uv run arq app.worker.worker.WorkerSettings; "
    "just dev-frontend"
)


@dataclass
class LiveUser:
    """Authenticated live test user and its owned sessions."""

    client: httpx.Client
    email: str
    user_id: str
    session_ids: list[str] = field(default_factory=list)


class SSECollector:
    """Read session SSE events in a background thread."""

    def __init__(self, session_id: str, cookies: dict[str, str]) -> None:
        """Initialize the collector.

        Args:
            session_id: Session UUID string.
            cookies: Authentication cookies copied from the live client.
        """
        self.session_id = session_id
        self.cookies = cookies
        self.events: list[dict[str, object]] = []
        self.ready = threading.Event()
        self.done = threading.Event()
        self.error: Exception | None = None
        self.status_code: int | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        """Start reading the stream."""
        self._thread.start()

    def _run(self) -> None:
        """Read and parse events until a terminal event arrives."""
        try:
            with (
                httpx.Client(
                    base_url=API_BASE_URL,
                    timeout=httpx.Timeout(120.0, read=120.0),
                    cookies=self.cookies,
                ) as client,
                client.stream("GET", f"/sessions/{self.session_id}/events") as response,
            ):
                self.status_code = response.status_code
                self.ready.set()
                for line in response.iter_lines():
                    if line.startswith("event: "):
                        continue
                    if not line.startswith("data: "):
                        continue
                    payload = json.loads(line[len("data: ") :])
                    self.events.append(payload)
                    if payload.get("event_type") in {"step_completed", "error"}:
                        return
        except Exception as exc:
            self.error = exc
        finally:
            self.ready.set()
            self.done.set()

    def wait_done(self, timeout: float = 120.0) -> bool:
        """Wait for a terminal event.

        Args:
            timeout: Maximum seconds to wait.

        Returns:
            True when a terminal event arrived.
        """
        return self.done.wait(timeout)


class LiveBudget:
    """Caps real generation calls for one test module."""

    def __init__(self) -> None:
        """Initialize an empty budget."""
        self.used = 0
        self.cap = (
            MAX_HEAVY_GENERATIONS
            if os.getenv("LIVE_HEAVY") == "1"
            else MAX_LIVE_GENERATIONS
        )

    def charge(self, count: int = 1) -> None:
        """Record real generation calls and fail when the cap is exceeded.

        Args:
            count: Number of upstream generations about to be issued.

        Raises:
            AssertionError: When the module exceeds its live generation budget.
        """
        self.used += count
        if self.used > self.cap:
            raise AssertionError(
                f"Live generation budget exceeded: {self.used} > {self.cap}. "
                "Set LIVE_HEAVY=1 for heavy runs."
            )


def require_heavy() -> None:
    """Skip a heavy live test unless explicitly enabled."""
    if os.getenv("LIVE_HEAVY") != "1":
        pytest.skip("Set LIVE_HEAVY=1 to run heavy live generation cases")


def preflight_problems() -> list[str]:
    """Return problems preventing live E2E execution.

    Returns:
        Human-readable problems; an empty list means the stack is ready.
    """
    problems: list[str] = []
    try:
        response = httpx.get(f"{API_BASE_URL}/health", timeout=3.0)
        if response.status_code != 200:
            problems.append(f"backend health returned {response.status_code}")
    except httpx.HTTPError:
        problems.append("backend is not running on 127.0.0.1:8000")

    try:
        client = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=2.0)
        try:
            if not client.ping():
                problems.append("Redis did not answer PING")
            elif not client.exists(WORKER_HEALTH_KEY):
                problems.append("ARQ worker is not running")
        finally:
            client.close()
    except Exception:
        problems.append("Redis is unreachable")

    if problems:
        problems.append(f"start services with: {START_COMMANDS}")
    return problems


def _reset_otp_ip_limit() -> None:
    """Clear the per-IP OTP limit left by earlier live test runs."""
    client = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=2.0)
    try:
        client.delete("auth:otp_rate:127.0.0.1", "auth:otp_rate:::1")
    finally:
        client.close()


def register_live_user() -> LiveUser:
    """Register a unique user through the OTP flow.

    Returns:
        Authenticated live user.
    """
    email = f"phase-a-{uuid.uuid4().hex}@example.test"
    _reset_otp_ip_limit()
    password = "PhaseATest!42"
    client = httpx.Client(base_url=API_BASE_URL, timeout=120.0)

    send = client.post("/auth/send-code", json={"email": email, "purpose": "register"})
    send.raise_for_status()
    payload: dict[str, str] = {"email": email, "password": password}
    otp = send.headers.get("X-Debug-OTP")
    if otp:
        payload["otp_code"] = otp

    registered = client.post("/auth/register", json=payload)
    registered.raise_for_status()
    me = client.get("/auth/me")
    me.raise_for_status()
    return LiveUser(client=client, email=email, user_id=str(me.json()["id"]))


def purge_live_user(user: LiveUser) -> None:
    """Delete a test user, its sessions, and local session files.

    Args:
        user: User returned by `register_live_user`.

    Raises:
        DBAPIError: When deletion keeps deadlocking after retries.
    """
    for session_id in user.session_ids:
        shutil.rmtree(STORAGE_ROOT / "sessions" / session_id, ignore_errors=True)
    shutil.rmtree(STORAGE_ROOT / "users" / user.user_id, ignore_errors=True)

    async def delete_user() -> None:
        engine = create_async_engine(settings.database_url)
        try:
            async with engine.begin() as connection:
                await connection.execute(delete(User).where(User.email == user.email))
        finally:
            await engine.dispose()

    for attempt in range(3):
        try:
            asyncio.run(delete_user())
            break
        except DBAPIError as exc:
            if attempt == 2 or "deadlock" not in str(exc).lower():
                raise
            time.sleep(0.5 * (attempt + 1))
    user.client.close()


def upload_png(user: LiveUser, data: bytes, filename: str = "image.png") -> str:
    """Upload a PNG asset for the live user.

    Args:
        user: Authenticated live user.
        data: PNG bytes.
        filename: Multipart filename.

    Returns:
        Created asset UUID.
    """
    response = user.client.post(
        "/assets/upload",
        files={"file": (filename, data, "image/png")},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def create_session(
    user: LiveUser,
    *,
    title: str,
    asset_id: str | None = None,
    width: int = 1080,
    height: int = 1080,
) -> str:
    """Create a session, optionally mounted on an uploaded asset.

    Args:
        user: Authenticated live user.
        title: Session title.
        asset_id: Optional base asset UUID.
        width: Canvas width when no asset is supplied.
        height: Canvas height when no asset is supplied.

    Returns:
        Created session UUID.
    """
    payload: dict[str, object] = {
        "title": title,
        "canvas_width": width,
        "canvas_height": height,
    }
    if asset_id is not None:
        payload["source_asset_id"] = asset_id
    response = user.client.post("/sessions", json=payload)
    assert response.status_code == 201, response.text
    session_id = str(response.json()["id"])
    user.session_ids.append(session_id)
    return session_id


def insert_queued_tool_run(
    session_id: str, tool_name: str, input_params: dict[str, object]
) -> str:
    """Insert a queued tool run directly for isolated worker tests.

    Args:
        session_id: Owning session UUID string.
        tool_name: Registered tool name.
        input_params: Serialized tool parameters.

    Returns:
        Created tool run UUID string.
    """

    async def insert() -> str:
        from sqlalchemy.ext.asyncio import async_sessionmaker

        engine = create_async_engine(settings.database_url)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with sessions() as db:
                run = ToolRun(
                    session_id=uuid.UUID(session_id),
                    tool_name=tool_name,
                    input_params=input_params,
                    status="queued",
                    progress=0,
                )
                db.add(run)
                await db.commit()
                return str(run.id)
        finally:
            await engine.dispose()

    return asyncio.run(insert())


def fetch_tool_run(tool_run_id: str) -> dict[str, object] | None:
    """Read one tool run from PostgreSQL.

    Args:
        tool_run_id: Tool run UUID string.

    Returns:
        Serialized run state, or None when missing.
    """

    async def query() -> dict[str, object] | None:
        engine = create_async_engine(settings.database_url)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with sessions() as db:
                run = await db.get(ToolRun, uuid.UUID(tool_run_id))
                if run is None:
                    return None
                return {
                    "status": run.status,
                    "progress": run.progress,
                    "result_data": run.result_data,
                    "error_message": run.error_message,
                    "error_code": run.error_code,
                    "started_at": run.started_at,
                    "finished_at": run.finished_at,
                }
        finally:
            await engine.dispose()

    return asyncio.run(query())


def count_session_rows(session_id: str) -> dict[str, int]:
    """Count revisions and tool runs belonging to a session.

    Args:
        session_id: Session UUID string.

    Returns:
        Row counts keyed by table name.
    """

    async def query() -> dict[str, int]:
        sid = uuid.UUID(session_id)
        engine = create_async_engine(settings.database_url)
        try:
            async with engine.connect() as connection:
                revisions = (
                    await connection.execute(
                        select(func.count())
                        .select_from(Revision)
                        .where(Revision.session_id == sid)
                    )
                ).scalar_one()
                runs = (
                    await connection.execute(
                        select(func.count())
                        .select_from(ToolRun)
                        .where(ToolRun.session_id == sid)
                    )
                ).scalar_one()
                return {"revisions": int(revisions), "tool_runs": int(runs)}
        finally:
            await engine.dispose()

    return asyncio.run(query())


def wait_for(
    predicate: Callable[[], object],
    *,
    timeout: float = 90.0,
    interval: float = 0.5,
    description: str = "condition",
) -> object:
    """Poll until the predicate returns truthy.

    Args:
        predicate: Zero-argument callable returning a truthy value when ready.
        timeout: Maximum number of seconds to wait.
        interval: Seconds between attempts.
        description: Human-readable condition description for failures.

    Returns:
        The truthy value returned by the predicate.

    Raises:
        AssertionError: When the timeout expires.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError(f"Timed out after {timeout}s waiting for {description}")
