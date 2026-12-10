## Context

See `proposal.md` for motivation and `docs/testing/web-trial-report.md` for the evidence. After `add-agent-execution-modes` landed on `main`, `agent/mode_router.py` and `agent_svc._run_clarify_turn` already handle `auto`-mode clarification, while explicit `mode="plan"`/`"react"` bypasses automatic routing. However, `mode_router.py` still lacks measurable-target precedence for prompts like "帮我优化一下背景，换成海边", out-of-domain exclusions, several aesthetic markers, and `meta.clarification`/`meta.options` fields, and `planner.py` section 2 still lacks concrete examples for explicit `plan` turns. Meanwhile, the worker's `_run_upscale` uses `_get_base_image_bytes`, doubles the canvas, and appends a new default `LayerNode`; it does not copy the source layer's adjustments, opacity, transform, or the other layers' geometry. The 16-bit export defect was already fixed in `render_svc._to_rgb_alpha` during triage; this change records the contract and regression coverage.

## Goals / Non-Goals

**Goals:**

- Guarantee that vague aesthetic instructions ask for clarification and create no plan, tool run, or revision.
- Make `upscale` preserve tone and composition across single-layer, multi-layer, and text documents, and fail cleanly without a raster source.
- Keep the 16-bit export fix covered by spec and tests without changing 8-bit behavior.
- Add regression tests and eval cases that reproduce the exact trial failures.

**Non-Goals:**

- Adding a mode selector or ReAct loop; that is planned separately in `add-agent-execution-modes`.
- Changing the planner's tool set, ToolSpec parameters, or plan confirmation semantics.
- Upscaling every layer's asset to true high resolution; non-target layers scale at render time.
- Adding a new database column, migration, provider, or frontend layout.
- Making Mock output look like real provider output; provenance must remain honest.

## Decisions

### D1. Put a deterministic ambiguity guard in `ambiguity.py` reused by `mode_router.py`, and tighten the planner prompt

`agent/ambiguity.py` detects an aesthetic marker plus no measurable target and no out-of-domain marker. `agent/mode_router.py` delegates ambiguous-aesthetic detection and deterministic fallback copy to `ambiguity.py` under `mode="auto"`, so `agent_svc.create_turn` routes vague aesthetic prompts to `_run_clarify_turn` without invoking `plan_graph`, while explicit `mode="plan"`/`"react"` continues to bypass automatic routing per `agent-execution-modes`. The planner system prompt also gets a concrete rule and examples so explicit `plan` turns and edge cases clarify instead of inventing parameters.

- Why: the live failure proves prompt-only guidance is not sufficient, and reusing `ambiguity.py` inside `mode_router.py` avoids duplicate regex lists while preserving explicit mode overrides.
- Alternatives: prompt-only (rejected: already failed in practice), bypassing `mode_router.py` for all modes (rejected: breaks `agent-execution-modes` explicit override contract), blocking every instruction containing “好看” (too broad).

### D2. Clarification replies are localized, option-bearing, and persisted via `_run_clarify_turn`

The guard chooses Chinese or English from CJK characters in the prompt and returns a short question with up to three concrete options (brightness/color, composition/crop, size/resolution). `_run_clarify_turn` persists `plan_id=None` and `meta={"mode": "reply", "clarification": True, "options": [...], "suggestions": [...], "agent_mode": ..., "resolved_mode": "clarify", "iterations": 0, "stop_reason": "clarification"}` so both existing `AgentBar` suggestion chips and the clarification contract work seamlessly after refresh.

- Why: the existing assistant-message rendering already supports text; no frontend change is needed. Persisted options make the behavior observable after refresh.
- Alternatives: a new clarification message role/table (overkill), a plan card with no steps (misleading).

### D3. Upscale replaces the resolved layer asset in place instead of appending a duplicate

`_run_upscale` resolves the explicit `layer_id` or active raster layer via the existing layer resolver. It calls the provider on that layer's asset, saves the new asset, replaces the source layer's `asset_id`, and keeps the layer id, name, role, z-index, visibility, opacity, and color adjustments. The previous revision keeps the old asset and document, so the operation remains reversible.

- Why: the trial's new "Upscaled Layer" covered the composition with default adjustments and left the old layer at the wrong scale. Replacing preserves stacking and identity.
- Alternatives: append a new layer and hide the old one (leaves confusing history and stacking), upscale the flattened composite and replace all layers (loses per-layer editability).

### D4. Missing raster source is an error, not a generated image

If no raster layer with an asset can be resolved, the run raises a stable `ValueError` message (mapped by the existing worker failure path) and creates no revision. It must not call `_get_base_image_bytes`'s generation fallback.

- Why: generating a new image during an explicit upscale is a surprising, paid side effect and hides the user's real input problem.
- Alternatives: synthesize a base image (current accidental behavior), silently no-op (reports success without work).

### D5. Scale the whole document geometry, not just the target asset

Canvas dimensions multiply by `scale`. For the target layer, `x`, `y`, and any crop rectangle multiply by `scale`; `scale_x`, `scale_y`, rotation, flips, opacity, and adjustments stay. For every other raster layer, `x`, `y`, `scale_x`, and `scale_y` multiply by `scale`; for text layers, `x`, `y`, and `font_size` multiply by `scale` while `scale_x` and `scale_y` stay unchanged (because both Konva and `render_svc` apply `scale_x`/`scale_y` on top of `font_size`); crop and asset stay because the asset is unchanged. Z-order, names, visibility, and adjustments stay.

- Why: replacing only the target layer while leaving other layers at old coordinates shrinks their relative size in the doubled canvas; text would become half-size.
- Alternatives: scale only the target layer (breaks multi-layer composition), resample every layer through a provider (expensive and unnecessary for this fix).

### D6. Record bit-depth-safe export as a contract and extend regression coverage

Keep `render_svc._channel_max`, which maps `uchar` → 255, `ushort` → 65535, `uint` → 4294967295, and `float`/`double` → 1, and applies the same divisor to RGB and alpha. Add a 16-bit alpha case and confirm the existing 8-bit fidelity tests remain unchanged. No renderer behavior change is planned unless the new tests expose a gap.

- Why: the fix exists but is not yet in the main spec; a future renderer refactor could regress it.
- Alternatives: leave it as an uncommitted triage fix (no protection), rewrite the renderer around a new color pipeline (out of scope).

### D7. Test at the same boundaries where the failures occurred

- Unit: ambiguity marker/target matrix, CJK/English replies, no-target vs measurable-target prompts.
- API/service: a turn with a vague prompt creates two messages and no plan/tool run/revision; a measurable prompt still plans.
- Worker: upscale a single adjusted layer, a multi-layer document with an overlay and text, an explicit non-active layer, and a document with no raster source.
- Renderer: 16-bit midtone and alpha, plus the existing 8-bit no-op case.
- Eval: add the vague aesthetic prompt to `cases.json` as a reply case and an upscale-intent case that asserts the tool choice.
- Manual: repeat the exact browser steps from `docs/testing/web-trial-report.md` and confirm Verify no longer reports brightness/composition loss.

### D8. Keep error and provenance semantics unchanged

The worker continues to map `ValueError` to the existing task-execution failure path; the run result still records `source`, `fallback_reason`, and `cost`. A Mock upscale is still reported as Mock; the fix only removes unintended appearance changes.

- Why: no new error taxonomy or provider contract is needed, and the UI already displays provenance/verify status.
- Alternatives: add a dedicated `upscale.source_missing` code (possible follow-up if the UI needs to distinguish this case).

## Risks / Trade-offs

- **Ambiguity false positives** → conservative markers, an explicit measurable-target allowlist, out-of-domain exclusion, and tests for "调亮一点", "优化背景", and English variants.
- **Ambiguity false negatives** → planner prompt rule plus eval; the guard is a safety net, not the only defense.
- **Replacing the layer asset changes layer identity** → keep the same layer id/name and preserve the previous revision; test undo/revert and refresh.
- **Multi-layer non-target resolution stays low** → document the trade-off; a future "upscale all layers" tool can use the same geometry helper. The current fix preserves composition, which is the reported defect.
- **Text scaling and rounding** → scale font size with integer rounding and test a text-bearing document; accept sub-pixel differences.
- **Crop/rotation edge cases** → multiply crop coordinates for the replaced asset only; test a cropped target layer.
- **16-bit alpha** → add the dedicated alpha test; normalization uses the same divisor for RGB and alpha.
- **Mock verify still reports mock provenance** → expected; the test asserts appearance is preserved and only the mock nature remains as a user-action reason.

## Migration Plan

1. Deploy the backend with the ambiguity guard, planner prompt update, upscale geometry helper, and added tests. No database migration.
2. Regenerate the OpenAPI SDK only if a schema/error code changes; the expected implementation keeps the public turn schema unchanged.
3. Re-run the browser trial: vague aesthetic prompt, explicit brightness prompt, upscale on an adjusted single layer, multi-layer composition, refresh, export.
4. Rollback: revert the backend release. No data migration to reverse; existing revisions remain valid because upscale now replaces the active layer asset and keeps the prior revision.

## Open Questions

- Whether a dedicated `upscale.source_missing` error code is worth adding for UI copy; the current stable message and generic task failure are sufficient for this fix, and a code can be added later without changing the spec.
- Whether to expose clarification options as clickable chips; the persisted meta supports it later, but the current assistant text is enough for this change.
