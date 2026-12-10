"""End-to-end acceptance tests for commercial modules.

Covers marketing templates, batch processing pipeline + ZIP export,
usage & cost dashboard summary, and SAM-2 embedding/decoder contracts.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
from typing import TYPE_CHECKING, cast
import zipfile

import pytest
import pyvips

from app.providers.mock_provider import MockVisionProvider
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
        reason="Set E2E=1 to run commercial features end-to-end tests",
    ),
]


def _make_sample_png(seed: str) -> bytes:
    """Create a deterministic PNG image using MockVisionProvider.

    Args:
        seed: Prompt seed for synthetic test image generation.

    Returns:
        Encoded PNG bytes.
    """
    return asyncio.run(
        MockVisionProvider(step_delay=0.0).generate_image(seed, 256, 256, 1)
    )[0]


def test_marketing_templates_catalog_and_apply(live_module_user: LiveUser) -> None:
    """List, filter, and instantiate marketing templates with and without assets."""
    catalog_resp = live_module_user.client.get("/marketing-templates")
    assert catalog_resp.status_code == 200, catalog_resp.text
    templates = cast("list[dict[str, object]]", catalog_resp.json()["templates"])
    assert len(templates) >= 4

    filtered_resp = live_module_user.client.get(
        "/marketing-templates",
        params={"category": "ecommerce_hero"},
    )
    assert filtered_resp.status_code == 200, filtered_resp.text
    filtered = cast("list[dict[str, object]]", filtered_resp.json()["templates"])
    assert filtered
    assert all(item["category"] == "ecommerce_hero" for item in filtered)

    target_template = filtered[0]
    template_id = str(target_template["id"])
    expected_w = int(cast("int", target_template["canvas_width"]))
    expected_h = int(cast("int", target_template["canvas_height"]))

    # 1. Apply with an owned source asset (immediate session bootstrap, no generation)
    source_asset_id = upload_png(
        live_module_user, _make_sample_png("hero-bottle"), "hero-bottle.png"
    )
    apply_asset_resp = live_module_user.client.post(
        f"/marketing-templates/{template_id}/apply",
        json={
            "subject_prompt": "minimalist glass serum bottle",
            "source_asset_id": source_asset_id,
            "include_text_overlay": True,
            "locale": "en",
        },
    )
    assert apply_asset_resp.status_code == 201, apply_asset_resp.text
    applied = cast("dict[str, object]", apply_asset_resp.json())
    assert applied["tool_run_id"] is None

    session_resp = live_module_user.client.get(f"/sessions/{applied['session_id']}")
    assert session_resp.status_code == 200, session_resp.text
    doc = cast("dict[str, object]", session_resp.json()["document"])
    assert doc["canvas_width"] == expected_w
    assert doc["canvas_height"] == expected_h
    layers = cast("list[dict[str, object]]", doc["layers"])
    assert any(layer["kind"] == "raster" for layer in layers)

    # 2. Apply without source_asset_id (queues async generate_image tool run)
    apply_gen_resp = live_module_user.client.post(
        f"/marketing-templates/{template_id}/apply",
        json={
            "subject_prompt": "ceramic coffee mug on oak table",
            "candidate_count": 1,
            "include_text_overlay": True,
            "locale": "zh",
        },
    )
    assert apply_gen_resp.status_code == 201, apply_gen_resp.text
    gen_data = cast("dict[str, object]", apply_gen_resp.json())
    tool_run_id = str(gen_data["tool_run_id"])
    assert tool_run_id

    def _run_done() -> dict[str, object] | None:
        run = fetch_tool_run(tool_run_id)
        if run and run["status"] in {"succeeded", "failed"}:
            return run
        return None

    run = cast("dict[str, object]", wait_for(_run_done, timeout=90))
    assert run["status"] == "succeeded", run


def test_batch_processing_pipeline_and_zip_export(live_module_user: LiveUser) -> None:
    """Create a multi-image batch job, wait for ARQ completion, and export ZIP."""
    asset_one = upload_png(
        live_module_user, _make_sample_png("batch-1"), "batch-one.png"
    )
    asset_two = upload_png(
        live_module_user, _make_sample_png("batch-2"), "batch-two.png"
    )

    create_resp = live_module_user.client.post(
        "/batch-jobs",
        json={
            "title": "E2E Commercial Batch",
            "asset_ids": [asset_one, asset_two],
            "steps": [
                {
                    "step_type": "adjust_color",
                    "adjustments": {"exposure": 0.2, "contrast": 0.1},
                },
                {"step_type": "resize_aspect", "aspect_ratio": "1:1"},
            ],
            "filenames": {
                asset_one: "batch-one.png",
                asset_two: "batch-two.png",
            },
        },
    )
    assert create_resp.status_code == 202, create_resp.text
    batch_id = str(create_resp.json()["id"])

    def _batch_done() -> dict[str, object] | None:
        resp = live_module_user.client.get(f"/batch-jobs/{batch_id}")
        assert resp.status_code == 200, resp.text
        data = cast("dict[str, object]", resp.json())
        if data["status"] in {"completed", "partial_failed", "failed", "cancelled"}:
            return data
        return None

    detail = cast("dict[str, object]", wait_for(_batch_done, timeout=90))
    assert detail["status"] == "completed", detail
    assert detail["completed_items"] == 2
    assert detail["failed_items"] == 0

    zip_resp = live_module_user.client.get(f"/batch-jobs/{batch_id}/export-zip")
    assert zip_resp.status_code == 200, zip_resp.text
    assert "application/zip" in zip_resp.headers.get("content-type", "")

    with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
        names = zf.namelist()
        assert "manifest.json" in names
        manifest = cast("dict[str, object]", json.loads(zf.read("manifest.json")))
        assert manifest["batch_id"] == batch_id
        png_names = [name for name in names if name.lower().endswith(".png")]
        assert len(png_names) == 2
        for name in png_names:
            image = pyvips.Image.new_from_buffer(zf.read(name), "")
            assert image.width > 0
            assert image.height > 0


def test_usage_summary_aggregates_runs_and_batches(
    live_module_user: LiveUser,
) -> None:
    """Verify usage dashboard endpoint aggregates runs, assets, and quota metrics."""
    resp_7d = live_module_user.client.get("/usage/summary", params={"days": 7})
    assert resp_7d.status_code == 200, resp_7d.text
    payload = cast("dict[str, object]", resp_7d.json())
    assert payload["window_days"] == 7
    assert payload["currency"] == "USD"
    totals = cast("dict[str, object]", payload["totals"])
    assert int(cast("int", totals["total_runs"])) >= 1
    assert int(cast("int", totals["asset_count"])) >= 2
    assert int(cast("int", totals["storage_bytes"])) > 0
    assert int(cast("int", totals["total_batch_jobs"])) >= 1
    daily_series = cast("list[object]", payload["daily_series"])
    assert len(daily_series) == 7

    quota = cast("dict[str, object]", payload["quota"])
    assert int(cast("int", quota["max_queued_runs"])) >= 1


def test_sam_embedding_and_decoder_model_contract(
    live_module_user: LiveUser,
) -> None:
    """Verify SAM embedding endpoint and optional ONNX decoder download contract."""
    asset_id = upload_png(
        live_module_user, _make_sample_png("sam-e2e"), "sam-e2e.png"
    )
    session_id = create_session(
        live_module_user, title="SAM Embedding E2E", asset_id=asset_id
    )
    session_resp = live_module_user.client.get(f"/sessions/{session_id}")
    assert session_resp.status_code == 200, session_resp.text
    layers = cast("list[dict[str, object]]", session_resp.json()["document"]["layers"])
    layer_id = str(layers[0]["id"])

    emb_resp = live_module_user.client.post(
        f"/sessions/{session_id}/segment-embedding",
        json={"layer_id": layer_id},
    )
    assert emb_resp.status_code in {200, 503}, emb_resp.text
    if emb_resp.status_code == 200:
        emb_data = cast("dict[str, object]", emb_resp.json())
        assert emb_data["asset_id"] == asset_id
        assert emb_data["dtype"] == "float16"
        assert emb_data["compression"] == "gzip"
        assert isinstance(emb_data["embedding_b64"], str)
        assert len(cast("list[object]", emb_data["transform_matrix"])) == 3

        cached_resp = live_module_user.client.post(
            f"/sessions/{session_id}/segment-embedding",
            json={"layer_id": layer_id},
        )
        assert cached_resp.status_code == 200
        assert cached_resp.json()["cached"] is True

    decoder_resp = live_module_user.client.get("/sessions/segmentation/decoder-model")
    assert decoder_resp.status_code in {200, 404}, decoder_resp.text
