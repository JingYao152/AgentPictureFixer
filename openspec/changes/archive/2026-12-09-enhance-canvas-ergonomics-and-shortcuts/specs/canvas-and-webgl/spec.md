## ADDED Requirements

### Requirement: Spacebar Pan Guards and Window Blur Recovery
The canvas Spacebar hand-pan shortcut SHALL NOT activate inside editable elements, during IME composition, or while any modal dialog is open. The viewport MUST release `isSpacePressed` immediately on `window` `blur` or `document` `visibilitychange` (hidden).

#### Scenario: Spacebar ignored while Command Palette or text input is active
- **WHEN** the user presses Spacebar while a modal dialog is open or while typing in an input, textarea, select, or `contentEditable` element
- **THEN** `isSpacePressed` MUST remain `false` and the Spacebar keypress MUST NOT be hijacked for canvas panning

#### Scenario: Window blur clears stuck Spacebar state
- **WHEN** the user holds Spacebar over the canvas and switches to another OS window (`window` `blur` fires)
- **THEN** `isSpacePressed` MUST immediately reset to `false` so the canvas does not remain stuck in Hand pan mode

### Requirement: Smart Guides Alignment Snapping During Layer Drag
While dragging an unlocked layer in `Select` mode on an interactive canvas, the editor SHALL snap the dragged bounding box to artboard bounds/center and visible sibling layers within `6px / zoom` and render 1px-visual-width guide lines until drag end. Snapping MUST NOT create intermediate history entries.

#### Scenario: Layer snaps to artboard center with visible guide lines
- **WHEN** the user drags a raster or text layer within 6 screen pixels of the artboard's horizontal or vertical center
- **THEN** the layer MUST snap cleanly to the center axis and render a non-interactive guide line until drag end
- **AND** releasing the pointer MUST commit exactly one undoable transform entry at the snapped position

#### Scenario: Holding Alt bypasses Smart Guides snapping
- **WHEN** the user drags a layer near a snap target while holding `Alt` (or `Option`)
- **THEN** the layer MUST move freely without snapping and no Smart Guide lines MUST be displayed

#### Scenario: Hidden layers do not produce snap targets
- **WHEN** a sibling layer has `visible: false`
- **THEN** dragging another layer MUST NOT snap to or draw guide lines against that hidden layer
