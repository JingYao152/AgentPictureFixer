## ADDED Requirements

### Requirement: Transform gestures commit to the document

When the user finishes dragging, scaling, or rotating a layer with the bounding-box transformer, the workspace SHALL write the resulting position, scale, and rotation back into the `LayerDocument`. The committed transform MUST appear as exactly one undoable history entry, and an undo after the gesture MUST restore the transform from before the gesture. A refresh after the commit MUST preserve the transform.

#### Scenario: Finishing a scale gesture persists scale

- **WHEN** the user drags a corner handle and releases
- **THEN** the layer's `scale_x` and `scale_y` MUST be written to the document and one history entry MUST be recorded

#### Scenario: Finishing a rotation gesture persists rotation

- **WHEN** the user rotates a layer with the transformer and releases
- **THEN** the layer's `rotation` MUST be written to the document and one history entry MUST be recorded

#### Scenario: Undo restores the pre-gesture transform

- **WHEN** the user presses undo after a transform gesture
- **THEN** position, scale, and rotation MUST return to the values before the gesture

#### Scenario: Refresh preserves the transform

- **WHEN** the document is saved after a transform gesture and the page is reloaded
- **THEN** the layer MUST render with the committed transform

### Requirement: Compare restores the original document

Holding the Compare control SHALL temporarily render the document as it existed at Revision 0, including layer set, geometry, text, crop, and color adjustments. Releasing it MUST restore the current document immediately. Compare MUST NOT mutate the document or add history entries.

#### Scenario: Compare restores all layers and geometry

- **WHEN** the user holds Compare after adding, moving, scaling, or deleting layers
- **THEN** the viewport MUST show the Revision 0 layer set, geometry, and colors

#### Scenario: Compare restores text layers

- **WHEN** the current document contains text layers that did not exist at Revision 0
- **THEN** Compare MUST hide them and show the original text layers

#### Scenario: Release restores current state

- **WHEN** the user releases Compare
- **THEN** the current document MUST be rendered again with no history change

### Requirement: Crop offers aspect-ratio presets

The Crop tool SHALL offer aspect-ratio presets 1:1, 4:5, 9:16, and 16:9 in addition to freeform selection. While a preset is active, dragging or resizing the crop rectangle MUST preserve the selected ratio within whole-pixel rounding. Applying the crop MUST use the rectangle actually shown.

#### Scenario: Apply a square crop preset

- **WHEN** the user selects 1:1 and draws a crop rectangle
- **THEN** the rectangle MUST remain square while being drawn and the applied canvas MUST be square within rounding

#### Scenario: Preset switch keeps the rectangle valid

- **WHEN** the user switches from freeform to a preset with an existing rectangle
- **THEN** the rectangle MUST be adjusted to the preset ratio and remain inside the canvas

#### Scenario: Freeform remains available

- **WHEN** the user selects freeform
- **THEN** the crop rectangle MUST be resizable without a fixed ratio

### Requirement: Asset blurhash reaches the canvas

The session payload used by the editor SHALL include each referenced layer asset's identifier and blurhash when available. While the full asset loads, the canvas SHALL render the decoded blurhash placeholder and then cross-fade to the full image.

#### Scenario: Placeholder appears before the full asset

- **WHEN** a layer references an asset with a blurhash
- **THEN** the canvas MUST render the placeholder immediately and replace it when the full image arrives

#### Scenario: Missing blurhash degrades gracefully

- **WHEN** an asset has no blurhash
- **THEN** the canvas MUST render the layer once the full image loads without error
