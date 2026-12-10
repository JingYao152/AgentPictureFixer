# core-data-contract Specification — Delta

## ADDED Requirements

### Requirement: Reference Layer Role Support
`LayerNode.role` SHALL accept `"reference"` alongside `base`, `subject`, `background`, `object`, and `text`, preserving full round-trip serialization in `LayerDocument` JSONB snapshots.

#### Scenario: Reference layer round-trip
- **WHEN** a `LayerDocument` containing a layer with `role="reference"` is validated and serialized
- **THEN** the `"reference"` role MUST be preserved without validation errors.
