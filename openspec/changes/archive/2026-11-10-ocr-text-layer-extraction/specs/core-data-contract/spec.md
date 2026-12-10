# core-data-contract Delta

## MODIFIED Requirements

### Requirement: Non-Destructive Multi-Layer Document Schema
The system SHALL provide a validated Pydantic schema hierarchy for `LayerDocument` specifying canvas width and height, active layer identifier, and an ordered array of `LayerNode` elements. Each `LayerNode` SHALL declare layer kind (`raster` or `text`), transform parameters (`x`, `y`, `scale_x`, `scale_y`, `rotation`, `flip_x`, `flip_y`, `crop`), `blend_mode` (`normal`, `multiply`, `screen`, `overlay`, or `soft_light`, defaulting to `normal`), optional `mask_asset_id` and `mask_inverted` (defaulting to `false`), and 11 bounded color adjustments (`exposure`, `contrast`, `highlights`, `shadows`, `temperature`, `tint`, `saturation`, `vibrance`, `clarity`, `vignette` within [-1.0, 1.0], and `sharpen` within [0.0, 1.0]). A `text` layer SHALL declare `text_content`, a non-empty `font_family`, a `font_size` within [1, 1000], and a `font_color` expressed as a hex or rgba color. A `raster` layer MAY declare an `asset_id`; a text layer MUST NOT require one. Each `LayerNode` MAY declare `source_hash`, a stable digest of the source material used to create a derived layer, including an extracted object or an OCR-generated text layer; it MUST round-trip through serialization unchanged and MUST be ignored when absent. OCR-generated text layers SHALL satisfy the same text-layer requirements and SHALL declare canvas-relative positions and a positive font size derived from the recognized box height.

#### Scenario: Valid LayerDocument validation and serialization
- **WHEN** a valid JSON object matching the LayerDocument schema is validated
- **THEN** the system MUST instantiate a strongly typed `LayerDocument` and serialize it back to identical JSON structure without data loss.

#### Scenario: Out-of-bounds parameter rejection
- **WHEN** a `ColorAdjustments` parameter exceeds the specified range (such as `exposure > 1.0` or `sharpen < 0.0`), an unsupported `blend_mode` is supplied, or canvas dimensions are non-positive
- **THEN** the system MUST raise a validation error and reject the document state.

#### Scenario: Extracted layer provenance round-trip
- **WHEN** a `LayerNode` carries a `source_hash`
- **THEN** serialization and deserialization MUST preserve the value, and documents created before this field existed MUST remain valid without it.

#### Scenario: Blend mode and mask fields round-trip with legacy defaults
- **WHEN** a `LayerNode` carries `blend_mode="overlay"`, `mask_asset_id`, and `mask_inverted=true`
- **THEN** serialization and deserialization MUST preserve all three fields, and legacy documents omitting them MUST default to `normal`, `null`, and `false`.

#### Scenario: OCR text layer round-trip
- **WHEN** an OCR-generated text layer carrying content, font family, font size, font color, canvas position, and `source_hash` is serialized and deserialized
- **THEN** every text attribute, position, and the provenance hash MUST be preserved exactly.

#### Scenario: Text layer round-trip
- **WHEN** a text layer with content, font family, font size, and font color is serialized and deserialized
- **THEN** every text attribute MUST be preserved exactly.

#### Scenario: Invalid text attributes rejected
- **WHEN** a text layer declares an empty font family, a font size outside [1, 1000], or an unparsable font color
- **THEN** the system MUST raise a validation error and reject the document state.
