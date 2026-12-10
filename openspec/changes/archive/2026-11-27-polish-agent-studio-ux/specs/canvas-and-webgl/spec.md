## ADDED Requirements

### Requirement: Studio Canvas Keyboard Shortcuts
When focus is not inside a text input, textarea, contenteditable element, or active inline text editor, the editor SHALL bind single-key and modifier shortcuts for core tools (`V` select, `H` hand, `C` crop, `T` text, `I` eyedropper, `B` brush), brush size (`[` decrease, `]` increase), viewport zoom (`⌘/Ctrl+0` fit, `⌘/Ctrl+1` 100%, `⌘/Ctrl+=` zoom in, `⌘/Ctrl+-` zoom out), hold `\` to preview Revision 0, `Delete`/`Backspace` to remove the active unlocked layer, and `Arrow`/`Shift+Arrow` to nudge the active unlocked layer by 1px/10px as one undoable history entry. Tooltips for bound controls SHALL reflect their active shortcut keys.

#### Scenario: Tool switching and brush sizing via keyboard
- **WHEN** canvas focus is outside text inputs and the user presses `B` followed by `]`
- **THEN** the active tool MUST switch to `brush` and `brushSize` MUST increase, and `Toolbox` tooltips MUST display the bound key hints.

#### Scenario: Hold backslash to compare Revision 0
- **WHEN** the user holds `\` outside text inputs and then releases it
- **THEN** the canvas MUST temporarily render Revision 0 while held and restore the current document upon release without altering history.

#### Scenario: Nudge and delete unlocked active layer
- **WHEN** an unlocked layer is selected in `select` mode and the user presses `Shift+ArrowRight`
- **THEN** the layer's `x` transform MUST increase by 10px as a single undoable history step
- **AND** pressing `Delete` on a locked layer MUST NOT remove it.

### Requirement: Zoom-Scaled Brush Cursor and Point Segmentation Feedback
When the `brush` tool is active, the canvas stage SHALL render a non-interactive circular cursor ring whose screen diameter tracks `brushSize * zoom` (plus eraser mode distinction). Triggering point-click SAM segmentation on a tap SHALL display a localized pending indicator at the tapped position until the mask settles.

#### Scenario: Brush cursor tracks brush size and zoom
- **WHEN** `brush` tool is active with `brushSize = 40` and `zoom = 1.5`
- **THEN** moving the pointer over the stage MUST position a `60px` circular cursor indicator at the pointer coordinates without intercepting canvas pointer events.

### Requirement: Post-Selection Quick Actions and Server Clear Endpoint
When a committed selection mask exists outside active brush painting, the editor SHALL expose a compact contextual bar allowing one-click handoff to `Erase Selection`, `Replace Selection`, or `Clear Selection`. Clearing the selection SHALL invoke `DELETE /api/sessions/{session_id}/selection`, resetting the active mask for the current revision cleanly to `null` without stepping backward through prior mask versions.

#### Scenario: Clearing an active committed selection
- **WHEN** a session revision has one or more committed selection masks and the user triggers `Clear Selection`
- **THEN** `DELETE /api/sessions/{session_id}/selection` MUST clear `mask_asset_id` to `null` on the active revision and hide the selection overlay immediately.

### Requirement: Canvas Drag-and-Drop and Clipboard Image Import
Dragging a supported image file (`image/jpeg`, `image/png`, `image/webp` up to 20MB) onto the editor canvas or pasting an image from the clipboard via `⌘/Ctrl+V` outside text inputs SHALL upload the asset and insert it as a centered active raster layer in the current session.

#### Scenario: Dropping or pasting an image onto the canvas
- **WHEN** the user drops a valid PNG file onto the canvas stage (or pastes an image via `⌘/Ctrl+V` outside text inputs)
- **THEN** the image MUST upload via the asset endpoint and append as a new active raster layer without navigating away from the session.
