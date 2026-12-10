## ADDED Requirements

### Requirement: Crop Tool Interaction and Application
The Crop tool SHALL let the user define a rectangular crop region directly on the canvas and apply it as a single document-mutating operation. While the Crop tool is active, pointer dragging MUST draw a visible crop rectangle bounded by the current canvas; the pending rectangle MUST be resizable or redrawable before confirmation. Confirming SHALL shrink the document canvas to the crop rectangle, translate every layer into the new origin, and clip every raster layer so no content outside the new canvas bounds is rendered. Cancelling MUST leave the document unchanged. An applied crop MUST be undoable as one history entry and MUST persist through the existing document save path.

#### Scenario: Draw and apply a crop
- **WHEN** the user selects the Crop tool, drags a rectangle on the canvas, and confirms
- **THEN** the canvas dimensions MUST equal the rectangle dimensions, all layers MUST be offset so the cropped region occupies the new canvas, and the crop MUST appear as exactly one undoable operation

#### Scenario: Cancel a pending crop
- **WHEN** the user draws a crop rectangle and presses Escape or selects cancel
- **THEN** the document MUST remain unchanged and the crop overlay MUST disappear

#### Scenario: Undo restores the pre-crop document
- **WHEN** the user presses undo after applying a crop
- **THEN** the canvas dimensions and every layer position MUST return exactly to the values before the crop

#### Scenario: Degenerate crop is rejected
- **WHEN** the user confirms a crop rectangle smaller than 1×1 pixel or entirely outside the canvas
- **THEN** the system MUST ignore the operation and keep the current document

### Requirement: Color Sampler Tool
The Color Sampler (eyedropper) tool SHALL read the rendered color at the clicked canvas position and present it as a HEX value with the equivalent RGB components. Activating the sampler and clicking MUST show the sampled color in a floating swatch; clicking the displayed value MUST copy it to the clipboard; pressing Escape or switching tools MUST dismiss the swatch. Sampling MUST NOT mutate the layer document or history.

#### Scenario: Sample a color from the canvas
- **WHEN** the user activates the Color Sampler and clicks a point on a rendered layer
- **THEN** a swatch MUST appear showing the HEX value and RGB components of the pixel under the pointer

#### Scenario: Copy the sampled value
- **WHEN** the user clicks the displayed hex value in the sampler swatch
- **THEN** the value MUST be written to the clipboard and visible confirmation MUST be shown

#### Scenario: Sampler leaves the document untouched
- **WHEN** the user samples one or more colors
- **THEN** no layer, adjustment, canvas dimension, or history entry MUST change

## MODIFIED Requirements

### Requirement: Precision ScrubberSlider Controls
The adjustment inspector SHALL provide custom ScrubberSlider components featuring a central zero resting mark, double-click to reset, Shift-key micro-stepping (0.01 precision), and drag scrubbing without using raw browser `<input type="range">` elements. The visual fill bar and the draggable thumb MUST be positioned from the same normalized progress value and MUST remain pixel-aligned at every pointer position while dragging; neither element may animate independently toward the value.

#### Scenario: Micro-stepping and center snapping
- **WHEN** the user drags a slider near the zero point
- **THEN** the slider MUST subtly snap to 0.0, and holding the Shift key MUST reduce the scrub rate for fine-grained tuning

#### Scenario: Double click reset
- **WHEN** the user double-clicks any ScrubberSlider track or label
- **THEN** the associated color parameter MUST instantly reset to its default value (0.0) with spring animation

#### Scenario: Fill and thumb stay aligned during drag
- **WHEN** the user drags a slider thumb rapidly left and right
- **THEN** the fill bar edge and the thumb center MUST remain horizontally coincident on every rendered frame, with no visible lag or drift between them

### Requirement: Client-Side Document Mutation and History Stack
The workspace SHALL execute all 12 `SYNC_DOCUMENT` operations (crop, flip, rotate, scale, move, color adjustments, opacity, visibility, reordering, deletion) in-memory in less than 20ms, maintain a branchable revision history enabling instantaneous `⌘Z` (undo) and `⇧⌘Z` (redo), and support hold-to-compare original document state. History entries MUST represent completed user operations: continuous gestures (slider dragging, layer dragging, crop-box drawing) MUST update a transient preview while in progress and commit exactly one history entry when the gesture ends. Undo after a gesture MUST return to the document state before that gesture began, not to an intermediate value.

#### Scenario: Instantaneous undo and redo
- **WHEN** the user presses `⌘Z` (or clicks Undo) after making adjustments
- **THEN** the document state MUST immediately revert to the prior revision snapshot, and pressing `⇧⌘Z` (or clicking Redo) MUST restore the undone state

#### Scenario: One history entry per slider gesture
- **WHEN** the user drags a color slider from 0.0 to 0.62 over many pointer movements and releases
- **THEN** exactly one history entry MUST be recorded for the gesture, and one undo MUST return the parameter to 0.0

#### Scenario: Preview while dragging without history churn
- **WHEN** the user is mid-drag on a slider
- **THEN** the canvas MUST render the live value, and the undo stack depth MUST remain unchanged until the pointer is released

#### Scenario: Hold-to-compare original view
- **WHEN** the user presses and holds the Compare key (or button)
- **THEN** the viewport MUST temporarily render Revision 0 (the original unedited state), and releasing the key MUST immediately restore current adjustments
