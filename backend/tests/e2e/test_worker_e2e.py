"""Live worker, plan, and SSE end-to-end tests."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import os
from typing import TYPE_CHECKING, cast

import httpx
import pytest
import pyvips

from app.providers.mock_provider import MockVisionProvider
from tests.e2e.helpers import (
    API_BASE_URL,
    count_session_rows,
    create_session,
    fetch_tool_run,
    upload_png,
    wait_for,
)

if TYPE_CHECKING:
    from tests.e2e.helpers import LiveBudget, LiveUser

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(
        os.getenv("E2E") != "1",
        reason="Set E2E=1 to run live worker end-to-end tests",
    ),
]


@dataclass
class BaseSession:
    """Session initialized from an uploaded asset."""

    user: LiveUser
    session_id: str
    asset_id: str
    image: bytes


@pytest.fixture(scope="module")
def base_session(live_module_user: LiveUser) -> BaseSession:
    """Upload a synthetic base image and create a session from it.

    Returns:
        Session mounted on the uploaded asset.
    """
    image = asyncio.run(
        MockVisionProvider(step_delay=0.0).generate_image("base", 256, 256, 1)
    )[0]
    asset_id = upload_png(live_module_user, image, "base.png")
    session_id = create_session(live_module_user, title="Worker E2E", asset_id=asset_id)
    return BaseSession(
        user=live_module_user,
        session_id=session_id,
        asset_id=asset_id,
        image=image,
    )


@pytest.fixture(scope="module")
def completed_run(
    base_session: BaseSession, live_budget: LiveBudget
) -> dict[str, object]:
    """Queue one real generation and return its persisted run state.

    Returns:
        Persisted ToolRun fields after the job settles.
    """
    live_budget.charge()
    queued = base_session.user.client.post(
        f"/sessions/{base_session.session_id}/generate",
        json={"prompt": "a blue mug", "count": 1, "aspect_ratio": "1:1"},
    )
    assert queued.status_code == 202, queued.text
    tool_run_id = str(queued.json()["tool_run_id"])

    def terminal() -> dict[str, object] | None:
        run = fetch_tool_run(tool_run_id)
        if run and run["status"] in {"succeeded", "failed"}:
            return run
        return None

    return cast("dict[str, object]", wait_for(terminal, timeout=180))


def test_tool_run_state_machine(completed_run: dict[str, object]) -> None:
    """The worker persists a completed run with timestamps and progress."""
    assert completed_run["status"] == "succeeded"
    assert completed_run["progress"] == 100
    assert completed_run["started_at"] is not None
    assert completed_run["finished_at"] is not None


def _execute_tool(
    session: BaseSession,
    tool_name: str,
    params: dict[str, object],
    *,
    timeout: int = 120,
) -> dict[str, object]:
    """Run one async tool and wait for its terminal state.

    Returns:
        Persisted ToolRun fields after the job settles.
    """
    queued = session.user.client.post(
        f"/sessions/{session.session_id}/execute-tool",
        json={"tool_name": tool_name, "input_params": params},
    )
    assert queued.status_code == 202, queued.text
    tool_run_id = str(queued.json()["tool_run_id"])

    def terminal() -> dict[str, object] | None:
        run = fetch_tool_run(tool_run_id)
        if run and run["status"] in {"succeeded", "failed"}:
            return run
        return None

    run = cast("dict[str, object]", wait_for(terminal, timeout=timeout))
    assert run["status"] == "succeeded", run
    return run


def test_remove_background_hides_the_base_and_changes_the_export(
    base_session: BaseSession,
) -> None:
    """A cutout hides the source base layer and the export differs from the source."""
    detail = base_session.user.client.get(f"/sessions/{base_session.session_id}").json()
    document = cast("dict[str, object]", detail["document"])
    layers = cast("list[dict[str, object]]", document["layers"])
    base_layer = next(layer for layer in layers if layer["role"] == "base")

    run = _execute_tool(
        base_session, "remove_background", {"layer_id": base_layer["id"]}, timeout=240
    )
    assert run["status"] == "succeeded"

    detail = base_session.user.client.get(f"/sessions/{base_session.session_id}").json()
    document = cast("dict[str, object]", detail["document"])
    layers = cast("list[dict[str, object]]", document["layers"])
    hidden_base = next(layer for layer in layers if layer["id"] == base_layer["id"])
    cutouts = [layer for layer in layers if layer["role"] == "subject"]
    assert hidden_base["visible"] is False
    assert cutouts
    assert all(layer["visible"] is True for layer in cutouts)

    exported = base_session.user.client.post(
        f"/sessions/{base_session.session_id}/export",
        json={"format": "png", "scale": 1.0, "quality": 85},
    )
    assert exported.status_code == 200, exported.text
    rendered = pyvips.Image.new_from_buffer(exported.content, "")
    rendered = (
        rendered.bandjoin([255])
        if rendered.bands == 3
        else rendered.extract_band(0, n=4)
    )
    source = pyvips.Image.new_from_buffer(base_session.image, "").extract_band(0, n=3)
    source = source.bandjoin([255])
    difference = cast("float", (rendered.cast("int") - source.cast("int")).abs().avg())
    print(f"[smoke] remove_background export differs by {difference:.2f}")
    assert difference > 10


def test_plan_confirmation_executes_steps(base_session: BaseSession) -> None:
    """A confirmed multi-step plan executes mock and sync steps."""
    before = count_session_rows(base_session.session_id)
    created = base_session.user.client.post(
        f"/sessions/{base_session.session_id}/plans",
        json={"prompt": "先去背景，然后水平翻转"},  # ruff: ignore[ambiguous-unicode-character-string]
    )
    assert created.status_code == 201, created.text
    plan = created.json()
    assert plan["status"] == "pending_confirm"
    assert len(plan["dag_steps"]) == 2

    confirmed = base_session.user.client.post(
        f"/sessions/{base_session.session_id}/plans/{plan['id']}/confirm",
        json={"confirmed": True},
    )
    assert confirmed.status_code == 200, confirmed.text

    def terminal() -> dict[str, object] | None:
        plans = base_session.user.client.get(
            f"/sessions/{base_session.session_id}/plans"
        ).json()
        current = next((item for item in plans if item["id"] == plan["id"]), None)
        return current if current and current["status"] == "completed" else None

    final = cast("dict[str, object]", wait_for(terminal, timeout=120))
    steps = cast("list[dict[str, object]]", final["dag_steps"])
    assert all(step["status"] == "succeeded" for step in steps)
    after = count_session_rows(base_session.session_id)
    assert after["revisions"] >= before["revisions"] + 2


def test_cancel_pending_plan_stops_dispatch(base_session: BaseSession) -> None:
    """Cancelling a waiting plan marks steps cancelled and queues nothing."""
    before = count_session_rows(base_session.session_id)
    created = base_session.user.client.post(
        f"/sessions/{base_session.session_id}/plans",
        json={"prompt": "先去背景，然后水平翻转"},  # ruff: ignore[ambiguous-unicode-character-string]
    )
    assert created.status_code == 201, created.text
    plan = created.json()

    cancelled = base_session.user.client.post(
        f"/sessions/{base_session.session_id}/plans/{plan['id']}/cancel"
    )
    assert cancelled.status_code == 200, cancelled.text
    final = cancelled.json()
    assert final["status"] == "cancelled"
    assert all(step["status"] == "cancelled" for step in final["dag_steps"])

    after = count_session_rows(base_session.session_id)
    assert after["tool_runs"] == before["tool_runs"]


def test_concurrent_sessions_are_isolated(
    base_session: BaseSession, live_budget: LiveBudget
) -> None:
    """Two concurrent generations keep their candidates separate."""
    live_budget.charge(2)
    session_ids = [
        create_session(
            base_session.user,
            title=f"Concurrent {index}",
            asset_id=base_session.asset_id,
        )
        for index in range(2)
    ]
    cookies = dict(base_session.user.client.cookies)

    def trigger(session_id: str) -> str:
        with httpx.Client(
            base_url=API_BASE_URL, timeout=30.0, cookies=cookies
        ) as client:
            response = client.post(
                f"/sessions/{session_id}/generate",
                json={"prompt": "a green leaf", "count": 1, "aspect_ratio": "1:1"},
            )
            assert response.status_code == 202, response.text
            return session_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(trigger, session_ids))

    candidates: dict[str, list[str]] = {}
    for session_id in session_ids:

        def ready(session_id: str = session_id) -> list[str] | None:
            detail = base_session.user.client.get(f"/sessions/{session_id}")
            values = detail.json().get("candidate_asset_ids") or []
            return values if values else None

        candidates[session_id] = cast(
            "list[str]", wait_for(ready, timeout=180, description="candidate")
        )

    first, second = (candidates[session_id] for session_id in session_ids)
    assert len(first) == 1
    assert len(second) == 1
    assert set(first).isdisjoint(second)


def test_sse_requires_session_ownership(
    base_session: BaseSession, live_user: LiveUser
) -> None:
    """SSE rejects anonymous and foreign subscribers."""
    with httpx.Client(base_url=API_BASE_URL, timeout=10.0) as anonymous:
        assert (
            anonymous.get(f"/sessions/{base_session.session_id}/events").status_code
            == 401
        )
    assert (
        live_user.client.get(f"/sessions/{base_session.session_id}/events").status_code
        == 404
    )
