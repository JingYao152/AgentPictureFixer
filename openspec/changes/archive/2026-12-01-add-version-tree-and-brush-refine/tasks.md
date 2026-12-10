# Implementation Tasks: Version Tree Branching & SAM2 Mask Brush Refinement (P1b)

## Phase 1: Database Migration & Multi-Branch Revision Service

- [x] **1.1 Update `Revision` model and author Alembic migration `0014_version_tree_branching.py`**
  - Add `branch_name` and `is_branch_root` to `backend/app/models/revision.py` and `REVISION_BRANCH_INVALID` to `backend/app/core/errors.py`.
  - Create `backend/alembic/versions/0014_version_tree_branching.py` (`down_revision = "0013_agent_qa_retry_loop"`) with `ix_revisions_session_branch` and clean `downgrade()`.
  - Verify: `cd backend && uv run alembic upgrade head && uv run alembic downgrade -1 && uv run alembic upgrade head`

- [x] **1.2 Fix `commit_revision` numbering and multi-branch `revert_to_revision` / `_effective_revision`**
  - Update `commit_revision` in `backend/app/services/revision_svc.py` to compute `SELECT COALESCE(MAX(revision_number), -1) + 1 FROM revisions WHERE session_id = :sid` inside the `EditSession` `FOR UPDATE` lock.
  - Define branch-scoped implicit undo boundaries (`is_branch_root` stop) and explicit target revert behavior in `revert_to_revision` and `_effective_revision`.
  - Add `fork_revision_branch`, `checkout_revision`, and `get_revision_tree` in `revision_svc.py`.
  - Verify: `cd backend && uv run pytest tests/test_revision_branching.py tests/test_revisions.py -v`

- [x] **1.3 Expose branching & selection-refine APIs and sync OpenAPI SDK**
  - Add `POST /revisions/{revision_id}/branch`, `POST /revisions/{revision_id}/checkout`, and `GET /revisions/tree` in `backend/app/api/sessions.py` and extend `RevisionSummary` in `backend/app/schemas/session.py`.
  - Add `POST /api/sessions/{session_id}/selection/refine` in `backend/app/api/selection.py` integrated with `SelectionService` undo/redo.
  - Regenerate `backend/openapi.json` and `frontend/src/api/generated/` (`just gen-api` / `npm run gen:api`).
  - Verify: `cd backend && uv run pytest tests/test_revision_branching.py tests/test_selection.py -v && just gen-api`

## Phase 2: SAM2 + Brush Canvas Fixes & P0-Aligned Frontend UI

- [x] **2.1 Fix SAM2 + Brush rendering in `BrushMaskLayer.tsx`, canvas overlay & `SelectionToolbar.tsx`**
  - Load base SAM2 mask via `/api/assets/${mask_asset_id}` in `BrushMaskLayer.tsx`.
  - Hide `CommittedSelectionOverlay` whenever `activeTool === "brush"` and `baseMaskUrl` is present.
  - When `inverted === true`, composite `baseMaskImage + strokes` onto the offscreen canvas before inverting alpha.
  - Wire `POST /selection/refine` in `useSelection.ts` and show refinement indicator + `ScrubberSlider` brush size in `SelectionToolbar.tsx`.
  - Verify: `cd frontend && npm run test -- src/features/canvas/`

- [x] **2.2 Build `VersionTreePanel.tsx`, add 4th Inspector `"history"` tab & align P0 hooks**
  - Extend `Inspector.tsx` with the 4th `"history"` tab verified at 288px width without overflow, and update P0 `frontend/src/pages/editor/hooks/useEditorSelection.ts` `inspectorTabRequest` union to include `"history"`.
  - Update `useDocumentHistory.ts` to reset local undo/redo stacks upon `/branch` or `/checkout` branch switches.
  - Implement `VersionTreePanel.tsx` with keyboard navigation, `aria-current="true"`, EN/ZH i18n, and unit tests (`VersionTreePanel.test.tsx`, `useDocumentHistory.test.ts`).
  - Verify: `cd frontend && npm run lint && npm run typecheck && npm run test -- src/features/inspector/ src/pages/editor/`
