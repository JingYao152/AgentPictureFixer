# core-data-contract Delta

## MODIFIED Requirements

### Requirement: Non-Destructive Multi-Layer Document Schema

The system SHALL provide a validated Pydantic schema hierarchy for `LayerDocument` specifying canvas width and height, active layer identifier, and an ordered array of `LayerNode` elements. Each `LayerNode` SHALL declare layer kind (`raster` or `text`), transform parameters (`x`, `y`, `scale_x`, `scale_y`, `rotation`, `flip_x`, `flip_y`, `crop`), and 11 bounded color adjustments (`exposure`, `contrast`, `highlights`, `shadows`, `temperature`, `tint`, `saturation`, `vibrance`, `clarity`, `vignette` within [-1.0, 1.0], and `sharpen` within [0.0, 1.0]). Each `LayerNode` MAY declare `source_hash`, a stable digest of the source layer and mask used to create an extracted layer; it MUST round-trip through serialization unchanged and MUST be ignored when absent.

#### Scenario: Valid LayerDocument validation and serialization

- **WHEN** a valid JSON object matching the LayerDocument schema is validated
- **THEN** the system MUST instantiate a strongly typed `LayerDocument` and serialize it back to identical JSON structure without data loss.

#### Scenario: Out-of-bounds parameter rejection

- **WHEN** a `ColorAdjustments` parameter exceeds the specified range (such as `exposure > 1.0` or `sharpen < 0.0`) or canvas dimensions are non-positive
- **THEN** the system MUST raise a validation error and reject the document state.

#### Scenario: Extracted layer provenance round-trip

- **WHEN** a `LayerNode` carries a `source_hash`
- **THEN** serialization and deserialization MUST preserve the value, and documents created before this field existed MUST remain valid without it.
