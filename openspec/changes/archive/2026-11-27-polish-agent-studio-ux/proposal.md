## Why

Although the AI Photo Studio backend already supports multi-turn ReAct loops, DAG plans, visual verification, `@layer` multi-image references, and historical revision inspection, the editor frontend suffers from bottom floating-island collisions, horizontal composer jumping, limited agent turn control, and incomplete keyboard/canvas synergy. Fixing these three connected UX layers will make AI-assisted editing fluid, predictable, and keyboard-first without altering the core `LayerDocument` or `ToolSpec` contracts.

## What Changes

- **Bottom Dock & Floating Island Spatial Architecture**:
  - Introduce a unified bottom-dock offset and horizontal canvas-center alignment (`calc((100% - 288px) / 2)` on desktop) so contextual bars (`CandidateDrawer`, standalone `PlanReviewCard`, `SelectionToolbar`, crop confirmation bar, and conflict-recovery banner) stack cleanly above `AgentBar` without overlapping each other or `AgentBar` (including `< 600px` narrow viewports with `studio-compare-btn`).
  - Keep the `AgentBar` composer anchored at bottom-center when expanded on desktop (`>= 900px`) while docking the conversation drawer to the non-obstructive left rail (`left: 76px`, max width `380px`), and allow `CandidateDrawer` to remain accessible when conversation is open.
  - Give editor toast feedback (`<output>`) auto-dismiss timers, a manual close action, and non-colliding placement.
  - Add enlarged candidate inspection/preview in `CandidateDrawer` before committing a replacement/layer insert, inline session title editing in `TopNav` via `PATCH /api/sessions/{session_id}`, and collapsible tool categories in `AiToolsPanel`.
- **AI Agent Interaction Loop**:
  - Upgrade `AgentBar` from single-line `<input>` to an auto-sizing `<textarea>` (`Enter` sends, `Shift+Enter` inserts newline, IME-safe), preserve drafts when turn requests fail, and support `ArrowUp` prompt recall on empty input.
  - Add request cancellation (`AbortController`) for pending `/agent/turns` calls (including multi-step ReAct turns).
  - Switch empty-session quick prompt chips dynamically based on whether the canvas has layers (`layers.length === 0` vs `> 0`).
  - Fix `@layer` autocomplete to match layer names containing spaces (such as default `"Base Image"`), add an explicit `@` picker button, and display removable attached-layer chips.
  - Localize `ReactTraceList` step names and parameter summaries via `formatPlanStep` (removing raw internal `tool` names from the default view), allow expanding truncated observations, make revision pills interactive (jump to comparison or revert), and auto-collapse completed/cancelled `PlanReviewCard`s in conversation history.
  - Surface a clear degraded/reconnecting pill in `TopNav` when SSE is disconnected while preserving user drafts.
- **Canvas Controls & AI Tool Synergy**:
  - Implement studio keyboard shortcuts (`V/H/C/T/I/B` tools, `[`/`]` brush size, `⌘0`/`⌘1`/`⌘±` zoom, hold `\` to compare original, `Delete/Backspace` to remove unlocked active layer, `Arrow`/`Shift+Arrow` 1px/10px nudge) and reflect implemented shortcuts in tooltips.
  - Render a zoom-scaled circular brush cursor overlay in brush mode, show pointer loading feedback during SAM point-click segmentation, add a post-selection contextual action bar (`Erase Selection`, `Replace Selection`, `Clear Selection`), and add `DELETE /api/sessions/{session_id}/selection` (plus OpenAPI client regeneration) so clearing an active selection resets the mask without stepping through undo history.
  - Support drag-and-drop and `⌘V` clipboard image paste onto the canvas to upload and append a centered raster layer.
  - Extend `Split View` (`compare-view`) to compare the current revision against any selected session revision (such as Original `#0` or Parent `#N-1`) using the existing revision detail endpoint.

## Capabilities

### New Capabilities

<!-- None: all capabilities extend existing studio specifications. -->

### Modified Capabilities

- `studio-layout`: Resolve bottom-dock island collisions and mobile overlap, decouple desktop drawer docking from composer position, preserve candidate visibility while chatting, add auto-dismissible toasts, inline TopNav title rename, and candidate preview inspection.
- `agent-execution-modes`: Support multi-line composer input, draft retention on failure, prompt recall, in-flight turn cancellation, context-aware empty-canvas quick prompts, localized interactive ReAct traces, and collapsible terminal plan cards.
- `multi-reference-workflow`: Support space-containing layer names in `@` mention autocomplete, provide an explicit `@` picker trigger, and show attached reference chips.
- `surface-copy`: Permit tooltips to display implemented keyboard shortcuts and require visible connection-degraded copy in `TopNav` when the event stream disconnects.
- `canvas-and-webgl`: Add core canvas/tool keyboard shortcuts, zoom-scaled brush cursor preview, SAM point-click pending feedback, post-selection quick actions with `DELETE /api/sessions/{session_id}/selection`, and canvas drag-and-drop / clipboard paste image import.
- `compare-view`: Allow Split View comparison against any chosen historical revision (including Revision `#0`) in addition to the immediate parent revision.
- `ai-tool-entries`: Organize the 11 AI tools into collapsible task categories and surface contextual selection-tool handoff when a selection mask is active.

## Impact

- **Frontend**: `StudioEditorPage.tsx`, `AgentBar.tsx`, `ReactTraceList.tsx`, `PlanReviewCard.tsx`, `CanvasStage.tsx`, `BrushMaskLayer.tsx`, `CandidateDrawer.tsx`, `SelectionToolbar.tsx`, `TopNav.tsx`, `Toolbox.tsx`, `Inspector.tsx`, `AiToolsPanel.tsx`, `useDocumentHistory.ts`, `useSelection.ts`, `apple-theme.css`, `en.json` / `zh-CN.json`, and frontend Vitest suites.
- **Backend & Contract Sync**: Minimal addition of `DELETE /api/sessions/{session_id}/selection` in `backend/app/api/selection.py` and `SelectionService.clear()` in `backend/app/services/selection_svc.py`, followed by `pnpm gen:api` to sync `frontend/src/api/generated/`. All `LayerDocument` and `ToolSpec` schemas remain unchanged.
