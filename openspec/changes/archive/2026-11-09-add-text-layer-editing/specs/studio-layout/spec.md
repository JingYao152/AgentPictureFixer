# studio-layout Delta

## ADDED Requirements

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
