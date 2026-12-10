# core-data-contract Delta

## MODIFIED Requirements

### Requirement: Non-Destructive Multi-Layer Document Schema

The system SHALL provide a validated Pydantic schema hierarchy for `LayerDocument` specifying canvas width and height, active layer identifier, and an ordered array of `LayerNode` elements. Each `LayerNode` SHALL declare layer kind (`raster` or `text`), transform parameters (`x`, `y`, `scale_x`, `scale_y`, `rotation`, `flip_x`, `flip_y`, `crop`), and 11 bounded color adjustments (`exposure`, `contrast`, `highlights`, `shadows`, `temperature`, `tint`, `saturation`, `vibrance`, `clarity`, `vignette` within [-1.0, 1.0], and `sharpen` within [0.0, 1.0]). A `text` layer SHALL declare `text_content`, a non-empty `font_family`, a `font_size` within [1, 1000], and a `font_color` expressed as a hex or rgba color. A `raster` layer MAY declare an `asset_id`; a text layer MUST NOT require one.

#### Scenario: Valid LayerDocument validation and serialization

- **WHEN** a valid JSON object matching the LayerDocument schema is validated
- **THEN** the system MUST instantiate a strongly typed `LayerDocument` and serialize it back to identical JSON structure without data loss.

#### Scenario: Out-of-bounds parameter rejection

- **WHEN** a `ColorAdjustments` parameter exceeds the specified range (such as `exposure > 1.0` or `sharpen < 0.0`) or canvas dimensions are non-positive
- **THEN** the system MUST raise a validation error and reject the document state.

#### Scenario: Text layer round-trip

- **WHEN** a text layer with content, font family, font size, and font color is serialized and deserialized
- **THEN** every text attribute MUST be preserved exactly.

#### Scenario: Invalid text attributes rejected

- **WHEN** a text layer declares an empty font family, a font size outside [1, 1000], or an unparsable font color
- **THEN** the system MUST raise a validation error and reject the document state.
