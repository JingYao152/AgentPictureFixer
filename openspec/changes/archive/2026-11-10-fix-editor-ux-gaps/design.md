## Context

The editor already exposes the controls in question, but several are wired only at the visual layer: Konva nodes change without document mutation, Compare resets only color uniforms, `aspect_ratio` stops at `ToolRun.input_params`, and the plan card cannot be dismissed after completion. The session detail payload carries the current document but not Revision 0 or per-asset blurhash metadata, which blocks Compare and progressive rendering. See `proposal.md` for the full gap list.

## Goals / Non-Goals

**Goals:**
- Every visible control and declared parameter either works or is removed from the contract.
- Worker/plan results and mock provenance are trustworthy and visible.
- The listed UX gaps are closed without adding a new editing surface.

**Non-Goals:**
- Direct AI tool buttons in the Toolbox (separate change).
- Revision history browsing/restore.
- OCR text layers, batch processing, marketing generation, deployment.
- New provider integrations.

## Decisions

### 1. Transform commit uses the existing gesture/history path

`LayerTransformer` gets `onTransformEnd`: read the Konva node's absolute position, rotation, and scale; multiply node scale into the layer's stored `scale_x/scale_y`; write position and rotation; reset the node's transient scale to 1; commit exactly one history entry. Reuse the same commit function as layer drag so undo semantics stay uniform.

### 2. Compare renders Revision 0 supplied by the session payload

Add optional `original_document` to `SessionDetailResponse`, loaded from `revision_number = 0` once per session detail request. `useDocumentHistory` exposes it; Compare swaps the rendered document without mutating the working document or history. **Alternative:** a general revisions endpoint — larger scope, deferred to the revision-history change.

### 3. Aspect ratio is resolved once at the API boundary

Define the supported set (`1:1`, `4:3`, `3:4`, `16:9`, `9:16`, `4:5`, `5:4`). Convert to pixel dimensions at request time (long edge 1024, rounded to a provider-safe multiple), persist the resolved `width`/`height` into the run parameters, and let the worker consume those. Candidate assets and the selected canvas then share the same dimensions. An unknown ratio is a 422 validation error.

### 4. Decompose composes into the existing document

The worker no longer assigns `doc.layers = [background, subject]`. It removes/replaces only the source layer, appends the provider-returned subject and repaired background at the source layer's z-position, and preserves every unrelated text/object layer. If the provider returns only a subject cutout, the worker prefers the provider's repaired background; it never punches a transparent hole as the final background.

### 5. Relight and upscale are registered, not surfaced in the Toolbox

Add two `ToolSpec`s with validated schemas. The existing worker handlers become reachable through the Agent and `/execute-tool`; the planner binds them automatically. No new toolbar buttons, preserving the change's UI scope. Update the registry documentation/count from 23 to 25.

### 6. Contract lies are removed, not implemented

- Honor `layer_id` in background removal, region selection, and extraction; honor `source_asset_id` in decomposition.
- Remove `CreatePlanRequest.base_revision_id` (execution always uses the session's current revision; the planner context is built internally) and `ConfirmPlanRequest.modified_steps` (there is no plan-edit UI). Both are **BREAKING** schema removals; regenerate the SDK.
- Add a single `ensure_layer_unlocked` guard used by delete, reorder, visibility, and opacity paths.

### 7. Planner fallback fails closed

Replace the "everything else becomes `generate_image`" branch with a rule table. A recognized instruction produces its rule-based step; an unrecognized instruction raises `plan.instruction_unrecognized` and enqueues nothing. The LLM planner remains primary; this only changes the failure path.

### 8. Mock provenance is persisted and rendered

`result_data` already carries `source`/`fallback_reason`; selection commits and layer metadata additionally store a `simulated` marker. The plan card, selection badge, and candidate surface read it. The capability report is fetched once by the editor and shown before execution. Strict/real-only mode fails the task instead of committing mock output.

### 9. Remaining UI fixes are local

- Plan card: a dismiss control clears terminal plans locally; cancel is rendered only for active states; failure text comes from the persisted plan reason.
- Export: pass `quality` through, keep the modal open with an indeterminate progress state, surface errors, and do not close on click.
- Crop: add a ratio state to the overlay and constrain rectangle math; freeform remains.
- Blurhash: include `asset_metadata` (id, blurhash, dimensions) in the session detail response; remove the hardcoded empty map and feed the renderer.
- Empty states and dialogs: new in-app components replace `alert`/`window.confirm`.

## Risks / Trade-offs

- [Scale multiplication can drift across repeated transforms] → Reset the Konva node's scale after committing and always render from document values.
- [Revision 0 query adds latency to session detail] → One indexed lookup per load; cacheable later.
- [Removing plan fields breaks clients] → Regenerate the SDK in the same change; old clients receive 422 only if they send removed fields (Pydantic ignores extras by default, so verify behavior).
- [Provider dimension constraints vary] → Round to a safe multiple and clamp to the provider's supported range.
- [Decompose ordering may surprise users] → Document layer insertion at the source layer's position; tests assert unrelated layers survive.

## Migration Plan

1. Backend schema changes (added session fields, removed plan fields, new tool specs) and `pnpm gen:api`.
2. Frontend consumes the new fields and removes the ignored ones.
3. No database migration required; no data rewrite.
4. Rollback: revert backend and SDK together. Removed plan fields are additive-compatible for Pydantic if extras are ignored, but verify before release.

## Open Questions

无。
