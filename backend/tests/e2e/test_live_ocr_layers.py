"""Live acceptance for OCR text extraction during layer decomposition."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, cast

import pytest
import pyvips

from app.services.image_svc import inspect_image_bytes
from tests.e2e.helpers import (
    count_session_rows,
    create_session,
    fetch_tool_run,
    upload_png,
    wait_for,
)

if TYPE_CHECKING:
    from tests.e2e.helpers import LiveUser

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(
        os.getenv("E2E") != "1",
        reason="Set E2E=1 to run live OCR end-to-end tests",
    ),
]


def _text_image() -> bytes:
    """Build a white canvas with black text for OCR extraction.

    Returns:
        PNG bytes containing readable text.
    """
    glyphs = pyvips.Image.text("HELLO WORLD", font="sans 64", width=400, align="centre")
    patch = (glyphs > 128).ifthenelse(0, 255).cast("uchar")
    canvas = pyvips.Image.black(512, 256).new_from_image([255, 255, 255]).cast("uchar")
    return bytes(canvas.insert(patch, 56, 100).write_to_buffer(".png"))


def _real_ocr_available(user: LiveUser) -> bool:
    """Return whether the running stack declares a real OCR provider.

    Args:
        user: Authenticated live user.

    Returns:
        True when the capability report lists a provider for `ocr`.
    """
    response = user.client.get("/providers/capabilities")
    assert response.status_code == 200, response.text
    rows = cast("list[dict[str, object]]", response.json()["tasks"])
    return any(row["task"] == "ocr" and row["providers"] for row in rows)


def test_live_decompose_extracts_text_layers(live_module_user: LiveUser) -> None:
    """A real decompose run creates editable text layers and exports."""
    if not _real_ocr_available(live_module_user):
        pytest.skip("No real OCR provider is configured")

    asset_id = upload_png(live_module_user, _text_image(), "ocr-text.png")
    session_id = create_session(
        live_module_user,
        title="Live OCR layers",
        asset_id=asset_id,
        width=512,
        height=256,
    )
    before = count_session_rows(session_id)

    queued = live_module_user.client.post(
        f"/sessions/{session_id}/execute-tool",
        json={
            "tool_name": "decompose_layers",
            "input_params": {"include_text": True},
        },
    )
    assert queued.status_code == 202, queued.text
    tool_run_id = str(queued.json()["tool_run_id"])

    def terminal() -> dict[str, object] | None:
        run = fetch_tool_run(tool_run_id)
        if run and run["status"] in {"succeeded", "failed"}:
            return run
        return None

    run = cast("dict[str, object]", wait_for(terminal, timeout=300))
    assert run["status"] == "succeeded", run
    result_data = cast("dict[str, object]", run["result_data"])
    assert cast("int", result_data["text_count"]) >= 1
    assert cast("list[object]", result_data["text_layer_ids"])

    detail = live_module_user.client.get(f"/sessions/{session_id}")
    assert detail.status_code == 200, detail.text
    document = cast("dict[str, object]", detail.json()["document"])
    layers = cast("list[dict[str, object]]", document["layers"])
    roles = {layer["role"] for layer in layers}
    assert {"background", "subject"} <= roles
    text_layers = [layer for layer in layers if layer["role"] == "text"]
    assert text_layers
    assert any("HELLO" in str(layer["text_content"]).upper() for layer in text_layers)
    after = count_session_rows(session_id)
    assert after["revisions"] > before["revisions"]

    exported = live_module_user.client.post(
        f"/sessions/{session_id}/export",
        json={"format": "png", "scale": 1.0, "quality": 85},
    )
    assert exported.status_code == 200, exported.text
    meta, _ = inspect_image_bytes(exported.content)
    assert (meta.width, meta.height) == (512, 256)
