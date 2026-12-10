"""Live load check: many idle SSE streams must not starve database requests."""

from __future__ import annotations

import os
import threading
from typing import TYPE_CHECKING

import httpx
import pytest

from tests.e2e.helpers import API_BASE_URL

if TYPE_CHECKING:
    from tests.e2e.helpers import LiveUser

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(
        os.getenv("E2E") != "1",
        reason="Set E2E=1 to run live API end-to-end tests",
    ),
]

STREAM_COUNT = 15


def test_idle_sse_streams_do_not_exhaust_the_pool(live_user: LiveUser) -> None:
    """More idle streams than pool size leave other database requests healthy."""
    created = live_user.client.post("/sessions", json={"title": "SSE load session"})
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]
    live_user.session_ids.append(session_id)
    cookies = dict(live_user.client.cookies)
    ready = [threading.Event() for _ in range(STREAM_COUNT)]
    stop = threading.Event()
    errors: list[Exception] = []

    def hold_stream(index: int) -> None:
        try:
            with (
                httpx.Client(
                    base_url=API_BASE_URL,
                    timeout=httpx.Timeout(30.0, read=30.0),
                    cookies=cookies,
                ) as client,
                client.stream("GET", f"/sessions/{session_id}/events") as response,
            ):
                assert response.status_code == 200, response.text
                ready[index].set()
                stop.wait(20)
        except Exception as exc:
            errors.append(exc)
            ready[index].set()

    threads = [
        threading.Thread(target=hold_stream, args=(index,), daemon=True)
        for index in range(STREAM_COUNT)
    ]
    for thread in threads:
        thread.start()
    for event in ready:
        assert event.wait(10), "An SSE stream did not open"

    try:
        listed = live_user.client.get("/sessions")
        assert listed.status_code == 200, listed.text
        detail = live_user.client.get(f"/sessions/{session_id}")
        assert detail.status_code == 200, detail.text
    finally:
        stop.set()
        for thread in threads:
            thread.join(timeout=10)

    assert errors == []
