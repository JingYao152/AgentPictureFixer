"""Structural acceptance for mock-backed visual tasks."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import os
from typing import TYPE_CHECKING, cast

import pytest
import pyvips

from app.core.errors import ErrorCode
from app.providers.mock_provider import MockVisionProvider
from app.providers.tasks import VisionTask
from tests.e2e.helpers import (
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
        reason="Set E2E=1 to run mock pipeline end-to-end tests",
    ),
]


@dataclass
class MockSession:
    """Session prepared with an uploaded base asset."""

    user: LiveUser
    session_id: str


@pytest.fixture(scope="module")
def mock_session(live_module_user: LiveUser) -> MockSession:
    """Create a session from an uploaded asset without real generation.

    Returns:
        Prepared mock pipeline session.
    """
    image = asyncio.run(
        MockVisionProvider(step_delay=0.0).generate_image("base", 256, 256, 1)
    )[0]
    asset_id = upload_png(live_module_user, image, "mock-base.png")
    session_id = create_session(
        live_module_user, title="Mock pipeline", asset_id=asset_id
    )
    print(f"[smoke] session {session_id} created with asset {asset_id}")
    return MockSession(user=live_module_user, session_id=session_id)


def _session_detail(session: MockSession) -> dict[str, object]:
    """Read the current session detail.

    Args:
        session: Mock pipeline session.

    Returns:
        Session detail payload.
    """
    response = session.user.client.get(f"/sessions/{session.session_id}")
    assert response.status_code == 200, response.text
    return cast("dict[str, object]", response.json())


def _execute_tool(
    session: MockSession,
    tool_name: str,
    params: dict[str, object],
    *,
    timeout: int = 90,
) -> dict[str, object]:
    """Run an async tool and wait for its terminal state.

    Args:
        session: Mock pipeline session.
        tool_name: Registered tool name.
        params: Tool input parameters.
        timeout: Seconds to wait for a terminal state.

    Returns:
        Persisted ToolRun state.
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
    return {**run, "tool_run_id": tool_run_id}


@pytest.fixture(scope="module")
def real_tasks(live_module_user: LiveUser) -> set[str]:
    """Return the tasks served by a real provider in this environment.

    Args:
        live_module_user: Authenticated live user for the running stack.

    Returns:
        Task names whose capability row lists at least one provider.
    """
    response = live_module_user.client.get("/providers/capabilities")
    assert response.status_code == 200, response.text
    rows = cast("list[dict[str, object]]", response.json()["tasks"])
    return {str(row["task"]) for row in rows if cast("list[object]", row["providers"])}


def _first_layer_id(session: MockSession) -> str:
    """Return the first layer ID of the session document.

    Args:
        session: Mock pipeline session.

    Returns:
        Layer UUID string.
    """
    detail = _session_detail(session)
    document = cast("dict[str, object]", detail["document"])
    layers = cast("list[dict[str, object]]", document["layers"])
    return str(layers[0]["id"])


def _assert_source(run: dict[str, object], task: str, real_tasks: set[str]) -> None:
    """Assert the run's provenance matches the configured providers.

    Args:
        run: Persisted tool run.
        task: Visual task serving the tool.
        real_tasks: Tasks served by a real provider.
    """
    data = cast("dict[str, object]", run["result_data"])
    source = str(data["source"])
    parts = [part.strip() for part in source.split(",") if part.strip()]
    if task in real_tasks:
        assert parts and all(part.startswith("cloud:") for part in parts), source
    else:
        assert parts and all(part == "mock" for part in parts), source
        assert data["fallback_reason"] is not None


def test_remove_background_pipeline(
    mock_session: MockSession, real_tasks: set[str]
) -> None:
    """Background removal succeeds and adds a subject layer."""
    before = count_session_rows(mock_session.session_id)
    run = _execute_tool(mock_session, "remove_background", {})
    _assert_source(run, "remove_background", real_tasks)

    detail = _session_detail(mock_session)
    document = cast("dict[str, object]", detail["document"])
    layers = cast("list[dict[str, object]]", document["layers"])
    assert any(layer["role"] == "subject" for layer in layers)
    assert (
        count_session_rows(mock_session.session_id)["revisions"] > before["revisions"]
    )


def test_decompose_layers_pipeline(
    mock_session: MockSession, real_tasks: set[str]
) -> None:
    """Layer decomposition returns subject and background layers."""
    run = _execute_tool(mock_session, "decompose_layers", {})
    _assert_source(run, "decompose_layers", real_tasks)

    detail = _session_detail(mock_session)
    document = cast("dict[str, object]", detail["document"])
    layers = cast("list[dict[str, object]]", document["layers"])
    assert {"subject", "background"} <= {layer["role"] for layer in layers}


def test_inpaint_pipelines(mock_session: MockSession, real_tasks: set[str]) -> None:
    """Erase and replace selection both commit a new revision."""
    mask = pyvips.Image.black(256, 256, bands=1).new_from_image([255])
    mask_asset = upload_png(
        mock_session.user, bytes(mask.write_to_buffer(".png")), "mask.png"
    )
    layer_id = _first_layer_id(mock_session)

    cases: list[tuple[str, dict[str, object]]] = [
        (
            "erase_selection",
            {"layer_id": layer_id, "mask_asset_id": mask_asset},
        ),
        (
            "replace_selection",
            {
                "layer_id": layer_id,
                "mask_asset_id": mask_asset,
                "prompt": "red flowers",
            },
        ),
    ]
    for tool_name, params in cases:
        before = count_session_rows(mock_session.session_id)
        run = _execute_tool(mock_session, tool_name, params, timeout=240)
        _assert_source(run, "inpaint", real_tasks)
        after = count_session_rows(mock_session.session_id)
        assert after["revisions"] > before["revisions"]


def test_prompt_selection_feeds_the_erase_pipeline(
    mock_session: MockSession, real_tasks: set[str]
) -> None:
    """A prompt-driven mask is consumed by the downstream erase run."""
    selection = _execute_tool(
        mock_session,
        "select_region_by_prompt",
        {"prompt": "the brightest area"},
        timeout=180,
    )
    _assert_source(selection, "segment", real_tasks)
    selection_data = cast("dict[str, object]", selection["result_data"])
    mask_id = str(selection_data["mask_asset_id"])
    print(f"[smoke] select run {selection['tool_run_id']} produced mask {mask_id}")

    before = count_session_rows(mock_session.session_id)
    erase = _execute_tool(
        mock_session,
        "erase_selection",
        {
            "layer_id": _first_layer_id(mock_session),
            "mask_asset_id": mask_id,
            "prompt": "remove the selected subject",
        },
        timeout=240,
    )
    _assert_source(erase, "inpaint", real_tasks)
    print(f"[smoke] erase run {erase['tool_run_id']} consumed mask {mask_id}")
    assert (
        count_session_rows(mock_session.session_id)["revisions"] > before["revisions"]
    )


def test_relight_pipeline(mock_session: MockSession, real_tasks: set[str]) -> None:
    """Background replacement routes through the relight task."""
    before = count_session_rows(mock_session.session_id)
    run = _execute_tool(
        mock_session,
        "replace_background",
        {"layer_id": _first_layer_id(mock_session), "prompt": "sunset"},
        timeout=240,
    )
    _assert_source(run, "relight", real_tasks)
    assert (
        count_session_rows(mock_session.session_id)["revisions"] > before["revisions"]
    )


def test_upscale_pipeline(mock_session: MockSession, real_tasks: set[str]) -> None:
    """Upscaling multiplies the canvas dimensions."""
    before = _session_detail(mock_session)
    before_doc = cast("dict[str, object]", before["document"])
    before_width = cast("int", before_doc["canvas_width"])
    before_height = cast("int", before_doc["canvas_height"])

    run = _execute_tool(
        mock_session,
        "outpaint_and_upscale",
        {
            "target_width": before_width,
            "target_height": before_height,
            "scale": 2.0,
        },
        timeout=240,
    )
    _assert_source(run, "upscale", real_tasks)

    after = _session_detail(mock_session)
    after_doc = cast("dict[str, object]", after["document"])
    assert cast("int", after_doc["canvas_width"]) == before_width * 2


def test_segment_point_requires_real_provider(
    mock_session: MockSession, real_tasks: set[str]
) -> None:
    """Point segmentation reports the missing real provider."""
    if "segment" in real_tasks:
        pytest.skip("A real segment provider is configured; covered by live smoke")
    detail = _session_detail(mock_session)
    document = cast("dict[str, object]", detail["document"])
    layer_id = cast("list[dict[str, object]]", document["layers"])[0]["id"]

    response = mock_session.user.client.post(
        f"/sessions/{mock_session.session_id}/segment-point",
        json={"layer_id": layer_id, "x": 10.0, "y": 10.0},
    )
    assert response.status_code == 503
    assert response.json()["error_code"] == ErrorCode.SEGMENT_PROVIDER_UNAVAILABLE


def test_provider_capabilities_are_credential_free(
    live_module_user: LiveUser,
) -> None:
    """Capability report is consistent and never exposes credentials."""
    response = live_module_user.client.get("/providers/capabilities")
    assert response.status_code == 200, response.text
    payload = response.json()
    rows = {row["task"]: row for row in payload["tasks"]}
    assert set(rows) == {task.value for task in VisionTask}

    if payload["mode"] == "mock":
        # In mock mode every task resolves to the mock fallback by
        # construction; this branch only guards against missing rows.
        for row in rows.values():
            assert row["resolves_to_mock"] is True
    else:
        assert rows["generate"]["resolves_to_mock"] is False
        for row in rows.values():
            assert row["resolves_to_mock"] is (not row["providers"])
    assert "nvapi" not in response.text
    assert "sk-" not in response.text


def test_mock_pipeline_uses_no_real_generation(live_budget: LiveBudget) -> None:
    """Mock pipeline tests never spend real generation budget."""
    assert live_budget.used == 0


def test_mock_session_exports_png(mock_session: MockSession) -> None:
    """A mock-backed session renders a downloadable PNG."""
    response = mock_session.user.client.post(
        f"/sessions/{mock_session.session_id}/export",
        json={"format": "png", "scale": 1.0, "quality": 90},
    )
    assert response.status_code == 200, response.text
    assert response.content.startswith(b"\x89PNG\r\n\x1a\n")
    print(
        f"[smoke] session {mock_session.session_id} exported "
        f"{len(response.content)} bytes"
    )
