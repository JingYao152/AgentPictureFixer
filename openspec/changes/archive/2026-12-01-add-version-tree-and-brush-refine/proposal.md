# Change Proposal: Version Tree Branching & SAM2 Mask Brush Refinement (`add-version-tree-and-brush-refine`)

## Why

Although `revisions.parent_revision_id` already exists in PostgreSQL, `commit_revision` currently increments from `current_revision.revision_number + 1` (which would collide with `uq_revisions_session_revision_number` after checking out a historical revision), `revert_to_revision` / `_effective_revision` only reason over linear history, and the editor has no branch-forking or version-tree UI. Simultaneously, SAM2 point-click selection and freehand brush painting remain disconnected: `BrushMaskLayer` starts blank instead of loading the committed SAM2 mask, `CommittedSelectionOverlay` stays visible underneath during erasing, and inverted masks do not invert the composited `baseMaskImage + strokes` bitmap.

## What Changes

1. **Revision Tree Branching & Safe Multi-Branch Commits (`version-tree-branching`)**
   - Add Alembic migration `0014_version_tree_branching.py` (`down_revision = "0013_agent_qa_retry_loop"`) adding `branch_name` (default `"main"`), `is_branch_root` (default `false`), and `ix_revisions_session_branch` on `revisions`.
   - Fix `commit_revision` in `backend/app/services/revision_svc.py` to allocate `revision_number` via `SELECT COALESCE(MAX(revision_number), -1) + 1 FROM revisions WHERE session_id = :sid` inside the `EditSession` `FOR UPDATE` row lock, eliminating `uq_revisions_session_revision_number` 500 collisions after `checkout`.
   - Define explicit multi-branch boundaries for `revert_to_revision` and `_effective_revision` (confining implicit undo to the active branch up to `is_branch_root` and handling explicit target reverts cleanly).
   - Expose `POST /api/sessions/{session_id}/revisions/{revision_id}/branch`, `POST /api/sessions/{session_id}/revisions/{revision_id}/checkout`, and `GET /api/sessions/{session_id}/revisions/tree`.
2. **SAM2 + Brush Mask Refinement (`cloud-models-sam-and-export`)**
   - Load the committed SAM2 mask via cache-friendly `/api/assets/${mask_asset_id}` into `BrushMaskLayer.tsx`.
   - Fix two canvas rendering defects: hide `CommittedSelectionOverlay` while `activeTool === "brush"` and `baseMaskUrl` is present (so erasing is immediately visible), and composite `baseMaskImage + strokes` onto the offscreen canvas before applying alpha inversion when `inverted === true`.
   - Add `POST /api/sessions/{session_id}/selection/refine` integrated with `SelectionService` undo/redo and `ScrubberSlider` brush sizing in `SelectionToolbar.tsx`.
3. **P0-Aligned Editor Inspector & History Stack (`studio-layout`, `version-tree-branching`)**
   - Extend `Inspector.tsx` with a 4th `"history"` tab (verified at 288px width) and extend P0 `useEditorSelection.ts`'s `inspectorTabRequest` union type to include `"history"`.
   - Reset the local undo/redo stack in `useDocumentHistory.ts` whenever `/branch` or `/checkout` switches branches to prevent cross-branch accidental undo.
   - Build `VersionTreePanel.tsx` with keyboard navigation, `aria-current`, EN/ZH i18n, and unit tests.

## Capabilities

### New Capabilities
- `version-tree-branching`: Fork named branches from historical revisions, query the revision DAG, checkout branches without data loss, and navigate the tree in `VersionTreePanel`.

### Modified Capabilities
- `cloud-models-sam-and-export`: SAM2-to-brush base-mask loading (`/api/assets/${mask_asset_id}`), overlay hiding during brush erase, offscreen composite-before-invert rendering, and `POST /api/sessions/{session_id}/selection/refine`.
- `studio-layout`: Add 4th `"history"` tab to the 288px `Inspector.tsx` and extend P0 `useEditorSelection` `inspectorTabRequest` union type.

## Impact

- **Database**: Additive migration `0014_version_tree_branching.py` (`down_revision = "0013_agent_qa_retry_loop"`).
- **Backend**: `backend/app/models/revision.py`, `backend/app/services/revision_svc.py`, `backend/app/api/sessions.py`, `backend/app/api/selection.py`, `backend/app/schemas/session.py`, `backend/app/core/errors.py`.
- **Frontend & SDK**: Regenerated SDK, `Inspector.tsx`, `VersionTreePanel.tsx`, `useEditorSelection.ts`, `useDocumentHistory.ts`, `BrushMaskLayer.tsx`, `SelectionToolbar.tsx`, canvas overlay wiring, EN/ZH i18n, and unit tests.
