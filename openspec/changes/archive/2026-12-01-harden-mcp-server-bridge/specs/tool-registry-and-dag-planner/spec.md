## ADDED Requirements

### Requirement: Strict Schema Contract on Text Replacement Tool
`ReplaceTextRegionParams` SHALL enforce `ConfigDict(extra="forbid")`, type `mask_asset_id` as `uuid.UUID | None`, and reject whitespace-only `font_family` values when provided.

#### Scenario: Unknown fields or invalid mask UUID or blank font_family rejected
- **WHEN** a caller submits `replace_text_region` with an unknown parameter, a non-UUID `mask_asset_id`, or `font_family="   "`
- **THEN** Pydantic parameter validation MUST reject the payload with a validation error before execution or enqueueing.
