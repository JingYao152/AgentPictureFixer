"""Live API, session, SSE, and export end-to-end tests."""

from __future__ import annotations

from dataclasses import dataclass
import io
import os
from typing import TYPE_CHECKING, Any, cast
import zipfile

import httpx
import pytest

from app.services.image_svc import inspect_image_bytes
from tests.e2e.helpers import (
    API_BASE_URL,
    SSECollector,
    count_session_rows,
    wait_for,
)

if TYPE_CHECKING:
    from tests.e2e.helpers import LiveBudget, LiveUser

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(
        os.getenv("E2E") != "1",
        reason="Set E2E=1 to run live API end-to-end tests",
    ),
]


@dataclass
class GeneratedSession:
    """Session with generated candidates and captured SSE events."""

    user: LiveUser
    session_id: str
    candidates: list[str]
    events: list[dict[str, object]]
    job: dict[str, object]


@pytest.fixture(scope="module")
def generated_session(
    live_module_user: LiveUser, live_budget: LiveBudget
) -> GeneratedSession:
    """Create a session, collect SSE, and generate two candidates.

    Returns:
        Session with candidates, captured events, and the queued job.
    """
    user = live_module_user
    created = user.client.post(
        "/sessions",
        json={
            "title": "Phase A 16:9 session",
            "canvas_width": 1920,
            "canvas_height": 1080,
        },
    )
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]
    user.session_ids.append(session_id)

    collector = SSECollector(session_id, dict(user.client.cookies))
    collector.start()
    assert collector.ready.wait(10), "SSE collector did not connect"

    live_budget.charge(2)
    response = user.client.post(
        f"/sessions/{session_id}/generate",
        json={
            "prompt": "studio product photo of a red apple",
            "count": 2,
            "aspect_ratio": "16:9",
        },
    )
    assert response.status_code == 202, response.text

    def candidates() -> list[str] | None:
        detail = user.client.get(f"/sessions/{session_id}")
        assert detail.status_code == 200, detail.text
        values = detail.json().get("candidate_asset_ids") or []
        return values if len(values) >= 2 else None

    ready = cast("list[str]", wait_for(candidates, timeout=180))
    assert collector.wait_done(30), "SSE stream did not reach a terminal event"

    return GeneratedSession(
        user=user,
        session_id=session_id,
        candidates=ready,
        events=collector.events,
        job=response.json(),
    )


def test_auth_otp_flow(live_user: LiveUser) -> None:
    """Registration through the OTP flow yields an authenticated cookie."""
    me = live_user.client.get("/auth/me")
    assert me.status_code == 200, me.text
    assert me.json()["email"] == live_user.email


def test_create_session_returns_canvas(live_user: LiveUser) -> None:
    """Creating a 16:9 session returns the expected document."""
    response = live_user.client.post(
        "/sessions",
        json={"title": "Canvas check", "canvas_width": 1920, "canvas_height": 1080},
    )
    assert response.status_code == 201, response.text
    payload = response.json()
    live_user.session_ids.append(payload["id"])

    assert payload["document"]["canvas_width"] == 1920
    assert payload["document"]["canvas_height"] == 1080
    assert payload["original_document"] == payload["document"]
    assert payload["asset_metadata"] == []
    assert payload["current_revision"]["revision_number"] == 0


def test_generate_returns_straight_through_job(
    generated_session: GeneratedSession,
) -> None:
    """The generate endpoint accepts the job with matching ARQ identity."""
    job = generated_session.job
    assert job["tool_run_id"] == job["job_id"]
    assert job["status"] == "queued"


def test_sse_emits_generation_progress(generated_session: GeneratedSession) -> None:
    """SSE emits the worker's progress sequence and terminal event."""
    events = generated_session.events
    assert events, "No SSE events captured"
    progress = {event.get("progress") for event in events}
    assert {40, 75, 100}.issubset(progress)
    assert any(event.get("event_type") == "step_completed" for event in events)
    assert all(
        event.get("session_id") == generated_session.session_id for event in events
    )


def test_candidate_asset_download(generated_session: GeneratedSession) -> None:
    """Generated candidates are downloadable PNG images."""
    response = generated_session.user.client.get(
        f"/sessions/{generated_session.session_id}/assets/"
        f"{generated_session.candidates[0]}"
    )
    assert response.status_code == 200, response.text
    meta, _ = inspect_image_bytes(response.content)
    assert meta.width > 0


def test_candidates_match_requested_aspect_ratio(
    generated_session: GeneratedSession,
) -> None:
    """Candidates honor the requested 16:9 aspect ratio."""
    response = generated_session.user.client.get(
        f"/sessions/{generated_session.session_id}/assets/"
        f"{generated_session.candidates[0]}"
    )
    meta, _ = inspect_image_bytes(response.content)
    assert meta.width / meta.height == pytest.approx(16 / 9, rel=0.02)


def test_select_candidate_creates_revision(generated_session: GeneratedSession) -> None:
    """Selecting a candidate mounts it on a new revision."""
    session_id = generated_session.session_id
    candidate = generated_session.candidates[0]
    selected = generated_session.user.client.post(
        f"/sessions/{session_id}/select-candidate",
        json={"asset_id": candidate},
    )
    assert selected.status_code == 200, selected.text
    payload = selected.json()
    assert payload["document"]["layers"][0]["asset_id"] == candidate
    assert payload["current_revision"]["revision_number"] >= 1

    detail = generated_session.user.client.get(f"/sessions/{session_id}")
    assert detail.status_code == 200, detail.text
    original = detail.json()["original_document"]
    assert original is not None
    assert original["layers"] == []

    metadata = {item["id"]: item for item in detail.json()["asset_metadata"]}
    assert metadata[str(candidate)]["width"] > 0
    assert metadata[str(candidate)]["height"] > 0


def test_export_single_formats(generated_session: GeneratedSession) -> None:
    """PNG, JPEG, and WebP exports have the expected type and size."""
    session_id = generated_session.session_id
    generated_session.user.client.post(
        f"/sessions/{session_id}/select-candidate",
        json={"asset_id": generated_session.candidates[0]},
    )

    for fmt, media_type, scale in (
        ("png", "image/png", 1.0),
        ("jpeg", "image/jpeg", 2.0),
        ("webp", "image/webp", 1.0),
    ):
        response = generated_session.user.client.post(
            f"/sessions/{session_id}/export",
            json={"format": fmt, "scale": scale, "quality": 85},
        )
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == media_type
        meta, _ = inspect_image_bytes(response.content)
        assert meta.width == int(1024 * scale)
        assert meta.height == int(576 * scale)


def test_export_batch_zip(generated_session: GeneratedSession) -> None:
    """Batch export packages requested assets and revisions."""
    session_id = generated_session.session_id
    selected = generated_session.user.client.post(
        f"/sessions/{session_id}/select-candidate",
        json={"asset_id": generated_session.candidates[0]},
    )
    revision_number = selected.json()["current_revision"]["revision_number"]

    response = generated_session.user.client.post(
        f"/sessions/{session_id}/export-batch",
        json={
            "asset_ids": generated_session.candidates[:2],
            "revision_numbers": [revision_number],
            "format": "png",
        },
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert len(archive.namelist()) == 4
        assert "manifest.json" in archive.namelist()


def test_session_access_controls(
    generated_session: GeneratedSession, live_user: LiveUser
) -> None:
    """Sessions reject anonymous, foreign, and malformed access."""
    session_id = generated_session.session_id

    with httpx.Client(base_url=API_BASE_URL, timeout=30.0) as anonymous:
        assert anonymous.get(f"/sessions/{session_id}").status_code == 401

    assert generated_session.user.client.get("/sessions/not-a-uuid").status_code == 422
    assert live_user.client.get(f"/sessions/{session_id}").status_code == 404


def test_delete_session_cascades(live_user: LiveUser) -> None:
    """Deleting a session removes its revisions and tool runs."""
    created = live_user.client.post("/sessions", json={"title": "Disposable session"})
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]
    live_user.session_ids.append(session_id)

    deleted = live_user.client.delete(f"/sessions/{session_id}")
    assert deleted.status_code == 204, deleted.text
    assert live_user.client.get(f"/sessions/{session_id}").status_code == 404

    counts = count_session_rows(session_id)
    assert counts == {"revisions": 0, "tool_runs": 0}


def test_empty_generation_prompt_is_rejected(live_user: LiveUser) -> None:
    """An empty prompt is rejected before any worker job is queued."""
    created = live_user.client.post("/sessions", json={"title": "Validation"})
    session_id = created.json()["id"]
    live_user.session_ids.append(session_id)

    response = live_user.client.post(
        f"/sessions/{session_id}/generate",
        json={"prompt": "", "count": 1, "aspect_ratio": "1:1"},
    )
    assert response.status_code == 422
    assert "error_code" in response.json()


def test_editor_gap_end_to_end_flow(generated_session: GeneratedSession) -> None:
    """Compare, transform, text, decompose, mock disclosure, and export flow."""
    session_id = generated_session.session_id
    client = generated_session.user.client

    selected = client.post(
        f"/sessions/{session_id}/select-candidate",
        json={"asset_id": generated_session.candidates[0]},
    )
    assert selected.status_code == 200, selected.text
    payload = selected.json()
    base_revision = payload["current_revision_id"]
    assert payload["original_document"]["layers"] == []

    document = payload["document"]
    document["layers"][0]["transform"]["x"] = 24
    document["layers"].append(
        {
            "id": "layer_text_e2e",
            "name": "Caption",
            "kind": "text",
            "role": "text",
            "text_content": "Hello",
            "z_index": 1,
        }
    )
    patched = client.patch(
        f"/sessions/{session_id}",
        json={
            "document": document,
            "base_revision_id": base_revision,
            "action_summary": "Transform and text layer",
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["document"]["layers"][0]["transform"]["x"] == 24

    enqueued = client.post(
        f"/sessions/{session_id}/execute-tool",
        json={"tool_name": "decompose_layers", "input_params": {}},
    )
    assert enqueued.status_code == 202, enqueued.text

    def decomposed() -> dict[str, object] | None:
        detail = client.get(f"/sessions/{session_id}")
        assert detail.status_code == 200, detail.text
        body = detail.json()
        layers = body.get("document", {}).get("layers", [])
        roles = {layer.get("role") for layer in layers}
        has_text = any(layer.get("kind") == "text" for layer in layers)
        return body if {"background", "subject"} <= roles and has_text else None

    final = cast("dict[str, Any]", wait_for(decomposed, timeout=120))
    layers = cast("list[dict[str, Any]]", final["document"]["layers"])
    capabilities = client.get("/providers/capabilities")
    assert capabilities.status_code == 200, capabilities.text
    decompose_real = any(
        row["task"] == "decompose_layers" and row["providers"]
        for row in capabilities.json()["tasks"]
    )
    if not decompose_real:
        assert any(
            layer.get("simulated") is True
            for layer in layers
            if layer.get("role") in {"background", "subject"}
        )
    assert any(layer.get("kind") == "text" for layer in layers)
    assert final["original_document"]["layers"] == []

    exported = client.post(
        f"/sessions/{session_id}/export",
        json={"format": "png", "scale": 1.0, "quality": 90},
    )
    assert exported.status_code == 200, exported.text
    meta, _ = inspect_image_bytes(exported.content)
    assert meta.width > 0
