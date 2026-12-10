## 1. Canvas AI Processing HUD

- [x] 1.1 Extend `CanvasStageProps` in `CanvasStage.tsx` with `aiProcessingMeta` and render a viewport-clamped, non-interactive (`pointer-events-none`, `role="status"`, `aria-live="polite"`) Apple HIG glass HUD pill (`data-testid="canvas-ai-status-hud"`) displaying localized tool name, live progress percentage / queued state, and scope badge (`canvas` / `selection` / `layer`).
- [x] 1.2 Ensure `ai-shimmer-overlay` and HUD spinner honor `@media (prefers-reduced-motion: reduce)` in CSS.
- [x] 1.3 Wire `activeTask` metadata and active selection/layer scope from `StudioCanvasWorkspace.tsx` into `CanvasStage`.
- [x] 1.4 Add unit tests in `CanvasStage.test.tsx` verifying HUD rendering for `queued` and `running` tasks, viewport clamping, and non-blocking pointer behavior.

## 2. Pure-Frontend Turn Revision Resolution & Transient Hold-to-Compare

- [x] 2.1 Create `frontend/src/pages/editor/helpers/turnRevisionHelpers.ts` to derive `{ beforeRevisionId, afterRevisionId }` for ReAct turns, completed Plan turns, and single async runs from `RevisionSummary[]` (`splitCompare.revisions`) `parent_revision_id` links.
- [x] 2.2 Add transient `comparePreviewRevisionId` support in `StudioEditorPage.tsx` using `getSessionRevisionApiSessionsSessionIdRevisionsRevisionIdGet` (`["revision", sessionId, revisionId]`), `buildParentAssetUrlMap` / `buildAssetMetadataMap`, hover/completion prefetch, `isSplitView` mutual exclusion, and `window` `blur` release guard.
- [x] 2.3 Wrap `onRevertRevision` in `StudioEditorPage.tsx` with `await handleBeforeBranchSwitch()` before calling `splitCompare.handleRevertRevision` so pending local edits flush cleanly before revert.
- [x] 2.4 Add unit tests in `frontend/src/pages/editor/helpers/__tests__/turnRevisionHelpers.test.ts` covering ReAct multi-step turns, Plan turns, missing parent revision, and single-revision edge cases.

## 3. Turn Result Action Bar & Collapsed-Drawer Completion Pill

- [x] 3.1 Pass `revisions={splitCompare.revisions}` into `StudioBottomDock` / `AgentBar` and render a compact Turn Result Action Bar (`Hold to Compare`, `Split Compare`, `Revert Before Turn`) on completed mutating assistant turns in `AgentBar.tsx`, disabled during active AI execution, reverting, or when already at `beforeRevisionId`.
- [x] 3.2 Create `frontend/src/pages/editor/components/PostAiResultPill.tsx` and mount it in `StudioBottomDock.tsx` when a mutating AI edit finishes while the Agent drawer is collapsed, clearing on new edit/turn/branch switch/dismiss.
- [x] 3.3 Add `en.json` and `zh-CN.json` translations for HUD labels, turn action buttons, comparing badge, and post-AI pill copy.
- [x] 3.4 Add component tests for `AgentBar` turn actions (`Hold to Compare` press/release, `Revert Before Turn` disabled when running) and `PostAiResultPill` lifecycle.

## 4. Verification

- [x] 4.1 Run `cd frontend && npx @biomejs/biome check src && pnpm typecheck && npx vitest run --pool=vmThreads --maxWorkers=2`.
- [x] 4.2 Run `cd frontend && npx vite build && pnpm check:bundle` and confirm all bundle budgets pass.
