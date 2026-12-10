# studio-layout Specification

## Purpose

Defines the spatial architecture, component boundaries, and ergonomic layout hierarchy for the Apple-grade AI Canvas Studio, prioritizing uninterrupted canvas area, high-visibility AI prompting, and fluid inspector controls.

## Requirements

### Requirement: Inspector Panel Fixed-Width Full-Height Layout
The Inspector panel SHALL render at a fixed width of 288px and stretch from below the top navigation bar to above the bottom status bar, leaving no visible gap at top or bottom edges of the side region.

#### Scenario: Inspector visible on wide viewport
- **GIVEN** the viewport width is ≥ 900px
- **WHEN** the studio loads
- **THEN** the Inspector MUST be visible at exactly 288px width with no expand/collapse toggle control visible

### Requirement: Adjustment Groups Collapsible
Each adjustment group (Light, Color, Details) in the Adjust tab SHALL be individually collapsible and expandable by the user.

#### Scenario: User collapses a group
- **WHEN** the user clicks the group header (e.g. "Light")
- **THEN** the sliders within that group MUST hide and the header MUST display a visual indicator (chevron) reflecting the collapsed state
- **WHEN** the user clicks the header again
- **THEN** the sliders MUST become visible again

### Requirement: Layer Drag-and-Drop Reordering
The Layers tab SHALL allow the user to reorder layers by dragging a layer row to a new position within the list.

#### Scenario: User drags a layer to a new position
- **WHEN** the user starts dragging a layer row
- **THEN** a drag ghost MUST appear and other rows MUST shift to indicate the drop target
- **WHEN** the user drops the layer
- **THEN** `onReorderLayer` MUST be called with the correct target index and the layer list MUST reflect the new order

### Requirement: Idle State Minimum Width and Text Size
In the idle (non-running) state, the AgentBar MUST have a minimum width of 480px and a maximum width of 600px. The prompt input text size MUST be `text-sm` (14px).

#### Scenario: Idle AgentBar dimensions
- **WHEN** no task is running and the viewport is ≥ 600px wide
- **THEN** the AgentBar width MUST be between 480px and 600px
- **AND** the input placeholder text MUST render at 14px

### Requirement: Running State Two-Row Progress Layout
When a task is running, the AgentBar MUST keep the prompt composer and its current draft visible and editable, and MUST display the tool display name, animated progress bar, and percentage in a dedicated status row or area that does not replace the composer. Starting or finishing a task MUST NOT discard the draft.

#### Scenario: Task running display
- **WHEN** `activeTask.status` is `"running"` or `"queued"`
- **THEN** the AgentBar MUST show the spinner icon and tool display name
- **AND** it MUST show the animated progress bar and percentage value
- **AND** the prompt composer MUST remain visible and editable.

#### Scenario: Draft survives a task starting
- **WHEN** the user has typed a draft and a task starts
- **THEN** the draft text MUST remain in the composer and MUST still be there when the task finishes.

### Requirement: Vertical Separation from BottomBar
The AgentBar bottom edge MUST maintain at least 56px of clearance above the BottomBar so the two elements are visually distinct.

#### Scenario: Vertical clearance maintained
- **WHEN** both AgentBar and BottomBar are rendered
- **THEN** the AgentBar bottom edge MUST have at least 56px clearance from the bottom edge of the viewport

### Requirement: Zoom Level Selector
The BottomBar SHALL consolidate zoom percentage display and preset selection (Fit, 50%, 100%, 200%) into a single custom Apple HIG glass dropdown trigger between the zoom-out (`-`) and zoom-in (`+`) controls, without rendering a duplicate zoom percentage indicator or a raw browser `<select>` element.

#### Scenario: User selects a preset zoom
- **WHEN** the user opens the BottomBar zoom selector and picks "100%"
- **THEN** `zoomTo(1.0)` MUST be called and the single percentage label MUST update to "100%"

#### Scenario: Non-preset zoom is active
- **WHEN** the viewport zoom is 73%
- **THEN** the BottomBar MUST show "73%" once inside the selector trigger and MUST NOT display a second duplicate "73%" label beside it

### Requirement: Compare Button as Independent Floating Island
The "Compare" button SHALL be removed from the BottomBar and rendered as a small independent floating island (`studio-compare-btn`) anchored to the bottom-left of the viewport.

#### Scenario: Compare button position
- **WHEN** the studio renders
- **THEN** a Compare button MUST appear at the bottom-left corner (≥ 12px from viewport edges), independent of the BottomBar island

### Requirement: Text Layer Inspector Controls
The Inspector SHALL expose a Text section when the active layer is a text layer, containing content editing, a font family selector limited to a curated list, a font size control, and a font color control. The section SHALL be hidden when the active layer is not a text layer. Changes SHALL flow through the existing layer update path and participate in the document history. Font size adjustment MUST NOT use a raw browser range input; it SHALL use the existing `ScrubberSlider` or an equivalent Apple HIG control.

#### Scenario: Text section visible
- **WHEN** the active layer is a text layer
- **THEN** the Inspector MUST display the Text section with content, font family, font size, and color controls reflecting the layer's current values.

#### Scenario: Text section hidden for raster layers
- **WHEN** the active layer is a raster layer or no layer is selected
- **THEN** the Text section MUST NOT be displayed.

#### Scenario: Inspector edit updates the document
- **WHEN** the user changes the content, font family, font size, or color in the Text section
- **THEN** the active text layer MUST update and the change MUST become undoable through the document history.

#### Scenario: Curated font list
- **WHEN** the user opens the font family selector
- **THEN** it MUST offer only the curated font families supported by the canvas and exporter.

### Requirement: Plan card dismissal matches plan state

The plan review card SHALL offer a close action that dismisses a completed, failed, or cancelled plan without calling the cancel endpoint. The cancel action SHALL be available only for active plans (`pending_confirm`, `queued`, or `running`). Dismissing a terminal plan MUST NOT produce a cancel error.

#### Scenario: Close a completed plan

- **WHEN** the user closes a plan card whose plan is completed
- **THEN** the card MUST disappear without sending a cancel request and without showing an error

#### Scenario: Cancel an active plan

- **WHEN** the user cancels a plan that is pending confirmation or running
- **THEN** the cancel action MUST be available and MUST report the resulting plan state

#### Scenario: Terminal plan cannot be cancelled

- **WHEN** a plan has already failed or completed
- **THEN** no cancel action that produces an error MUST be presented

### Requirement: Empty states and dialogs follow the design system

Workspace empty states SHALL explain the next action and offer a primary control instead of rendering an empty grid. Destructive confirmations and alerts SHALL use the project's in-app dialog components rather than browser `alert` or `window.confirm`.

#### Scenario: Empty workspace guides the user

- **WHEN** the user has no sessions
- **THEN** the workspace MUST show an explanatory empty state with a create/upload action

#### Scenario: Delete confirmation uses in-app dialog

- **WHEN** the user deletes a session
- **THEN** the confirmation MUST use the in-app dialog styled with the design system, not `window.confirm`

#### Scenario: Error uses in-app surface

- **WHEN** an operation fails in the workspace
- **THEN** the error MUST be shown in the product's error surface rather than a browser `alert`

### Requirement: Collapsible Agent Conversation Drawer and Selection Badge
The `AgentBar` SHALL remain a centered floating capsule in its collapsed idle state (480px–600px wide, `text-sm` input, ≥56px above the bottom edge) and SHALL expand upward with spring physics into a bounded conversation drawer displaying user turns, assistant replies, embedded `PlanReviewCard` items, and clickable suggestion chips without displaying internal tool identifiers in the default view. When the session has an active committed selection mask, the input bar SHALL display a toggleable selection context badge indicating whether the selection is attached to the next turn.

#### Scenario: Collapsed idle bar preserves layout bounds
- **WHEN** the conversation drawer is collapsed and no task is running
- **THEN** `AgentBar` MUST maintain 480px–600px width and ≥56px clearance from the bottom viewport edge.

#### Scenario: Submitting a turn expands the conversation drawer
- **WHEN** the user submits a prompt in `AgentBar`
- **THEN** the drawer MUST expand upward to show the user message and the assistant reply or embedded plan card.

#### Scenario: Active selection badge attaches spatial context
- **WHEN** the session has a committed selection mask and the selection badge is active
- **THEN** submitting a turn MUST send `include_selection: true` and allow the user to toggle the badge off for global edits.

### Requirement: Session Revision History Access
The editor SHALL provide a lightweight revision history popover accessible from the top navigation bar that lists persisted revisions with human-readable action summaries and allows reverting to any prior revision.

#### Scenario: User reverts to an earlier revision from history popover
- **WHEN** the user opens the revision history popover and selects an earlier revision to restore
- **THEN** the client MUST invoke the revert endpoint and update the canvas to the restored document without losing prior history entries.

### Requirement: Verification Feedback Bubble and Suggestion Chips
The `AgentBar` conversation drawer SHALL render `verify` role messages with a distinct verification status indicator (passed, refined, or needs action) and up to 3 clickable suggestion chips derived from `meta.suggestions`. Clicking a suggestion chip SHALL submit that suggestion as the next conversational turn (or trigger revert when the chip represents undoing the change).

#### Scenario: Verification bubble displays summary and suggestion chips
- **WHEN** a `verify` message arrives with a summary and two suggestion chips
- **THEN** the conversation drawer MUST display the summary and render both chips as clickable actions without exposing internal tool names.

#### Scenario: Clicking a suggestion chip submits a follow-up turn
- **WHEN** the user clicks a suggestion chip inside a verification bubble
- **THEN** the client MUST submit the chip's action as a new turn in the active conversation thread.

### Requirement: Non-Obstructive Provider Capability Disclosure
The editor SHALL disclose provider real/mock task routing through a compact status trigger placed inside the TopNav or Inspector AI header, expanding detailed task mappings only on user interaction. It MUST NOT render a persistent bottom-left floating card that overlaps the AgentBar composer or Compare button.

#### Scenario: Editor chrome has zero overlap with AgentBar
- **WHEN** the studio editor renders with provider capability data loaded
- **THEN** the bounding box of the provider capability control MUST NOT intersect the AgentBar composer or the Compare floating island

#### Scenario: Expanding provider capability details
- **WHEN** the user clicks the provider capability trigger
- **THEN** a glass popover MUST reveal the active profile and per-task real/mock provider mapping

### Requirement: Non-Obstructive Expanded Agent Drawer
On desktop viewports (≥ 900px), expanding the AgentBar conversation history or inline plan review card SHALL anchor the expanded conversation drawer panel to a non-centered side/corner dock with bounded width (≤ 380px) and height so the central canvas artboard remains visible while agent actions execute, while keeping the bottom-centered prompt composer anchored in place without horizontally jumping under the user's cursor. Opening the conversation drawer SHALL NOT forcibly dismiss or hide active generated candidate thumbnails (`CandidateDrawer`). Pressing Escape or clicking the collapse trigger SHALL collapse the conversation drawer back to the compact state.

#### Scenario: Expanded plan does not cover canvas center on desktop
- **WHEN** the viewport width is ≥ 900px and the user expands the AgentBar conversation or views a pending plan
- **THEN** the expanded panel MUST render outside the horizontal center of the canvas artboard so the edited artwork remains observable

#### Scenario: Expanded drawer does not shift the composer on desktop
- **WHEN** the viewport width is ≥ 900px and the user expands the AgentBar conversation or submits a turn
- **THEN** the prompt composer capsule MUST remain anchored at its horizontal bottom-center position without jumping to the side rail.

#### Scenario: Candidate drawer remains accessible while conversation is expanded
- **WHEN** generated candidates exist and the user expands the conversation drawer on desktop
- **THEN** the candidate thumbnails MUST remain visible and selectable in the bottom dock above the composer without overlapping the docked conversation drawer.

#### Scenario: Escape collapses expanded agent panel
- **WHEN** the expanded agent panel is open and the user presses Escape
- **THEN** the panel MUST collapse while preserving the composer input text.

### Requirement: Custom Apple HIG Glass Select Controls
Interactive dropdown selectors in the studio editor (`BottomBar` zoom presets, `Inspector` blend mode, and `Inspector` text font family) SHALL use a unified custom glass popover select component supporting keyboard navigation (`ArrowUp`, `ArrowDown`, `Enter`, `Escape`) and accessible ARIA roles instead of unstyled native browser `<select>` popups.

#### Scenario: Changing blend mode with custom glass select
- **WHEN** the user activates the blend mode selector in the Inspector and chooses "Multiply" via mouse or keyboard
- **THEN** the custom glass option list MUST close and the active layer blend mode MUST update to `multiply`

### Requirement: Layer Row Thumbnail Previews
Each row in the Inspector Layers tab SHALL display a compact square preview thumbnail beside the layer name: raster layers MUST render a checkerboard-backed preview of their asset image with a clean fallback placeholder, and text layers MUST render a typographic badge reflecting the layer's font color.

#### Scenario: Raster and text layers display visual thumbnails
- **WHEN** a document contains at least one raster layer and one text layer and the user opens the Layers tab
- **THEN** the raster layer row MUST display an image preview thumbnail
- **AND** the text layer row MUST display a typographic icon badge

### Requirement: Canvas AI Processing Shimmer Feedback
While an asynchronous tool run is `queued` or `running`, the canvas stage SHALL render a non-interactive (`pointer-events: none`) shimmer scan overlay bounded to the artboard area. Under `prefers-reduced-motion: reduce`, the overlay SHALL degrade to a static subtle border pulse without sweeping animation.

#### Scenario: Shimmer appears during active AI task
- **WHEN** `activeTask.status` is `"queued"` or `"running"`
- **THEN** the canvas stage MUST display the non-interactive AI processing shimmer overlay over the artboard
- **AND** pointer interactions on the canvas MUST NOT be blocked by the overlay

#### Scenario: Shimmer clears when task settles
- **WHEN** `activeTask` completes, fails, or is cancelled
- **THEN** the shimmer overlay MUST be removed from the canvas stage

### Requirement: Collision-Free Bottom Dock Stack
All transient bottom-centered studio overlays (`CandidateDrawer`, standalone `PlanReviewCard`, `SelectionToolbar`, crop confirmation bar, and conflict-recovery action bar) SHALL position dynamically above the top edge of the `AgentBar` composer (including when quick prompts or a running task progress bar are shown) and share the same desktop horizontal canvas-center axis (`calc((100% - 288px) / 2)` when the Inspector is docked) so no two bottom islands overlap on desktop or mobile (`≤ 600px`) viewports.

#### Scenario: Transient overlay clears running AgentBar on desktop
- **WHEN** an active tool progress bar or quick-prompt row increases the `AgentBar` height and a transient bottom overlay (`CandidateDrawer`, `SelectionToolbar`, crop confirmation bar, or standalone `PlanReviewCard`) is open
- **THEN** the transient overlay's bottom edge MUST remain strictly above the `AgentBar`'s top edge with positive vertical clearance.

#### Scenario: Narrow mobile viewport avoids Compare and AgentBar overlap
- **WHEN** the viewport width is ≤ 600px
- **THEN** the floating Compare control (`studio-compare-btn`) and the `AgentBar` composer MUST NOT intersect vertically or horizontally.

### Requirement: Auto-Dismissing Interactive Editor Feedback Toast
Transient status and error notifications displayed on the canvas stage SHALL auto-dismiss after a bounded interval for non-error updates, SHALL support manual dismissal, and SHALL render above the bottom dock without intersecting active bottom bars.

#### Scenario: User dismisses or waits out status toast
- **WHEN** a completion notice appears on the editor stage
- **THEN** it MUST be dismissible via a close control and automatically clear after the display timeout.

### Requirement: Enlarged Candidate Inspection Before Commit
`CandidateDrawer` SHALL allow inspecting a candidate image at enlarged preview size without overlapping the candidate image with action labels, and SHALL commit replacement or layer insertion only when the user explicitly selects the corresponding action.

#### Scenario: Inspecting a candidate before applying
- **WHEN** the user opens candidate preview in `CandidateDrawer`
- **THEN** the user MUST be able to view the full unobstructed image and choose either replacing the base or inserting as a new layer without mutating the document prior to confirmation.

### Requirement: Inline Session Title Rename in TopNav
The top navigation bar SHALL allow an editor to edit the active session title inline and persist the updated title to the session record without mutating the `LayerDocument` or creating a new revision.

#### Scenario: Renaming a session from TopNav
- **WHEN** the user activates the session title in `TopNav`, enters a non-empty title, and confirms with Enter or blur
- **THEN** the updated title MUST persist via the session update endpoint and survive page reload without adding a document revision.

### Requirement: Modular Revision Conflict Modal

The editor revision conflict prompt SHALL be encapsulated in a dedicated `VersionConflictModal` component under `frontend/src/features/canvas/` with `Readonly` props rather than rendered inline inside `StudioEditorPage`.

#### Scenario: Trigger revision conflict resolution actions
- **WHEN** `VersionConflictModal` is open and the user clicks keep-changes or load-latest
- **THEN** the corresponding callback (`onKeepChanges` or `onLoadLatest`) MUST be invoked

### Requirement: Accessible Split Compare Divider and Toast Live Regions

The split comparison divider SHALL display a visible semantic focus ring when focused via keyboard (`focus-visible`), and `EditorToastBanner` SHALL announce errors via `role="alert"` while using `<output>` for non-error tones with distinct semantic styling across `"status"`, `"info"`, and `"error"`.

#### Scenario: Focus split compare divider via keyboard
- **WHEN** a keyboard user tabs to the vertical `<hr>` divider in `SplitCompareOverlay`
- **THEN** the divider MUST expose `focus-visible` ring styling using `var(--color-accent-blue)`

#### Scenario: Announce error vs status/info editor toasts
- **WHEN** `EditorToastBanner` renders with `tone="error"`
- **THEN** its root container MUST expose `role="alert"` with danger tokens
- **WHEN** `EditorToastBanner` renders with `tone="status"` or `tone="info"`
- **THEN** its root container MUST render an `<output>` element with distinct visual styling for `"info"` vs `"status"`

### Requirement: Modular StudioEditorPage Hook and Subcomponent Architecture
`StudioEditorPage.tsx` SHALL remain `<= 400` lines and each extracted hook under `frontend/src/pages/editor/hooks/` (`useEditorDocumentActions.ts`, `useEditorAgentSession.ts`, `useSplitCompare.ts`, etc.) SHALL remain `<= 380` lines by delegating pure formatting, download, SSE normalization, and geometry logic to helper modules under `frontend/src/pages/editor/helpers/`, alongside dedicated presentational subcomponents (`StudioBottomDock`, `CompareFloatingIsland`). Export requests in `useEditorDocumentActions.ts` SHALL use the OpenAPI-generated `SingleExportRequest` and `BatchExportRequest` TypeScript types rather than untyped `Record<string, unknown>` maps. Shared Stitch layout primitives (`StudioPageHeader`, `StatusPill`) SHALL use `Readonly<Props>` interfaces.

#### Scenario: StudioEditorPage and extracted hooks stay within line budgets
- **WHEN** the modular hook and subcomponent refactor is complete
- **THEN** `frontend/src/pages/editor/StudioEditorPage.tsx` MUST contain no more than 400 lines
- **AND** each hook file in `frontend/src/pages/editor/hooks/` MUST contain no more than 380 lines with `Readonly` option interfaces, an explicit acyclic dependency chain, and zero circular dependencies
- **AND** presentational dock and compare-island chrome MUST be delegated to `StudioBottomDock` and `CompareFloatingIsland`

#### Scenario: Extracted hooks preserve all existing editor behaviors
- **WHEN** `pnpm typecheck`, `pnpm exec biome check src`, and `pnpm test` run against the refactored editor
- **THEN** all hook unit tests under `frontend/src/pages/editor/hooks/__tests__/` MUST pass
- **AND** the existing `StudioEditorPage.test.tsx` suite MUST pass without regressions to SSE sync, split compare, selection handoff, clipboard paste import, or export downloads

#### Scenario: Conflict-recovered assets mount via useEditorNotices
- **WHEN** an SSE task error arrives with `error_code === "job.revision_conflict"` and non-empty `params.produced_asset_ids`
- **THEN** `useEditorNotices` MUST reuse `EditorToastTone` (including `"info"`), expose `recoverableAssetIds`, and mount each recovered asset as a new raster layer when `handleMountRecoveredAssets` is invoked

#### Scenario: All editor hooks stay within the 380-line ceiling and use generated export types
- **WHEN** a developer inspects line counts under `frontend/src/pages/editor/hooks/` and runs `pnpm typecheck`
- **THEN** `StudioEditorPage.tsx` MUST be `<= 400` lines, every hook file MUST be `<= 380` lines, and export calls MUST type-check against `SingleExportRequest` and `BatchExportRequest`.

### Requirement: Inspector History Tab and P0 Selection Hook Alignment
`Inspector.tsx` SHALL extend its tab bar to four tabs (`"adjustments"`, `"layers"`, `"ai"`, `"history"`) within the fixed `288px` right-hand inspector width without horizontal overflow or clipped labels in EN or ZH locales, mounting `VersionTreePanel` inside the `"history"` tab. P0's `useEditorSelection.ts` SHALL extend `inspectorTabRequest` to `{ tab: "adjustments" | "layers" | "ai" | "history"; seq: number } | null`.

#### Scenario: Four-tab Inspector renders cleanly at 288px width
- **WHEN** the user opens the editor Inspector in either EN or ZH locale and selects the `"history"` tab
- **THEN** all four tab triggers MUST fit within `288px` without horizontal overflow and `VersionTreePanel` MUST render the session's revision tree.

### Requirement: Studio Command Palette (`⌘K / Ctrl+K`)
The Studio editor SHALL provide a keyboard-first Command Palette triggered by `⌘K` (macOS) or `Ctrl+K` (Windows/Linux) without `Shift` or `Alt`, and via an optional compact responsive trigger button in `TopNav`. The palette SHALL render as an Apple HIG glass dialog (`role="dialog"`, `aria-modal="true"`) with `motion` spring transitions (respecting reduced motion), instant bilingual (`zh-CN` / `en`) cross-language filtering, full keyboard navigation (`ArrowUp`, `ArrowDown`, `Home`, `End`, `Enter`, `Escape`, `Tab` focus trap, and `⌘K / Ctrl+K` toggle-close), and grouped commands covering tools, view/compare, edit/inspector panels, style presets, AI agent modes, and workspace preferences.

#### Scenario: User opens, filters across languages, and executes a command via keyboard
- **GIVEN** the Studio editor is loaded with no blocking modal open and no text input focused
- **WHEN** the user presses `⌘K` (or `Ctrl+K`), types a query in either English or Chinese (e.g. `"export"` or `"导出"`), and presses `Enter`
- **THEN** the Command Palette MUST filter matching commands in real time, execute the highlighted command, and close the palette without stealing focus back from the target surface.

#### Scenario: `⌘K / Ctrl+K` toggles the palette closed and restores focus on cancel
- **GIVEN** the Command Palette is open and focused
- **WHEN** the user presses `⌘K` (or `Ctrl+K`) or `Escape`
- **THEN** the Command Palette MUST close without executing any command and restore focus to the previously focused element.

#### Scenario: Single-key canvas shortcuts and history shortcuts do not leak while open
- **GIVEN** the Command Palette is open
- **WHEN** the user types characters such as `"b"`, `"v"`, or `"Backspace"` into the search input, or presses `⌘Z` / `Ctrl+Z` inside the dialog
- **THEN** canvas tool switching, layer deletion, and document undo/redo shortcuts MUST NOT trigger.

#### Scenario: Split Compare mode keeps palette reachable for View & Preferences only
- **GIVEN** the editor is in Split Compare mode (`isEditingPaused === true`)
- **WHEN** the user presses `⌘K` (or `Ctrl+K`)
- **THEN** the Command Palette MUST open with View & Compare (including Exit Split Compare) and Preferences commands enabled, while Tools, Edit & Panels, Style Presets, and AI Agent commands MUST be disabled.

#### Scenario: Unavailable actions and ineligible preset targets are disabled cleanly
- **GIVEN** the active session cannot undo (`canUndo === false`), or the active layer is absent, locked, or a text layer
- **WHEN** the user opens the Command Palette
- **THEN** Undo and Style Presets (and Reset Color when no non-default adjustments exist) MUST be marked `aria-disabled="true"`, MUST NOT execute on click or `Enter`, and MUST NOT mutate the document or create a revision.

#### Scenario: IME composition does not prematurely execute or close
- **GIVEN** the Command Palette search input is in an active IME composition session (`isComposing === true`)
- **WHEN** the user presses `Enter`, `Escape`, or `⌘K`
- **THEN** the Command Palette MUST NOT execute a command or close.

#### Scenario: Blocking modal or conflict auto-closes the palette
- **GIVEN** the Command Palette is open
- **WHEN** a revision conflict (`revisionConflict !== null`) or blocking modal (`ExportModal`) opens
- **THEN** the Command Palette MUST close automatically rather than stacking over the blocking dialog.

### Requirement: Keyboard Shortcuts Cheatsheet Overlay
The Studio editor SHALL provide a categorized Keyboard Shortcuts Cheatsheet modal (`role="dialog"`, `aria-modal="true"`) accessible via `?`, the `⌘K` Command Palette, and a `BottomBar` trigger (`>= 640px`). It MUST format platform modifiers (`⌘` / `Ctrl`), support `en` and `zh-CN`, stay mutually exclusive with the Command Palette, and restore focus on close.

#### Scenario: Open and dismiss cheatsheet with keyboard
- **WHEN** the user presses `?` while focus is on the Studio canvas (no editable input or modal open)
- **THEN** the Keyboard Shortcuts Cheatsheet modal MUST open showing grouped shortcuts (Tools, Viewport & Zoom, Canvas & Layers, History & Compare, AI & Commands)
- **WHEN** the user presses `Escape` or `?` again
- **THEN** the modal MUST close and restore keyboard focus to the previously focused connected element

#### Scenario: Question mark ignored inside text inputs
- **WHEN** the user types `?` inside the AgentBar composer, Inspector text field, or Command Palette search input
- **THEN** the character MUST be entered into the input normally and the Shortcuts Cheatsheet MUST NOT open

#### Scenario: Mutual exclusion with Command Palette
- **WHEN** the user opens the Shortcuts Cheatsheet via the `⌘K` Command Palette
- **THEN** the Command Palette MUST close before the Shortcuts Cheatsheet opens so the two modals never stack

### Requirement: Narrow-Viewport Collapsible Inspector Drawer
Below `900px` viewport width, the Inspector SHALL default to collapsed and open on demand via a `TopNav` toggle button (`aria-expanded`) as a right-aligned modal glass drawer (`role="dialog"`, `aria-modal="true"`, `z-50`). At `>= 900px`, the fixed 288px full-height Inspector without a toggle MUST remain unchanged.

#### Scenario: Inspector collapses into an overlay drawer on tablet/mobile viewports
- **GIVEN** the viewport width is `768px` (`< 900px`)
- **WHEN** the studio loads
- **THEN** the Inspector panel MUST be collapsed by default and `TopNav` MUST show an Inspector toggle button with `aria-expanded="false"`
- **WHEN** the user clicks the toggle button
- **THEN** the Inspector MUST open as a modal overlay drawer (`role="dialog"`, `aria-modal="true"`) and close cleanly on `Escape` or backdrop click

### Requirement: Collision-Free Narrow and Mobile Floating Islands
Below `768px`, `CompareFloatingIsland` and `TopNav` secondary controls SHALL compact to icon-only buttons with accessible `aria-label` attributes. Below `640px`, `BottomBar` SHALL anchor bottom-right while `CompareFloatingIsland` stays bottom-left without overlap. Below `600px`, `AgentBar` SHALL size fluidly within the viewport while keeping `14px` input text and `>= 56px` bottom clearance.

#### Scenario: Mobile viewport renders bottom islands and AgentBar without horizontal overflow
- **GIVEN** the viewport width is `390px` (`< 600px`)
- **WHEN** the studio renders in idle state
- **THEN** `AgentBar` MUST fit within `390px` with no horizontal overflow and at least `56px` clearance above the bottom controls
- **AND** `CompareFloatingIsland` (bottom-left) and `BottomBar` (bottom-right) MUST NOT overlap horizontally

### Requirement: Static Favicon Asset Hygiene
`frontend/index.html` SHALL declare `<link rel="icon" type="image/svg+xml" href="/favicon.svg" />` backed by `frontend/public/favicon.svg` so browser loads produce zero `/favicon.ico` 404 errors.

#### Scenario: Studio page loads without favicon 404
- **WHEN** the user loads any Studio route in a browser
- **THEN** the document head MUST include a valid `/favicon.svg` icon link and the built bundle MUST serve `/favicon.svg` with HTTP 200
