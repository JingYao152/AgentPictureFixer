## 1. Transform and Compare

- [x] 1.1 Add `onTransformEnd` to the layer transformer: commit position, scale, and rotation to the document, reset the Konva node's transient scale, and record exactly one history entry; verify transform persistence, refresh, and undo tests.
- [x] 1.2 Add optional `original_document` (Revision 0) to the session detail response; verify the API returns it for an edited session and the SDK compiles after `pnpm gen:api`.
- [x] 1.3 Make Compare render the full Revision 0 document, including layers, geometry, text, crop, and color; verify hold/release leaves the current document and history unchanged.
- [x] 1.4 Add canvas tests for transform commit, Compare restore, and Compare release.

## 2. Canvas UX

- [x] 2.1 Add crop aspect-ratio presets (1:1, 4:5, 9:16, 16:9) and constrain rectangle math while preserving freeform; verify each preset applies the shown rectangle and cancelling leaves the document unchanged.
- [x] 2.2 Add `asset_metadata` (asset ID, blurhash, dimensions) for document-referenced assets to the session detail response and feed it to the canvas; verify the placeholder renders and cross-fades, and a missing blurhash degrades gracefully.
- [x] 2.3 Replace the empty workspace grid with an explanatory empty state and replace `alert`/`window.confirm` with in-app components; verify the workspace and session deletion flows.

## 3. Async semantics

- [x] 3.1 Resolve `aspect_ratio` to dimensions at the API boundary, persist them in the run, and pass them to the provider; verify 16:9 generation, candidate display, and selected canvas agree, and an unsupported ratio returns 422.
- [x] 3.2 Change decomposition to preserve unrelated text/object layers and use the provider's repaired background instead of punching a hole; verify text and extracted layers survive.
- [x] 3.3 Persist a `simulated` marker for mock-generated selections/layers and render it in the selection badge, plan card, and layer metadata; verify strict mode fails instead of committing mock output.
- [x] 3.4 Add tests for aspect ratio, decomposition preservation, background repair, and mock disclosure.

## 4. Registry, planner, and contracts

- [x] 4.1 Register `relight` and `upscale` as `ASYNC_WORKER` tools with validated schemas and update the registry documentation/count; verify both are dispatchable and the planner can select them.
- [x] 4.2 Honor `layer_id` in background removal, selection, and extraction, and `source_asset_id` in decomposition; verify each targets the named layer/asset.
- [x] 4.3 Remove `CreatePlanRequest.base_revision_id` and `ConfirmPlanRequest.modified_steps` from the schemas and generated SDK; verify no code path reads them and `pnpm gen:api` succeeds.
- [x] 4.4 Add an `ensure_layer_unlocked` guard to delete, reorder, visibility, and opacity mutations in both API and Agent paths; verify `layer.locked` is returned.
- [x] 4.5 Replace the keyword fallback's catch-all `generate_image` branch with a rule table and fail with `plan.instruction_unrecognized` when no rule matches; verify an unrecognized edit enqueues nothing.
- [x] 4.6 Persist and expose a plan failure reason across refreshes; verify the plan card displays the failing step and reason.
- [x] 4.7 Add stable error codes `plan.instruction_unrecognized`, `layer.locked`, and `task.mock_source_rejected` with params and frontend messages.

## 5. Plan and export UX

- [x] 5.1 Make the plan card dismissible for completed/failed/cancelled plans without calling cancel, and show cancel only for active plans; verify close, cancel, and terminal-state behavior.
- [x] 5.2 Pass export `quality` through to the encoder, keep the export surface open with an indeterminate progress state, and show failures without closing; verify JPEG quality and progress behavior.
- [x] 5.3 Fetch `/api/providers/capabilities` in the editor and show which tasks resolve to mock before execution; verify the indicator, the real-provider label, and graceful degradation on fetch failure.
- [x] 5.4 Add component tests for plan card dismissal, export progress, and capability disclosure.

## 6. Verification

- [x] 6.1 Add an end-to-end flow: create session, generate 16:9, select candidate, decompose, transform, compare, export; verify each observable outcome.
- [x] 6.2 Run `cd backend && uv run ruff check --fix . && uv run ruff format . && uv run pyright && uv run pytest` and `cd frontend && npx @biomejs/biome check --write src && pnpm typecheck`; verify all pass.
