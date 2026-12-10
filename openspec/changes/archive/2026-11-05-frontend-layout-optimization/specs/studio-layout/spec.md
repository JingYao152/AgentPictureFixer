# studio-layout/inspector-panel Specification

## ADDED Requirements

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

---

# studio-layout/agent-prompt-bar Specification

## ADDED Requirements

### Requirement: Idle State Minimum Width and Text Size
In the idle (non-running) state, the AgentBar MUST have a minimum width of 480px and a maximum width of 600px. The prompt input text size MUST be `text-sm` (14px).

#### Scenario: Idle AgentBar dimensions
- **WHEN** no task is running and the viewport is ≥ 600px wide
- **THEN** the AgentBar width MUST be between 480px and 600px
- **AND** the input placeholder text MUST render at 14px

### Requirement: Running State Two-Row Progress Layout
When a task is running, the AgentBar MUST display the tool display name on the first row and a progress bar + percentage on the second row.

#### Scenario: Task running display
- **WHEN** `activeTask.status` is `"running"` or `"queued"`
- **THEN** row 1 MUST show the spinner icon and tool display name
- **AND** row 2 MUST show the animated progress bar and percentage value

### Requirement: Vertical Separation from BottomBar
The AgentBar bottom edge MUST maintain at least 56px of clearance above the BottomBar so the two elements are visually distinct.

---

# studio-layout/bottom-status-bar Specification

## ADDED Requirements

### Requirement: Zoom Level Selector
The BottomBar zoom presets (Fit, 50%, 100%, 200%) SHALL be consolidated into a native `<select>` element that also displays the current non-preset zoom percentage as a read-only option.

#### Scenario: User selects a preset zoom
- **WHEN** the user picks "100%" from the select element
- **THEN** `zoomTo(1.0)` MUST be called and the select display MUST update to "100%"

#### Scenario: Non-preset zoom is active
- **WHEN** the viewport zoom is 73%
- **THEN** the select MUST show "73%" as a disabled placeholder option

### Requirement: Compare Button as Independent Floating Island
The "Compare" button SHALL be removed from the BottomBar and rendered as a small independent floating island (`studio-compare-btn`) anchored to the bottom-left of the viewport.

#### Scenario: Compare button position
- **WHEN** the studio renders
- **THEN** a Compare button MUST appear at the bottom-left corner (≥ 12px from viewport edges), independent of the BottomBar island
