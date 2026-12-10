# Technical Design: Version Tree Branching & SAM2 Mask Brush Refinement (P1b)

## 1. Database Migration (`0014_version_tree_branching.py`)

Additive migration `backend/alembic/versions/0014_version_tree_branching.py` with `revision = "0014_version_tree_branching"` and `down_revision = "0013_agent_qa_retry_loop"`:

- Alter `revisions` (`backend/app/models/revision.py`):
  - `branch_name: String(80)` (`NOT NULL`, `server_default="main"`)
  - `is_branch_root: Boolean` (`NOT NULL`, `server_default=sa.false()`)
  - Composite index `ix_revisions_session_branch` on `(session_id, branch_name)`.
- `parent_revision_id` and `uq_revisions_session_revision_number` (`0007_revision_unique_number.py`) remain intact.
- Add `REVISION_BRANCH_INVALID = "revision.branch_invalid"` to `backend/app/core/errors.py`.

## 2. Multi-Branch Revision Engine (`backend/app/services/revision_svc.py`)

### 2.1 Collision-Free `commit_revision`
- Inside the existing `EditSession` `SELECT ... FOR UPDATE` row lock, compute the next monotonic session revision number via:
  ```sql
  SELECT COALESCE(MAX(revision_number), -1) + 1
  FROM revisions
  WHERE session_id = :sid
  ```
- Never compute `current_revision.revision_number + 1`. This guarantees that editing after checking out a historical revision (e.g., checking out `#1` when `#4` exists) allocates `#5` instead of colliding with `#2` on `uq_revisions_session_revision_number`.
- Default `branch_name` inherits `current_revision.branch_name` (or `"main"` for Revision 0); explicit `branch_name`, `is_branch_root`, and `parent_revision_id_override` are supported for forking.

### 2.2 Multi-Branch Boundaries for `_effective_revision` & `revert_to_revision`
- **`_effective_revision(revision, by_number)`**: Follows `Reverted to revision #N` summaries only when the target exists in the session and stays within the same branch unless the revert explicitly targeted a cross-branch revision; cycle-guarded via `visited: set[uuid.UUID]`.
- **Implicit undo (`revert_to_revision` with neither `target_revision_id` nor `target_revision_number`)**:
  - Resolves `effective = _effective_revision(current, by_number)`.
  - Confines backward traversal to the active branch: if `effective.is_branch_root` is `True` or `effective.parent_revision_id is None` or parent has a different `branch_name`, raises `NoPriorRevisionError` instead of silently jumping across branches. Users cross `is_branch_root` explicitly via `checkout` or an explicit `target_revision_id`.
- **Explicit target revert (`target_revision_id` or `target_revision_number`)**:
  - Clones the target revision's `LayerDocument` as a new forward revision appended to the **currently active branch** (`branch_name = current.branch_name`, `is_branch_root = False`, `parent_revision_id = current.id`).

### 2.3 Branching API Endpoints (`backend/app/api/sessions.py`, `backend/app/schemas/session.py`)
- Extend `RevisionSummary` with `branch_name: str = "main"` and `is_branch_root: bool = False`.
- `POST /api/sessions/{session_id}/revisions/{revision_id}/branch`: accepts `ForkBranchRequest(branch_name: str, action_summary: str | None = None)`. Rejects blank/whitespace-only names with `422` (`revision.branch_invalid`). Clones target `LayerDocument`, creates a new revision (`parent_revision_id=revision_id`, `branch_name`, `is_branch_root=True`), updates `session.current_revision_id`, publishes `revision_updated` SSE, and returns `SessionDetailResponse`.
- `POST /api/sessions/{session_id}/revisions/{revision_id}/checkout`: locks `EditSession`, verifies ownership and optional optimistic `expected_revision_id`, sets `session.current_revision_id = revision_id`, publishes `revision_updated` SSE, and returns `SessionDetailResponse` without deleting any revisions.
- `GET /api/sessions/{session_id}/revisions/tree`: returns `RevisionTreeResponse(active_revision_id, active_branch, branches: list[BranchSummary], nodes: list[RevisionTreeNode])` with `children_ids`.

## 3. SAM2 + Brush Mask Refinement & Canvas Rendering Fixes

- **Unified Cached Asset URL**: Pass `baseMaskUrl = selection?.mask_asset_id ? \`/api/assets/${selection.mask_asset_id}\` : null` to `BrushMaskLayer` so the browser reuses its HTTP cache for the mask bitmap.
- **Defect Fix ① — Hide `CommittedSelectionOverlay` During Brush Refine**: In the canvas layer stack, when `activeTool === "brush"` and `baseMaskUrl` is present, suppress rendering of `CommittedSelectionOverlay`. Otherwise the static committed mask remains drawn beneath `BrushMaskLayer`, making `erase` strokes appear ineffective.
- **Defect Fix ② — Composite-Before-Invert in `BrushMaskLayer.tsx`**:
  - Maintain an offscreen `maskCanvas` sized to document dimensions.
  - Rasterization pipeline: (1) clear `maskCanvas`, (2) draw `baseMaskImage` if loaded, (3) apply `paint` strokes (`globalCompositeOperation = "source-over"`) and `erase` strokes (`"destination-out"`), (4) **only after** `baseMaskImage + strokes` are composited, if `inverted === true`, invert pixel alpha (`255 - alpha`) across the full offscreen canvas before presenting the tinted overlay and exporting PNG bytes.
- **Backend Endpoint (`backend/app/api/selection.py`)**:
  - `POST /api/sessions/{session_id}/selection/refine`: accepts multipart refined mask PNG + optional `base_mask_asset_id`, normalizes via `normalize_mask_bytes`, stores a new `Asset`, and pushes onto `SelectionService` history so `/selection/undo` restores the pre-refinement SAM2 mask.
- **Toolbar (`SelectionToolbar.tsx`)**: Show localized "SAM2 + Brush Refine" badge when `baseMaskUrl` is active; keep brush radius controlled via `ScrubberSlider` (no raw `<input type="range">`).

## 4. P0-Aligned Frontend Architecture (`Inspector.tsx`, `useEditorSelection.ts`, `useDocumentHistory.ts`)

- **`Inspector.tsx` (288px width) & P0 `useEditorSelection.ts`**:
  - Expand `InspectorTab` union from `"adjustments" | "layers" | "ai"` to `"adjustments" | "layers" | "ai" | "history"`.
  - Update P0 `frontend/src/pages/editor/hooks/useEditorSelection.ts` `inspectorTabRequest` type to `{ tab: "adjustments" | "layers" | "ai" | "history"; seq: number } | null`.
  - Design the 4-tab segmented bar to fit cleanly inside the 288px Inspector width without horizontal scroll or label clipping (compact EN/ZH labels + icons).
- **Local Undo Stack Reset (`useDocumentHistory.ts`)**:
  - Expose a `resetHistoryForBranchSwitch(nextDoc, nextRevisionId)` helper (or react to branch-switch revision transitions) invoked immediately after `/branch` or `/checkout` resolves, clearing local `undoStack` / `redoStack` so pressing Cmd/Ctrl+Z never replays mutations from a previous branch.
- **`VersionTreePanel.tsx` Accessibility & i18n**:
  - Semantic tree/list markup with `aria-current="true"` on the active revision node, full keyboard navigation (`ArrowUp`/`ArrowDown` between nodes, `Enter`/`Space` to checkout, accessible "Fork Branch" trigger), complete EN/ZH i18n keys, and unit tests.
