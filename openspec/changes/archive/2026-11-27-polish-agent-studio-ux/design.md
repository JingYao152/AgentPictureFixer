## Context

See [proposal.md](./proposal.md) for motivation and affected capabilities. Key existing codebase constraints shaping this design:
- **Apple HIG Floating Islands**: `TopNav`, `Toolbox`, `Inspector` (`288px` fixed width on desktop `>= 900px`), `BottomBar`, and `AgentBar` use `GlassIsland` surfaces with `APPLE_SPRING` motion physics and `surface-copy` rules (no marketing prose, no fake shortcut labels, quiet healthy status).
- **Contract-First OpenAPI**: Frontend API types live in `frontend/src/api/generated/` via `pnpm gen:api`. `UpdateSessionRequest` already supports `title`, and `GET /api/sessions/{session_id}/revisions/{revision_id}` already serves any session revision snapshot. Only clearing a committed selection mask requires a new backend endpoint (`DELETE /api/sessions/{session_id}/selection`).
- **State Boundary**: Server state (`session`, `revisions`, `plans`, `agent-messages`, `selection`) belongs in TanStack Query; transient UI state (`zoom`, `pan`, `activeTool`, `brushSize`, `isComparing`, `isSplitView`, `splitBaseRevisionId` / `splitCompareRevisionId`, `inspectorTab`, `focusedAiTool`) belongs in Zustand or page-level UI state.

## Goals / Non-Goals

**Goals:**
- Eliminate all vertical/horizontal collisions among bottom floating islands on desktop (`>= 900px`), tablet (`601px–899px`), and mobile (`<= 600px`) viewports.
- Keep the `AgentBar` composer spatially steady on desktop while keeping the expanded conversation drawer docked off-center (`left: 76px`, `<= 380px`).
- Provide a resilient, cancelable, `@mention`-friendly, and trace-interactive AI agent workflow.
- Establish professional canvas ergonomics (shortcuts, scaled brush cursor, post-selection handoff, drag/paste import, candidate preview, arbitrary revision split-compare).

**Non-Goals:**
- Changing `LayerDocument` schema, `ToolSpec` definitions, or LangGraph planner/ReAct backend execution semantics (other than adding `DELETE /api/sessions/{session_id}/selection`).
- Server-side cancellation of already-started LangGraph ReAct LLM loops (client abort terminates client wait and restores UI cleanly; ARQ `ToolRun` cancellation continues using `POST /api/tool-runs/{run_id}/cancel`).
- Adding third-party rich-text/mention editor dependencies (keep native `<textarea>` + lightweight substring matching).

## Decisions

### 1. Unified Bottom Dock Stack & Decoupled Desktop Drawer
- **Decision**: Introduce a unified centered bottom-dock stack container aligned to the desktop canvas center (`left: calc((100% - 288px) / 2)` at `>= 900px`, `left: 50%` below `900px`) anchored at `bottom-14`. Contextual transient overlays (`CandidateDrawer`, standalone `PlanReviewCard`, `SelectionToolbar`, crop confirmation bar, conflict-recovery action bar, post-selection quick bar) render inside a vertical stack above the `AgentBar` composer (`flex-col-reverse gap-2`), while the `AgentBar` conversation drawer (`>= 900px`) renders as an independent left-docked `GlassIsland` (`left: 76px`, `bottom: 56px`, `w-[368px] max-w-[380px]`). On `<= 600px`, `studio-compare-btn` stays at `bottom-4 left-3` alongside a compact `BottomBar`, and the bottom dock stack starts at `bottom-[68px]`.
- **Rationale**: Eliminates all hardcoded `bottom-24` pixel collisions regardless of whether quick prompts, multi-line text, or running progress expand `AgentBar` height; stops the composer from teleporting left when a message is sent; and lets users view `CandidateDrawer` thumbnails while reading Agent conversation messages.
- **Alternative Considered**: Dynamically measuring `AgentBar` height via `ResizeObserver` and setting CSS variables for every separate `fixed` overlay. Rejected because a shared flex stack handles layout flow natively without resize-loop jitter.

### 2. Multi-Line Composer, Draft Recovery, and Client-Side Turn Abort
- **Decision**: Replace `AgentBar`'s single-line `<input>` with an auto-sizing `<textarea>` (1–5 rows, `text-sm`, `role="textbox"` preserved) with `Enter` submit (guarded by `isComposing`), `Shift+Enter` newline, and `ArrowUp` recall of the latest user message when empty. Support async return values from `onSubmit` (or explicit failure notification): clear draft on synchronous callbacks (preserving unit-test ergonomics) or after async resolution, restoring the submitted text if the turn fails, is aborted, or hits disconnected SSE. Pass an `AbortController.signal` into `createAgentTurnApiSessionsSessionIdAgentTurnsPost` and expose a stop button while `turnMutation.isPending`.
- **Rationale**: Prevents frustrating prompt loss on transient errors or offline states and lets users bail out of slow multi-round ReAct calls immediately.
- **Alternative Considered**: Waiting for a new backend turn-cancellation endpoint before offering a stop button. Rejected because HTTP abort immediately unblocks the user UI with zero backend protocol complexity; any partial server revisions committed before abort still synchronize cleanly via SSE/invalidation.

### 3. Whitespace-Aware `@layer` Mentions & Localized Interactive ReAct Trace
- **Decision**: Update `AgentBar` mention detection so `@query` continues matching across spaces as long as at least one `layer.name` case-insensitively contains `query` (aligned with backend `context_window.py` `folded.find("@" + name)`), terminating only on newline, another `@`, or zero matches. Add an `@` button that opens the layer list and render up to 4 removable reference chips parsed from the prompt. In `ReactTraceList`, reuse `formatPlanStepTitle` and `formatPlanStepParams` (extending `formatPlanStep` with `params_summary` formatting) so no raw internal tool names leak into default copy, make `observation` expandable, and turn `修订 #N` pills into interactive controls triggering Split View comparison or revision revert. Collapse `completed` / `cancelled` `PlanReviewCard`s inside messages into a compact expandable summary row.
- **Rationale**: Directly aligns frontend `@` autocomplete with the default `"Base Image"` layer name and backend substring matcher, and makes `ReactTraceList` obey `surface-copy` without duplicating tool translation tables.

### 4. Keyboard Shortcuts, Brush Cursor Ring & Post-Selection Clear Endpoint
- **Decision**: Add a centralized `useStudioShortcuts` hook in `StudioEditorPage` active when focus is outside form inputs, `contenteditable`, and `textEditing.editingLayerId`:
  - Tools: `V` (select), `H` (hand), `C` (crop), `T` (text), `I` (eyedropper), `B` (brush).
  - Brush size: `[` (-4px), `]` (+4px) when `activeTool === "brush"`.
  - Zoom: `Cmd/Ctrl+0` (fit), `Cmd/Ctrl+1` (100%), `Cmd/Ctrl+=` (zoomIn), `Cmd/Ctrl+-` (zoomOut).
  - Layer & Compare: hold `\` (`isComparing = true` on keydown, `false` on keyup/blur), `Delete`/`Backspace` (delete active unlocked layer in `select` mode), `Arrow` / `Shift+Arrow` (1px / 10px nudge in `select` mode, committed as one undoable entry via `updateLayerTransform`).
  Render the brush cursor as a non-interactive DOM ring inside `CanvasStage` scaled to `brushSize * zoom` (avoiding Konva canvas redraws per mousemove). Add `SelectionService.clear()` and `DELETE /api/sessions/{session_id}/selection` returning an empty `SelectionResponse` (appended or resetting active mask cleanly on the current revision), run `pnpm gen:api`, and wire a compact post-selection action bar (`Erase Selection`, `Replace Selection`, `Clear Selection`) that switches Inspector to the `ai` tab and focuses `replace_selection` when requested.
- **Rationale**: Adding `DELETE /api/sessions/{session_id}/selection` avoids overloading `POST /selection/undo` (which would step back onto an earlier mask instead of clearing when multiple selections exist).
- **Alternative Considered**: Calling `undoSelection` in a loop or uploading an all-zero PNG mask. Rejected because looping undo causes multiple network round-trips and empty-PNG upload creates useless Asset rows.

### 5. Arbitrary Revision Split-View, Candidate Preview & Canvas Drop/Paste
- **Decision**:
  - **Split View**: Replace the fixed `parentRevisionId`-only query in `StudioEditorPage` with `splitCompareRevisionId` (defaulting to `parentRevisionId` when Split View opens, or an explicit revision selected from `TopNav` history, ReAct trace pills, or an inline left-pane revision selector pill defaulting to `#0 Original` / `#N-1 Parent`). Reuses existing `GET /api/sessions/{session_id}/revisions/{revision_id}`.
  - **Candidate Preview**: Clicking a candidate thumbnail in `CandidateDrawer` opens a lightweight enlarged preview popover/strip with unobstructed image viewing and explicit `Apply to Canvas` (`replace`) / `Insert as Layer` (`insert_layer`) buttons.
  - **Drag-and-Drop / Paste**: Attach `onDragOver`/`onDrop` on `CanvasStage` and a `window` `paste` listener (outside text inputs) calling `handleImportImageLayer` with existing MIME/20MB validation.
  - **AiToolsPanel**: Group the 11 tools into 3 collapsible `<details>` sections (Matting & Layers, Local Selection Edits, Scene & Enhancement), share one reference-layer picker above or within reference-capable sections, and auto-open/order Local Selection Edits first when `selectionMaskId` is present.

## Risks / Trade-offs

- **Existing unit test selectors for `ReactTraceList` & `AgentBar`**: `ReactTraceList.test.tsx` and `AgentBar.test.tsx` currently assert raw `"adjust_color"` strings and `.studio-prompt.is-expanded` positioning → Update those tests alongside the implementation to assert localized action titles and decoupled drawer docking, keeping unit coverage aligned with `surface-copy` and `studio-layout`.
- **Shortcuts conflicting with browser/OS or text input**: Shortcuts like `Backspace` or `⌘+` could accidentally delete a layer or zoom the browser if not scoped → Guard all handlers against `HTMLInputElement`, `HTMLTextAreaElement`, `HTMLSelectElement`, `isContentEditable`, active `textEditing.editingLayerId`, and open modals, and call `preventDefault()` only for explicitly handled combinations.
- **Client abort vs server execution**: Aborting `createAgentTurn` via `AbortController` stops client waiting immediately, while a backend LLM/tool step already in flight may still commit a revision → Listen to `revision_updated` / `agent_message` SSE events and invalidate queries on settle so UI always reconciles cleanly with server state.
