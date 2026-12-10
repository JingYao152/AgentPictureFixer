## Why

During asynchronous AI vision tasks (background removal, inpainting, relighting, upscaling, outpainting) and multi-step Agent edits, two experience gaps reduce user confidence while working directly on the canvas:
1. **Minimal canvas-level feedback during async execution**: `CanvasStage.tsx` currently displays only a silent sweeping shimmer beam (`canvas-ai-shimmer`) when `isAiProcessing` is true. Users watching the canvas cannot see which tool is running, what stage/percentage it is at, or whether the operation targets the full artboard or an active selection without shifting attention down to the `AgentBar`.
2. **High friction to compare or undo a full AI turn**: While `ReactTraceList` exposes step-level compare/revert links and `PlanReviewCard` exposes step revision selection, a completed AI turn (whether ReAct multi-step or Plan execution) lacks a direct turn-level **"Hold to Compare Before This Turn"** preview and **"Revert Before This Turn"** one-click action—and when the Agent drawer is collapsed after an async task finishes, users have no immediate canvas-adjacent affordance to compare or undo the just-completed AI edit.

## What Changes

- **Upgrade Canvas AI Processing HUD** in `CanvasStage.tsx` & `StudioCanvasWorkspace.tsx`:
  - Keep the non-interactive artboard-bounded shimmer (`canvas-ai-shimmer`, `pointer-events-none`) and add a sleek floating Apple HIG glass status pill anchored near the top-center of the artboard showing: animated spinner (static icon under `prefers-reduced-motion`), localized tool display name, live progress percentage (or queued state), and scope badge (e.g., active selection vs. full canvas).
  - Never block canvas panning, zooming, or AgentBar draft editing while an async task is running.
- **Add Per-Turn Hold-to-Compare & One-Click Revert Before Turn**:
  - Derive each completed mutating AI turn's `(beforeRevisionId, afterRevisionId)` purely on the frontend from existing `session.revisions` (`parent_revision_id` of the first revision created by that turn/plan) and the turn's final `revision_id`—requiring **zero backend schema changes**.
  - Render a compact **Turn Result Action Bar** on completed mutating assistant messages in `AgentBar.tsx`:
    - **Hold to Compare (`按住对比本轮`)**: Pressing and holding temporarily previews `beforeRevisionId` on the canvas without mutating history or switching branches; releasing immediately restores the current canvas state.
    - **Split Compare (`分屏对比`)**: Opens `SplitCompareOverlay` anchored to `afterRevisionId` vs its baseline.
    - **Revert Before Turn (`回退至本轮前`)**: Calls the existing safe revision restore / branch switch flow (`onRevertRevision(beforeRevisionId)`) with pending-edit flush (`onBeforeBranchSwitch`), disabled while another AI task or submission is running.
  - When an AI edit completes while the Agent drawer is collapsed, show a transient, dismissible **Post-AI Quick Action Pill** in `StudioBottomDock.tsx` with the same Hold-to-Compare, Split Compare, and Revert actions so users can evaluate and accept/undo the result without expanding the chat drawer.

## Capabilities

### Modified Capabilities
- `canvas-and-webgl`: Enhance the artboard AI processing visual indicator with a non-blocking status HUD pill and add transient revision-specific Hold-to-Compare preview without mutating document history.
- `agent-execution-insight`: Add turn-level Hold-to-Compare, Split Compare, and One-Click Revert-Before-Turn actions on completed mutating AI turns and a collapsed-drawer completion pill.

## Impact

- **Pure frontend change**: Zero backend API, Pydantic schema, or database changes; zero new npm dependencies.
- **Files touched**: `CanvasStage.tsx`, `StudioCanvasWorkspace.tsx`, `StudioEditorPage.tsx`, `StudioBottomDock.tsx`, `AgentBar.tsx`, new `turnRevisionHelpers.ts` & `PostAiResultPill.tsx`, `en.json`, `zh-CN.json`, plus unit/component tests.
