"""End-to-end coverage for reference conditioning and PSD interop."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, cast
import uuid

import pytest
import pyvips

from app.core.errors import ErrorCode
from tests.e2e.helpers import (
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
        reason="Set E2E=1 to run multi-reference and PSD end-to-end tests",
    ),
]


def _png(color: list[int]) -> bytes:
    """Build a solid-color PNG.

    Args:
        color: RGB color.

    Returns:
        PNG bytes.
    """
    image = pyvips.Image.black(64, 64).new_from_image(color)
    return bytes(image.write_to_buffer(".png"))


def _session_detail(user: LiveUser, session_id: str) -> dict[str, object]:
    """Read one session detail payload.

    Args:
        user: Authenticated live user.
        session_id: Session UUID.

    Returns:
        Session detail payload.
    """
    response = user.client.get(f"/sessions/{session_id}")
    assert response.status_code == 200, response.text
    return cast("dict[str, object]", response.json())


def _replace_document(
    user: LiveUser,
    session_id: str,
    detail: dict[str, object],
    layers: list[dict[str, object]],
) -> None:
    """Persist a new document revision with the supplied layers.

    Args:
        user: Authenticated live user.
        session_id: Session UUID.
        detail: Current session detail.
        layers: Replacement layer list.
    """
    document = dict(cast("dict[str, object]", detail["document"]))
    document["layers"] = layers
    revision = cast("dict[str, object]", detail["current_revision"])
    response = user.client.patch(
        f"/sessions/{session_id}",
        json={
            "document": document,
            "base_revision_id": revision["id"],
            "action_summary": "e2e document setup",
        },
    )
    assert response.status_code == 200, response.text


def test_multi_reference_generation_contract(live_module_user: LiveUser) -> None:
    """Reference layers route to a capable provider or fail explicitly."""
    base_asset = upload_png(live_module_user, _png([40, 80, 160]), "base.png")
    ref_asset = upload_png(live_module_user, _png([200, 120, 20]), "ref.png")
    session_id = create_session(
        live_module_user, title="Reference contract", asset_id=base_asset
    )
    detail = _session_detail(live_module_user, session_id)
    document = cast("dict[str, object]", detail["document"])
    base_layer = dict(cast("list[dict[str, object]]", document["layers"])[0])
    reference_layer = {
        "id": "layer_reference",
        "name": "StyleRef",
        "kind": "raster",
        "role": "reference",
        "asset_id": ref_asset,
        "visible": False,
        "z_index": 1,
    }
    _replace_document(
        live_module_user, session_id, detail, [base_layer, reference_layer]
    )

    capabilities = live_module_user.client.get("/providers/capabilities")
    assert capabilities.status_code == 200, capabilities.text
    rows = {
        str(row["task"]): row
        for row in cast("list[dict[str, object]]", capabilities.json()["tasks"])
    }
    supports_reference = bool(rows["generate"]["supports_multi_reference"])

    queued = live_module_user.client.post(
        f"/sessions/{session_id}/execute-tool",
        json={
            "tool_name": "generate_image",
            "input_params": {
                "prompt": "product shot on a beach",
                "count": 1,
                "width": 256,
                "height": 256,
                "reference_layer_ids": ["layer_reference"],
            },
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
    if supports_reference:
        assert run["status"] == "succeeded", run
        result = cast("dict[str, object]", run["result_data"])
        assert cast("list[object]", result["generated_asset_ids"])
        assert str(result["source"]).startswith("cloud:")
    else:
        assert run["status"] == "failed", run
        assert run["error_code"] == ErrorCode.PROVIDER_MULTI_REFERENCE_UNSUPPORTED


def test_psd_export_import_round_trip(live_module_user: LiveUser) -> None:
    """A layered document exports to PSD and imports back as a new session."""
    asset = upload_png(live_module_user, _png([30, 140, 90]), "source.png")
    session_id = create_session(
        live_module_user, title="PSD round trip", asset_id=asset
    )
    detail = _session_detail(live_module_user, session_id)
    document = cast("dict[str, object]", detail["document"])
    base_layer = dict(cast("list[dict[str, object]]", document["layers"])[0])
    text_layer = {
        "id": "layer_headline",
        "name": "Headline",
        "kind": "text",
        "role": "text",
        "text_content": "Sale",
        "font_size": 20,
        "font_color": "#FFCC00",
        "transform": {"x": 8, "y": 10},
        "z_index": 1,
    }
    _replace_document(live_module_user, session_id, detail, [base_layer, text_layer])

    exported = live_module_user.client.post(
        f"/sessions/{session_id}/export", json={"format": "psd", "scale": 1.0}
    )
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"] == "image/vnd.adobe.photoshop"
    assert exported.content.startswith(b"8BPS")

    imported = live_module_user.client.post(
        "/sessions/import-psd",
        files={
            "file": (
                "roundtrip.psd",
                exported.content,
                "image/vnd.adobe.photoshop",
            )
        },
        data={"title": "Imported round trip"},
    )
    assert imported.status_code == 201, imported.text
    body = cast("dict[str, object]", imported.json())
    document = cast("dict[str, object]", body["document"])
    layers = cast("list[dict[str, object]]", document["layers"])
    names = [str(layer["name"]) for layer in layers]
    assert names == ["Base Image", "Headline"]
    imported_text = next(layer for layer in layers if layer["kind"] == "text")
    assert imported_text["text_content"] == "Sale"
    assert uuid.UUID(str(body["id"]))
