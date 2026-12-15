"""Live stress suite for DashScope qwen-image-3.0-pro multi-ref & worker chains."""

from __future__ import annotations

import asyncio
import os
import time
from typing import TYPE_CHECKING, Any, cast
import uuid

import pytest
import pyvips

from app.models.asset import Asset
from app.models.tool_run import ToolRun
from app.providers.cloud_provider import CloudAPIProvider
from app.providers.tasks import VisionTask
from app.schemas.layer_doc import LayerDocument, LayerNode
from app.services.image_svc import inspect_image_bytes, mask_has_selection
from app.services.region_grounding import get_grounding_model
from app.services.selection_svc import SelectionService
from app.services.storage_svc import StorageService
from tests.test_worker import (
    _current_doc,  # pyright: ignore[reportPrivateUsage]
    _harness,  # pyright: ignore[reportPrivateUsage]
    _run_job,  # pyright: ignore[reportPrivateUsage]
)

if TYPE_CHECKING:
    from tests.e2e.helpers import LiveBudget

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.getenv("REAL_PROVIDER_SMOKE") != "1",
        reason="Set REAL_PROVIDER_SMOKE=1 to call the configured live providers",
    ),
]


def _has_dashscope_task(provider: CloudAPIProvider, task: VisionTask) -> bool:
    """Return whether `dashscope` serves the given task with multi-ref support.

    Args:
        provider: Configured real CloudAPIProvider.
        task: Target visual task.

    Returns:
        True when `dashscope` is listed among active task providers.
    """
    return any(
        row["task"] == task.value and "dashscope" in cast("list[str]", row["providers"])
        for row in provider.capabilities()
    )


def _has_real_provider(provider: CloudAPIProvider, task: VisionTask) -> bool:
    """Return whether at least one real provider serves the given task.

    Args:
        provider: Configured real CloudAPIProvider.
        task: Target visual task.

    Returns:
        True when the capability row lists at least one real provider.
    """
    return any(
        row["task"] == task.value and bool(row["providers"])
        for row in provider.capabilities()
    )


def _box_scene_png(
    width: int,
    height: int,
    bg_rgb: list[int],
    box_rgb: list[int],
    box_rect: tuple[int, int, int, int],
) -> bytes:
    """Build an RGB PNG canvas with a solid inner rectangle.

    Args:
        width: Canvas pixel width.
        height: Canvas pixel height.
        bg_rgb: Background `[R, G, B]`.
        box_rgb: Rectangle `[R, G, B]`.
        box_rect: `(left, top, box_width, box_height)` in pixels.

    Returns:
        Encoded PNG bytes.
    """
    left, top, box_w, box_h = box_rect
    canvas = pyvips.Image.black(width, height).new_from_image(bg_rgb).cast("uchar")
    box = pyvips.Image.black(box_w, box_h).new_from_image(box_rgb).cast("uchar")
    return bytes(canvas.insert(box, left, top).write_to_buffer(".png"))


def _rect_mask_png(
    width: int,
    height: int,
    box_rect: tuple[int, int, int, int],
) -> bytes:
    """Build a single-channel mask PNG selecting `box_rect`.

    Args:
        width: Mask pixel width.
        height: Mask pixel height.
        box_rect: `(left, top, box_width, box_height)` in pixels.

    Returns:
        Encoded grayscale mask PNG bytes.
    """
    left, top, box_w, box_h = box_rect
    mask = pyvips.Image.black(width, height).cast("uchar")
    selected = pyvips.Image.black(box_w, box_h).new_from_image(255).cast("uchar")
    return bytes(mask.insert(selected, left, top).write_to_buffer(".png"))


def _stripe_swatch_png(
    width: int,
    height: int,
    left_rgb: list[int],
    right_rgb: list[int],
) -> bytes:
    """Build a two-tone reference swatch PNG.

    Args:
        width: Swatch width.
        height: Swatch height.
        left_rgb: Left half `[R, G, B]`.
        right_rgb: Right half `[R, G, B]`.

    Returns:
        Encoded PNG bytes.
    """
    canvas = pyvips.Image.black(width, height).new_from_image(left_rgb).cast("uchar")
    right_half = (
        pyvips.Image.black(width // 2, height).new_from_image(right_rgb).cast("uchar")
    )
    return bytes(canvas.insert(right_half, width // 2, 0).write_to_buffer(".png"))


def _crop_mean_diff(
    first_bytes: bytes,
    second_bytes: bytes,
    crop_rect: tuple[int, int, int, int],
) -> float:
    """Compute mean absolute RGB difference inside `crop_rect`.

    Args:
        first_bytes: First encoded image.
        second_bytes: Second encoded image.
        crop_rect: `(left, top, crop_width, crop_height)`.

    Returns:
        Mean absolute RGB channel difference within the crop.
    """
    left, top, crop_w, crop_h = crop_rect
    first = (
        pyvips.Image.new_from_buffer(first_bytes, "")
        .extract_band(0, n=3)
        .crop(left, top, crop_w, crop_h)
    )
    second = (
        pyvips.Image.new_from_buffer(second_bytes, "")
        .extract_band(0, n=3)
        .crop(left, top, crop_w, crop_h)
    )
    return float(
        cast(
            "float",
            (first.cast("int") - second.cast("int")).abs().avg(),
        )
    )


def _wire_stateful_storage_and_redis(
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, Any],
) -> dict[str, bytes]:
    """Attach an in-memory object store and Redis hash map to a worker harness.

    Args:
        monkeypatch: Pytest monkeypatch fixture.
        env: Mutable worker test harness dictionary.

    Returns:
        Shared `storage_key -> bytes` dictionary populated by worker saves.
    """
    files: dict[str, bytes] = {}
    hashes: dict[str, dict[str, str]] = {}

    async def save_file_bytes(
        _self: object,
        key: str,
        data: bytes,
        _content_type: str = "image/png",
    ) -> None:
        await asyncio.sleep(0)
        files[key] = data

    async def read_file_bytes(_self: object, key: str) -> bytes:
        await asyncio.sleep(0)
        if key not in files:
            raise FileNotFoundError(key)
        return files[key]

    async def hset(
        key: str,
        field: str | None = None,
        value: str | None = None,
        mapping: dict[str, Any] | None = None,
    ) -> int:
        await asyncio.sleep(0)
        bucket = hashes.setdefault(key, {})
        if mapping:
            for map_k, map_v in mapping.items():
                bucket[str(map_k)] = str(map_v)
        if field is not None and value is not None:
            bucket[str(field)] = str(value)
        return len(bucket)

    async def hgetall(key: str) -> dict[str, str]:
        await asyncio.sleep(0)
        return dict(hashes.get(key, {}))

    monkeypatch.setattr(StorageService, "save_file_bytes", save_file_bytes)
    monkeypatch.setattr(StorageService, "read_file_bytes", read_file_bytes)
    env["redis"].hset.side_effect = hset
    env["redis"].hgetall.side_effect = hgetall
    return files


def _register_seed_asset(
    env: dict[str, Any],
    files: dict[str, bytes],
    image_bytes: bytes,
) -> uuid.UUID:
    """Persist an initial raster asset in the harness DB and in-memory store.

    Args:
        env: Mutable worker test harness dictionary.
        files: In-memory `storage_key -> bytes` dictionary.
        image_bytes: Encoded PNG bytes.

    Returns:
        Registered `Asset.id` UUID.
    """
    meta, _ = inspect_image_bytes(image_bytes)
    asset_id = uuid.uuid4()
    session_id = env["session"].id
    key = f"sessions/{session_id}/assets/{asset_id}.png"
    files[key] = image_bytes
    env["assets"][asset_id] = Asset(
        id=asset_id,
        user_id=env["session"].user_id,
        storage_key=key,
        mime_type="image/png",
        width=meta.width,
        height=meta.height,
        file_size=len(image_bytes),
    )
    return asset_id


def _queue_next_step(
    env: dict[str, Any],
    tool_name: str,
    input_params: dict[str, Any],
) -> None:
    """Bind a fresh queued `ToolRun` onto an existing session harness.

    Args:
        env: Mutable worker test harness dictionary.
        tool_name: Worker tool identifier.
        input_params: Tool parameter payload.
    """
    next_run = ToolRun(
        id=uuid.uuid4(),
        session_id=env["session"].id,
        tool_name=tool_name,
        input_params=input_params,
        status="queued",
        progress=0,
    )
    env["run"] = next_run
    env["db"].execute.return_value.scalar_one_or_none.return_value = next_run


@pytest.mark.asyncio
async def test_live_qwen_multi_reference_generate_non_square_and_clamped_bounds(
    live_budget: LiveBudget,
) -> None:
    """Multi-reference generation aligns non-square 768x1024 and clamped <512 sizes."""
    provider = CloudAPIProvider(mode="real")
    if not _has_dashscope_task(provider, VisionTask.GENERATE):
        pytest.skip("DashScope generation provider is not configured")

    ref_shape = _box_scene_png(
        256,
        256,
        [248, 248, 246],
        [28, 142, 118],
        (64, 48, 128, 160),
    )
    ref_palette = _stripe_swatch_png(256, 256, [232, 98, 68], [242, 196, 92])

    live_budget.charge(1)
    poster_res = await provider.run_task(
        VisionTask.GENERATE,
        prompt=(
            "minimalist e-commerce product poster of a ceramic vase inspired by "
            "the first reference silhouette and the second reference coral-gold palette"
        ),
        width=768,
        height=1024,
        count=1,
        reference_images=[ref_shape, ref_palette],
    )
    assert poster_res.source.startswith("cloud:dashscope")
    poster_images = cast("list[bytes]", poster_res.output)
    assert len(poster_images) == 1
    poster_meta, _ = inspect_image_bytes(poster_images[0])
    assert (poster_meta.width, poster_meta.height) == (768, 1024)
    poster_vips = pyvips.Image.new_from_buffer(poster_images[0], "").extract_band(
        0, n=3
    )
    assert float(cast("float", poster_vips.deviate())) > 5.0

    live_budget.charge(1)
    clamped_res = await provider.run_task(
        VisionTask.GENERATE,
        prompt="clean square product icon inspired by the reference teal block",
        width=384,
        height=384,
        count=1,
        reference_images=[ref_shape],
    )
    assert clamped_res.source.startswith("cloud:dashscope")
    clamped_images = cast("list[bytes]", clamped_res.output)
    assert len(clamped_images) == 1
    clamped_meta, _ = inspect_image_bytes(clamped_images[0])
    assert (clamped_meta.width, clamped_meta.height) == (384, 384)
    print(
        f"[live] multi-ref generate poster={poster_meta.width}x{poster_meta.height} "
        f"clamped={clamped_meta.width}x{clamped_meta.height} source={poster_res.source}"
    )


@pytest.mark.asyncio
async def test_live_qwen_multi_reference_inpaint_non_square(
    live_budget: LiveBudget,
) -> None:
    """Multi-reference inpainting modifies masked pixels and preserves corners."""
    provider = CloudAPIProvider(mode="real")
    if not _has_dashscope_task(provider, VisionTask.INPAINT):
        pytest.skip("DashScope inpaint provider is not configured")

    rect = (192, 120, 256, 240)
    base = _box_scene_png(640, 480, [238, 236, 230], [22, 38, 105], rect)
    mask = _rect_mask_png(640, 480, rect)
    ref_swatch = _stripe_swatch_png(256, 256, [235, 92, 64], [248, 182, 76])

    live_budget.charge(1)
    result = await provider.run_task(
        VisionTask.INPAINT,
        image_data=base,
        mask_data=mask,
        prompt=(
            "replace the dark blue center box with a glossy coral gift box "
            "matching the warm coral-amber reference swatch"
        ),
        reference_images=[ref_swatch],
    )
    assert result.source.startswith("cloud:dashscope")
    out_bytes = cast("bytes", result.output)
    out_meta, _ = inspect_image_bytes(out_bytes)
    assert (out_meta.width, out_meta.height) == (640, 480)

    center_diff = _crop_mean_diff(base, out_bytes, (224, 150, 192, 180))
    corner_diff = _crop_mean_diff(base, out_bytes, (0, 0, 48, 48))
    assert center_diff > 5.0
    assert corner_diff < 1.0
    print(
        f"[live] multi-ref inpaint 640x480 center_diff={center_diff:.2f} "
        f"corner_diff={corner_diff:.3f} source={result.source}"
    )


@pytest.mark.asyncio
async def test_live_worker_complex_edit_chain_end_to_end(
    monkeypatch: pytest.MonkeyPatch,
    live_budget: LiveBudget,
) -> None:
    """Run prompt-select -> multi-ref replace -> relight -> decompose_layers."""
    provider = CloudAPIProvider(mode="real")
    required_tasks = (
        VisionTask.SEGMENT,
        VisionTask.INPAINT,
        VisionTask.RELIGHT,
        VisionTask.REMOVE_BACKGROUND,
        VisionTask.DECOMPOSE_LAYERS,
    )
    if not all(_has_real_provider(provider, task) for task in required_tasks):
        pytest.skip("Complex worker chain requires real segment/inpaint/relight/cutout")
    if not _has_dashscope_task(provider, VisionTask.INPAINT):
        pytest.skip("Complex worker chain requires DashScope multi-ref inpaint")
    if get_grounding_model() is None:
        pytest.skip("No VLM grounding model configured for select_region_by_prompt")

    base_png = _box_scene_png(
        512,
        512,
        [244, 240, 232],
        [24, 48, 132],
        (160, 160, 192, 192),
    )
    swatch_png = _stripe_swatch_png(256, 256, [230, 95, 65], [245, 185, 80])

    placeholder_doc = LayerDocument(canvas_width=512, canvas_height=512, layers=[])
    env = _harness(
        "select_region_by_prompt",
        {"layer_id": "base", "prompt": "the dark blue square in the center"},
        placeholder_doc,
    )
    files = _wire_stateful_storage_and_redis(monkeypatch, env)
    base_asset_id = _register_seed_asset(env, files, base_png)
    ref_asset_id = _register_seed_asset(env, files, swatch_png)

    seeded_doc = LayerDocument(
        canvas_width=512,
        canvas_height=512,
        active_layer_id="base",
        layers=[
            LayerNode(
                id="base",
                name="Base Scene",
                kind="raster",
                role="base",
                asset_id=base_asset_id,
                z_index=0,
                visible=True,
            ),
            LayerNode(
                id="ref_swatch",
                name="Coral Reference Swatch",
                kind="raster",
                role="object",
                asset_id=ref_asset_id,
                z_index=1,
                visible=False,
            ),
        ],
    )
    initial_rev_id = cast("uuid.UUID", env["session"].current_revision_id)
    env["revisions"][initial_rev_id].document = seeded_doc.model_dump(mode="json")

    # Step 1: select_region_by_prompt (remote-sam PromptUnsupportedError -> VLM -> SAM).
    # Note: LiveBudget specifically tracks DashScope image generation/edit calls
    # (MAX_LIVE_GENERATIONS=6 across this module: 2 + 1 + 3 = 6); local/LAN SAM
    # segmentation does not consume image generation quota.
    t0 = time.monotonic()
    step1 = await _run_job(env, provider)
    print(
        f"[live] step1 select_region_by_prompt elapsed={time.monotonic() - t0:.1f}s "
        f"source={step1.get('data', {}).get('source')}"
    )
    assert step1["status"] == "succeeded"
    assert str(step1["data"]["source"]).startswith("cloud:")
    selection = await SelectionService(env["redis"]).get(
        env["session"].id, initial_rev_id
    )
    assert selection.mask_asset_id is not None
    mask_asset = env["assets"][selection.mask_asset_id]
    assert await asyncio.to_thread(mask_has_selection, files[mask_asset.storage_key])

    # Step 2: replace_selection via active Redis selection + hidden reference_layer_ids
    live_budget.charge(1)
    _queue_next_step(
        env,
        "replace_selection",
        {
            "layer_id": "base",
            "prompt": (
                "replace the dark blue square with a sculpted coral gift box "
                "matching the reference color swatch"
            ),
            "reference_layer_ids": ["ref_swatch"],
        },
    )
    t1 = time.monotonic()
    step2 = await _run_job(env, provider)
    print(
        f"[live] step2 replace_selection elapsed={time.monotonic() - t1:.1f}s "
        f"source={step2.get('data', {}).get('source')}"
    )
    assert step2["status"] == "succeeded"
    assert str(step2["data"]["source"]).startswith("cloud:dashscope")
    doc_after_replace = _current_doc(env)
    patch_layer = next(
        layer for layer in doc_after_replace.layers if layer.name == "Inpaint Patch"
    )
    assert doc_after_replace.active_layer_id == patch_layer.id
    assert patch_layer.asset_id is not None
    patch_bytes = files[env["assets"][patch_layer.asset_id].storage_key]
    patch_meta, _ = inspect_image_bytes(patch_bytes)
    assert (patch_meta.width, patch_meta.height) == (512, 512)
    replace_diff = _crop_mean_diff(base_png, patch_bytes, (192, 192, 128, 128))
    assert replace_diff > 5.0

    # Step 3: relight the active replaced layer via DashScope qwen-image-3.0-pro
    live_budget.charge(1)
    _queue_next_step(
        env,
        "relight",
        {"prompt": "warm golden sunset studio lighting from the upper left"},
    )
    t2 = time.monotonic()
    step3 = await _run_job(env, provider)
    print(
        f"[live] step3 relight elapsed={time.monotonic() - t2:.1f}s "
        f"source={step3.get('data', {}).get('source')}"
    )
    assert step3["status"] == "succeeded"
    assert str(step3["data"]["source"]).startswith("cloud:dashscope")
    doc_after_relight = _current_doc(env)
    relight_layer = next(
        layer for layer in doc_after_relight.layers if layer.name == "Relighted Layer"
    )
    assert doc_after_relight.active_layer_id == relight_layer.id
    assert relight_layer.asset_id is not None
    relight_bytes = files[env["assets"][relight_layer.asset_id].storage_key]
    relight_meta, _ = inspect_image_bytes(relight_bytes)
    assert (relight_meta.width, relight_meta.height) == (512, 512)
    relight_diff = _crop_mean_diff(patch_bytes, relight_bytes, (0, 0, 512, 512))
    assert relight_diff > 0.5

    # Step 4: decompose_layers (xlpr8 u2net cutout + DashScope background repair)
    live_budget.charge(1)
    _queue_next_step(
        env,
        "decompose_layers",
        {"layer_id": relight_layer.id, "include_text": False},
    )
    t3 = time.monotonic()
    step4 = await _run_job(env, provider)
    print(
        f"[live] step4 decompose_layers elapsed={time.monotonic() - t3:.1f}s "
        f"source={step4.get('data', {}).get('source')}"
    )
    assert step4["status"] == "succeeded"
    step4_source = str(step4["data"]["source"])
    assert "dashscope" in step4_source
    doc_final = _current_doc(env)
    bg_layer = next(layer for layer in doc_final.layers if layer.role == "background")
    fg_layer = next(layer for layer in doc_final.layers if layer.role == "subject")
    assert bg_layer.asset_id is not None
    assert fg_layer.asset_id is not None
    bg_bytes = files[env["assets"][bg_layer.asset_id].storage_key]
    fg_bytes = files[env["assets"][fg_layer.asset_id].storage_key]
    bg_meta, _ = inspect_image_bytes(bg_bytes)
    fg_meta, _ = inspect_image_bytes(fg_bytes)
    assert (bg_meta.width, bg_meta.height) == (512, 512)
    assert (fg_meta.width, fg_meta.height) == (512, 512)
    fg_vips = pyvips.Image.new_from_buffer(fg_bytes, "")
    assert fg_vips.bands == 4
    print(
        f"[live] 4-step worker chain select={step1['data']['source']} "
        f"replace_diff={replace_diff:.2f} relight_diff={relight_diff:.2f} "
        f"decompose={step4_source} revisions={len(env['revisions'])}"
    )
