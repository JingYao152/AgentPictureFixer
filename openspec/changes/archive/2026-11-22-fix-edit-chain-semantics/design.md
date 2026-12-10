## Context

See `proposal.md` — Why. The relevant current contracts:

- Production masks are normalized to RGBA PNG with white RGB and the selection in alpha (`normalize_mask_bytes`). The DashScope adapter currently reads RGB luminance, so a sparse or empty alpha mask becomes a full selection.
- The local SAM provider is point-only: `segment` ignores `prompt` and returns an empty mask when called without points. The existing provider contract already requires a prompt-only request against a point-only provider to fail, not return a placeholder.
- `erase_selection` has no prompt parameter; the worker falls back to `"seamless inpaint"`. DashScope image editing receives only the full image plus text, never the mask, so the user's removal intent must travel in the prompt.
- The worker and API share `ErrorCode`; async failures are mapped from exception types to codes. `LayerDocument.visible` is already the render/export contract.
- `select_region_by_prompt`, `erase_selection`, and `inpaint` share a 300 s deadline. The budget DashScope provider uses a 180 s timeout and one retry, so its worst-case retry budget exceeds the deadline.

## Goals / Non-Goals

**Goals:**

- Make mask consumption consistent across compositing and provider input; no mask consumer may turn "no selection" into "whole image".
- Keep natural-language selection working in the budget profile without adding a paid provider.
- Ensure a successful `erase_selection` carries the user's removal intent to the provider and only edits the selected region.
- Make background removal visibly change the canvas and export while remaining non-destructive.
- Make the deadline and provider retry budget a checked invariant.
- Raise OCR text layers and decomposed backgrounds from "structurally correct" to "visually credible".

**Non-Goals:**

- Exact source-font identification. Font family uses a documented fallback; color and size are preserved.
- Generative background repair through a new paid provider. The budget profile stays on local CV.
- Frontend layout or interaction changes beyond localized error text.
- New provider protocols or a new segmentation model.

## Decisions

### 1. One alpha-mask reader shared by every consumer

Add a helper that normalizes any mask to an alpha `L` image at a target size, then use it in `DashScopeAdapter.inpaint` and any other compositor. The adapter must composite with `alpha`, never `convert("L")` on an RGBA mask.

*Alternative considered:* fix only the adapter. Rejected because the same alpha-mask assumption already appears in several places; a shared helper with tests prevents the next consumer from repeating the bug.

### 2. Empty selection fails before spending provider credits

The worker validates the resolved mask after loading it: if every alpha pixel is zero, raise a dedicated `SelectionEmptyError` mapped to `selection.empty`. The adapter also treats an empty alpha mask as "no change" defensively.

*Alternative considered:* let the provider reject it. Rejected because the provider is not the owner of selection semantics, and an empty selection should not cost an upstream call.

### 3. Point-only segmentation falls back to VLM grounding, not to empty output

`select_region_by_prompt` first calls the segmenter with the prompt. A point-only provider raises `PromptUnsupportedError` (a non-retryable, non-mock-fallback error). The tool then:

1. Calls the configured VLM (`vlm_model or planner_model` via the existing OpenAI-compatible client) with the source image and a strict prompt asking for one normalized bounding box as JSON.
2. Validates the box: finite numbers, `0 <= x0 < x1 <= 1`, `0 <= y0 < y1 <= 1`, minimum area.
3. Converts it to positive points for SAM: the box center plus an interior 3×3 grid, and four negative points just outside the box.
4. Calls the segmenter again with points and no prompt.

If the VLM returns no usable box, fail with `selection.grounding_failed` and include the original prompt. If the resulting mask is empty, fail with `selection.empty`.

*Alternatives considered:* a capability flag on every adapter (forces every provider to declare prompt support); calling fal (new credential and cost for budget). The exception path reuses the contract the spec already defines and keeps budget local.

### 4. `erase_selection` gains an optional prompt and the planner fills it

Add `prompt: str | None` to `EraseSelectionParams`; the tool schema is generated from Pydantic, so the LLM sees it automatically. The planner instruction tells the model to copy the user's target description into `erase_selection.prompt` (and to keep `replace_selection.prompt` required). The worker uses the step prompt verbatim; when absent it uses a neutral object-removal sentence. Remove `"seamless inpaint"` entirely.

*Alternative considered:* derive the prompt from the preceding `select_region_by_prompt` step at execution time. Rejected because plan steps should be self-describing and replayable, and `modified_steps` confirmation must remain coherent.

### 5. Background removal hides the source base in the same revision

Before calling the provider, reject a locked source layer with `layer.locked`. After the cutout is saved, set the source base layer `visible=false` and add the cutout layer in the same document commit. No layer is deleted; the original asset remains addressable.

*Alternative considered:* replace the base layer's asset in place. Rejected: it destroys the original layer identity and makes restore depend on revision history.

### 6. Deadline is derived from the provider retry budget

Add a configuration test that, for `erase_selection`, `replace_selection`, and `inpaint`, asserts:

```
deadline >= provider_timeout × (max_retries + 1) + backoff_sum + processing_headroom
```

Raise those deadlines from 300 s to 420 s for the budget DashScope provider (180 s × 2 + backoff + headroom). Keep the ARQ job timeout above the largest tool deadline.

*Alternative considered:* lower the DashScope timeout to 120 s. Rejected: real edits measured 65–144 s, so 120 s would cut off valid calls.

### 7. OCR style sampling and edge-aware background repair

For each OCR box, sample the source pixels and choose a text color by contrast against the box's dominant background; estimate `font_size` from box height (`box_height × 0.8`, clamped); keep the documented fallback font family. For decomposition, dilate the subject mask before repair, inpaint on a slightly downscaled copy for large footprints, upsample, and feather the seam. The subject cutout keeps its original alpha so the repair does not bleed into it.

*Alternative considered:* leave the default white Inter text. Rejected: the real-chain test showed a gold logo becoming plain white text, which fails the "editable text layer" promise.

### 8. Error codes and frontend text

Add `SELECTION_EMPTY` and `SELECTION_GROUNDING_FAILED` to `ErrorCode`, map the two worker exceptions, and add localized strings. The grounding error carries `prompt`; both carry the tool name.

## Risks / Trade-offs

- **VLM bounding boxes are imprecise** → validate numerically, use multiple interior points, and fail explicitly rather than commit a wrong selection; the manual point-selection path remains available.
- **SAM with many positive points may over-select** → keep the grid small and add negative points around the box; verify the mask is non-empty and, if it covers nearly the whole image, fail with `selection.empty`-style guidance rather than continue.
- **DashScope does not receive the mask** → the prompt now describes the target, and compositing is alpha-limited; visual quality still depends on the model. A provider-side mask API is a separate change.
- **Hiding the base changes existing user expectations** → only new tool runs change; existing revisions remain valid, and the user can toggle the base back.
- **Longer deadlines increase worker occupancy** → bounded by `WORKER_JOB_TIMEOUT_SECONDS` and the existing concurrency limits; no new concurrency is introduced.
- **Local background repair on large occlusions remains approximate** → the requirement is no black void or hard seam, not photorealism; document the limitation in `docs/real-provider-testing.md`.
- **Color sampling may pick a background pixel** → sample by contrast against the dominant box background and clamp to a valid hex color.

## Migration Plan

No database migration. The change is code plus configuration: update `TOOL_DEADLINE_SECONDS`, restart API and worker. Existing documents and plans remain valid; `prompt` is optional on `erase_selection`. Rollback is a code/config revert; documents that already hid a base layer remain valid because `visible` is part of the existing schema.

## Open Questions

None that change the specs or task breakdown. The fidelity of the local background repair on very large occlusions will be measured by the acceptance case and recorded in the real-provider testing document.
