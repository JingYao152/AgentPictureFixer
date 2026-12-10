## Context

`StudioCanvasWorkspace.tsx` passes `activeTask` (`ToolRunEvent | null`) and `isAiProcessing` to `CanvasStage.tsx`. `useSplitCompare.ts` already owns:
- `revisionsQuery` (`["revisions", sessionId]` → `RevisionSummary[]`, where each item includes `id`, `revision_number`, and `parent_revision_id?: string | null`);
- `getSessionRevisionApiSessionsSessionIdRevisionsRevisionIdGet` (`["revision", sessionId, revisionId]` → `RevisionDetailResponse` containing `{ revision, document, asset_metadata }`, cached with `staleTime: Infinity`);
- `handleRevertRevision(revisionId)` calling `revertSessionRevisionApiSessionsSessionIdRevisionsRevisionIdRevertPost` (non-destructive server revert + `resetHistoryForBranchSwitch`);
- `buildParentAssetUrlMap` / `buildAssetMetadataMap` in `frontend/src/pages/editor/helpers/splitCompareGeometry.ts`.

## Decisions

### 1. Canvas AI Processing HUD (`CanvasStage.tsx` + `StudioCanvasWorkspace.tsx`)
- **Props**: Extend `CanvasStageProps` with `aiProcessingMeta?: { toolName: string; status: "queued" | "running"; progress?: number | null; scope?: "canvas" | "selection" | "layer" } | null`.
- **Visual design**:
  - Keep existing `<output data-testid="canvas-ai-shimmer">` bounded strictly to the artboard with `pointer-events-none`.
  - Render a compact floating Apple HIG glass HUD pill (`data-testid="canvas-ai-status-hud"`, `pointer-events-none`, `role="status"`, `aria-live="polite"`) centered near the top of the artboard and clamped inside the visible stage container so it stays readable when zoomed/panned.
  - Display localized tool name, live percentage (`Math.round(progress)%` or localized "Queued"), and optional scope chip (`selection` / `layer`).
  - Under `@media (prefers-reduced-motion: reduce)`, suppress shimmer sweep and spinner rotation while keeping a subtle static border glow and status pill.

### 2. Pure-Frontend Turn Revision Resolution (`turnRevisionHelpers.ts`)
- Pass `revisions={splitCompare.revisions}` from `StudioEditorPage.tsx` into `StudioBottomDock` / `AgentBar` (already loaded by `useSplitCompare`).
- Given an assistant `AgentMessage`, optional `linkedPlan`, and `revisions: RevisionSummary[]`:
  - **ReAct turn**: Collect `revision_id` entries from `extractReactTrace(msg.meta)` in order; `firstRevId = traceRevs[0]`, `afterRevisionId = traceRevs[traceRevs.length - 1]`.
  - **Plan turn**: When `linkedPlan` has completed steps with non-null `revision_id`, collect them in step order; `firstRevId = stepRevs[0]`, `afterRevisionId = stepRevs[stepRevs.length - 1]`.
  - **Single async tool turn**: Use the completed task's resulting `revision_id` as both `firstRevId` and `afterRevisionId`.
  - **Baseline resolution**: Look up `firstRevId` in `revisions` to get `beforeRevisionId = rev.parent_revision_id ?? null`. If `beforeRevisionId` is missing or equals `afterRevisionId`, omit the Hold-to-Compare / Revert actions cleanly.
- **Safe revert flush**: In `StudioEditorPage.tsx`, wrap `onRevertRevision` with `await handleBeforeBranchSwitch()` before invoking `splitCompare.handleRevertRevision(beforeRevisionId)` so pending local edits flush first and never race with the revert POST.
- **Disablement guard**: Disable `Revert Before Turn` while `isSubmittingTurn`, `activeTask` is `queued`/`running`, `splitCompare.isReverting`, or `currentRevisionId === beforeRevisionId`.

### 3. Transient Revision Hold-to-Compare (`StudioEditorPage.tsx`)
- Add `comparePreviewRevisionId: string | null` state alongside existing `isComparing` (Revision 0 compare):
  - Reuse the immutable React Query key `["revision", sessionId, revisionId]` (`getSessionRevisionApiSessionsSessionIdRevisionsRevisionIdGet`, `staleTime: Infinity`) and prefetch `beforeRevisionId` on hover/focus of the Hold-to-Compare button (and on turn completion for the latest turn) so hold-preview renders immediately.
  - Reuse `buildParentAssetUrlMap` and `buildAssetMetadataMap` from `splitCompareGeometry.ts` to render the historical revision's layers and masks accurately on `CanvasStage`.
  - **Precedence & mutual exclusion**: While `comparePreviewRevisionId` is active, it takes precedence over Revision 0 `isComparing`; while `isSplitView` is open, Hold-to-Compare is disabled so two compare modes never conflict.
  - Release immediately on `onPointerUp`, `onPointerLeave`, `onPointerCancel`, `onKeyUp`, or `window` `blur`, without mutating `useDocumentHistory` or issuing `PATCH /document`.

### 4. Collapsed-Drawer Post-AI Quick Action Pill (`PostAiResultPill.tsx`)
- When a mutating AI turn/task completes while `effectiveDrawerExpanded === false` and a valid `(beforeRevisionId, afterRevisionId)` exists:
  - Render a compact dismissible Apple HIG glass pill in `StudioBottomDock.tsx` above `AgentBar` with **Hold to Compare**, **Split**, **Revert**, and **Dismiss (`×`)**.
  - Clear automatically on a new local edit, new AI submission, branch/revision switch, or Dismiss click; never auto-dismiss while holding Compare.

## Risks / Trade-offs

- **Revisions list freshness**: After an AI turn completes, `useSplitCompare.invalidateRevisions()` already refreshes `["revisions", sessionId]`; until the newly created revision appears in `revisions`, `beforeRevisionId` gracefully resolves as `null` and buttons appear as soon as the query resolves.
- **Non-destructive revert**: `revertSessionRevisionApiSessionsSessionIdRevisionsRevisionIdRevertPost` creates a new revert revision preserving prior history, so users can always undo or switch branches in the History panel.
