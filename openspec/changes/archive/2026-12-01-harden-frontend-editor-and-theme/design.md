# Technical Design: Harden Frontend Editor, Version Tree, and Semantic Tokens

## 1. Branch Switch Dirty Guard & Superseded PATCH Cancellation
- In `useDocumentHistory.ts`:
  - Track a monotonic `branchEpochRef` incremented inside `resetHistoryForBranchSwitch`.
  - Capture `epoch = branchEpochRef.current` before dispatching `PATCH /api/sessions/{id}`; if `epoch !== branchEpochRef.current` when the promise settles (including HTTP 409), discard the result/error silently instead of surfacing a stale save conflict.
- In `StudioEditorPage.tsx` / `VersionTreePanel.tsx`:
  - Before invoking checkout or fork while `history.isDirty || history.isPersisting`, either await a flush (`history.flushNow()`) or require user confirmation so local edits are never silently lost.
- In `useEditorDocumentActions.ts:288-291`:
  - Add `void queryCache.invalidateQueries({ queryKey: ["revision-tree", sessionId] });` alongside `["revisions", sessionId]` inside `applyCandidate`.

## 2. Hook Decomposition (`≤ 380` lines) & Contract-First Export Types
- Extract pure helper modules under `frontend/src/pages/editor/helpers/`:
  - `exportDownload.ts`: typed `SingleExportRequest` / `BatchExportRequest` payload builders + blob download trigger (reduces `useEditorDocumentActions.ts` well below 380 lines).
  - `splitCompareGeometry.ts`: clip-rect / image-load helpers (reduces `useSplitCompare.ts` below 380 lines).
  - `agentSseEvents.ts`: SSE payload normalization helpers (reduces `useEditorAgentSession.ts` below 380 lines).
- Import `SingleExportRequest` and `BatchExportRequest` from `src/api/generated/types.gen.ts` instead of `Record<string, unknown>`.

## 3. Complete Semantic Token Alignment & StatusPill Consistency
- Replace hardcoded classes:
  - `PlanReviewCard.tsx:219,395`, `ReactTraceList.tsx:27`: `bg-[var(--color-success-surface)] text-[var(--color-success-text)]`.
  - `CandidateDrawer.tsx:151`, `MarketingTemplateModal.tsx:80-109`, `MarketingTemplatesSection.tsx:135-177`: `--color-backdrop`, `--color-surface-elevated`, `--color-danger-surface`/`--color-danger-text`, `--color-text-on-accent`.
  - `WorkspacePage.tsx:356`: `border-t-[var(--color-text-on-accent)]`.
  - `Inspector.tsx:665,670,675`: `py-0.2` -> `py-0.5`.
- Align `StatusPill.tsx:15-21` with `.stitch/DESIGN.md:72` (add `border border-[var(--color-*-border)]` or update `DESIGN.md` if borderless pills are intentional — prefer implementing subtle 1px semantic borders to match `DESIGN.md`).

## 4. `BrushMaskLayer` Animation & Pointer Cleanup
- Gate `Konva.Animation` on `enabled && strokes.some((s) => s.tool === "brush")` (eraser-only strokes render no `.marching-ants` `<Line>`).
- While `isDrawing.current` is true, register `window` `mouseup` and `touchend` listeners (cleaned up on pointer end and unmount) that invoke the same stroke-completion handler so releasing outside the Konva stage never leaves drawing stuck.

## 5. i18n, a11y, and Missing Regression Tests
- `UsageDailyChart.tsx:80`: replace hardcoded `"runs"` in `<title>` with localized `t("usage.runsCount", { count: point.runs })` in `en.json` and `zh.json`.
- `BatchPipelineConfigSection.tsx:196-203`: add localized `aria-label={t("batch.removeStep")}` to the step delete button.
- Add unit tests:
  - `backend/tests/test_revision_branching.py`: control characters, `"main"` fork rejection, duplicate branch name rejection.
  - `frontend/src/features/canvas/__tests__/BrushMaskLayer.test.tsx`: animation gating (brush vs eraser-only), `stage.scaleX()` tap threshold, draft reset on disable, outside-stage pointer-up cleanup.
  - `frontend/src/pages/editor/hooks/__tests__/useEditorAgentSession.test.ts`: `AbortController` abort on re-run, unmount, and `sessionId` change.
  - `frontend/src/features/agent-bar/__tests__/PlanReviewCard.test.tsx`: non-interactive `<span>` fallback when `onSelectRevision` is omitted.
