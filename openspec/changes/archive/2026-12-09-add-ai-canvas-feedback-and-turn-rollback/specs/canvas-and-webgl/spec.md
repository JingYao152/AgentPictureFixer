## ADDED Requirements

### Requirement: Non-Blocking Canvas AI Processing HUD
While an asynchronous AI tool run is `queued` or `running`, `CanvasStage` SHALL render both the artboard-bounded shimmer (`canvas-ai-shimmer`) and a viewport-clamped, non-interactive glass HUD pill (`canvas-ai-status-hud`, `role="status"`). It MUST show the localized tool name, progress/queued state, and target scope, honor `prefers-reduced-motion`, and never block canvas navigation or composer input.

#### Scenario: Running async tool shows artboard HUD without blocking navigation
- **WHEN** `activeTask.status` is `"running"` for `remove_background` at `45%` progress
- **THEN** `canvas-ai-status-hud` MUST be visible inside the canvas viewport displaying the localized tool name and `45%`
- **AND** the user MUST still be able to pan/zoom the canvas and type in the AgentBar composer

#### Scenario: HUD disappears immediately when task reaches terminal state
- **WHEN** `activeTask.status` transitions to `"succeeded"`, `"failed"`, or `"cancelled"`
- **THEN** both `canvas-ai-shimmer` and `canvas-ai-status-hud` MUST immediately unmount

### Requirement: Transient Revision Hold-to-Compare Preview
The canvas SHALL temporarily preview a specific `beforeRevisionId` while the user holds a turn-level Compare control without mutating `useDocumentHistory` or triggering `PATCH /document`. Releasing the control or losing window focus (`blur`) MUST immediately restore the active document view.

#### Scenario: Hold and release previews pre-turn state without history mutation
- **WHEN** the user presses and holds "Hold to Compare" for a completed AI turn whose pre-turn baseline is `rev-3`
- **THEN** the canvas MUST temporarily render `rev-3` without changing undo/redo stack depth or triggering `PATCH /document`
- **WHEN** the user releases the pointer or the window blurs
- **THEN** the canvas MUST immediately restore the current revision

#### Scenario: Hold-to-Compare disabled while Split Compare is active
- **WHEN** `isSplitView` is `true`
- **THEN** turn-level Hold-to-Compare MUST be disabled so the two comparison modes do not conflict
