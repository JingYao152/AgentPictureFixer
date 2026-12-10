## 1. Selection persistence

- [x] 1.1 Add a Redis selection service with get, commit, undo, and redo keyed by session and revision; verify unit tests with a fake Redis client.
- [x] 1.2 Add a selection commit endpoint accepting a mask PNG; verify it creates an `Asset` and updates the Redis pointer.
- [x] 1.3 Add a selection read endpoint returning the active mask and history; verify revision binding and the empty-selection case.

## 2. Real segmentation

- [x] 2.1 Extend the `segment-point` payload with `points` while keeping `x` / `y` / `mode`; verify the backward-compatibility test.
- [x] 2.2 Route segmentation through the provider `segment` task; verify the real-provider call and the explicit error path when no provider is available.
- [x] 2.3 Normalize the returned mask to alpha PNG and persist it; verify dimensions, asset metadata, and no geometric placeholder.

## 3. Agent handoff

- [x] 3.1 Resolve the active selection when `mask_asset_id` is absent; verify worker and plan-dispatcher tests.
- [x] 3.2 Verify an explicit `mask_asset_id` takes precedence over the active selection.

## 4. Frontend brush selection

- [x] 4.1 Add `brush` to `CanvasTool` and brush size/mode to the viewport store; verify store tests.
- [x] 4.2 Mount `BrushMaskLayer` in `CanvasStage`; verify the overlay renders and pointer coordinates map through the canvas transform.
- [x] 4.3 Add the selection toolbar with Clear, Invert, Apply, Cancel, and undo/redo; verify interaction tests.
- [x] 4.4 Wire the selection commit and read APIs through TanStack Query; verify a refresh restores the active selection.
- [x] 4.5 Keep selection history independent of document history; verify an undo changes the selection but not the document.

## 5. Verification

- [x] 5.1 Run backend gates: `cd backend && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest -q`.
- [x] 5.2 Run frontend gates: `cd frontend && npx @biomejs/biome check src && pnpm typecheck && pnpm test`.
- [x] 5.3 Verify end to end that a painted selection is consumed by an Agent `inpaint` run without an explicit mask.

## Scenario → Test Mapping

### cloud-models-sam-and-export

| Scenario | Test |
| --- | --- |
| Point-click segmentation mask generation | `test_segmentation.py::test_segment_point_success` |
| Multi-point refinement | `test_segmentation.py::test_segment_point_forwards_all_refinement_points` |
| Point out-of-bounds rejection | `test_segmentation.py::test_segment_point_out_of_bounds` |
| Segmentation provider unavailable | `test_segmentation.py::test_segment_point_provider_unavailable` |
| Freehand brush mask painting | `BrushMaskLayer` mounted in `StudioEditorPage`; geometry covered by `selectionGeometry.test.ts` |
| Clear or invert mask selection | `SelectionToolbar.test.tsx::invokes clear and invert`, `BrushMaskLayer` mask canvas redraw |
| Brush tool is reachable | `Toolbox.tsx` brush entry; `useViewportStore.test.ts::activates the brush tool and erase mode` |
| Brush radius adjustment | `useViewportStore.test.ts::clamps the brush size to 1-100` |
| Selection survives refresh | `test_selection.py::test_selection_api_commit_read_undo_redo` (read endpoint), `useSelection` query on mount |
| Selection undo and redo | `test_selection.py::test_commit_undo_and_redo_move_the_pointer`, `SelectionToolbar.test.tsx` |
| Agent consumes the active selection | `test_worker.py::test_execute_tool_job_uses_active_selection_when_mask_absent` |
| Selection bound to a revision | `test_selection.py::test_selection_is_bound_to_the_current_revision` |

### canvas-and-webgl

| Scenario | Test |
| --- | --- |
| Activate brush tool | `useViewportStore.test.ts::activates the brush tool and erase mode` |
| Paint and erase | `BrushMaskLayer` mask canvas compositing (paint `source-over`, erase `destination-out`) |
| Selection does not mutate the document | Selection handlers never call `useDocumentHistory`; only the selection API/local strokes change |
| Undo a selection stroke | `SelectionToolbar.test.tsx::disables undo and redo when no history exists`, local stroke undo in `BrushMaskLayer` |
| Redo a selection stroke | Local redo stack in `BrushMaskLayer`; server redo via `useSelection` |
