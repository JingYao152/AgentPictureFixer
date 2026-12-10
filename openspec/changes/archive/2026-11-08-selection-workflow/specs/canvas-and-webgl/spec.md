# canvas-and-webgl Delta

## ADDED Requirements

### Requirement: Brush Selection Tool and Overlay
The workspace SHALL provide a Brush tool in the floating Toolbox that paints a selection overlay directly on the canvas. The overlay SHALL render a semi-transparent fill and an animated marching-ants contour, and SHALL support paint, erase, clear, invert, and radius adjustment without mutating the layer document until the selection is applied.

#### Scenario: Activate brush tool
- **WHEN** the user selects the Brush tool from the Toolbox
- **THEN** the canvas MUST show the selection overlay and the cursor MUST reflect the current brush size.

#### Scenario: Paint and erase
- **WHEN** the user drags with the Brush tool and then drags with the Eraser mode
- **THEN** the overlay MUST add and remove mask area respectively in real time.

#### Scenario: Selection does not mutate the document
- **WHEN** the user paints, clears, or inverts a selection
- **THEN** no layer transform, color adjustment, or document history entry MUST change.

### Requirement: Selection History
The workspace SHALL maintain a selection-specific undo and redo stack independent of the document history stack, so that selection edits can be undone without reverting layer or color changes.

#### Scenario: Undo a selection stroke
- **WHEN** the user presses undo while a selection is active
- **THEN** the most recent selection edit MUST be reverted and the layer document MUST remain unchanged.

#### Scenario: Redo a selection stroke
- **WHEN** the user presses redo after undoing a selection edit
- **THEN** the reverted selection edit MUST be restored.
