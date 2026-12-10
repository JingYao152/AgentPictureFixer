## ADDED Requirements

### Requirement: Safe Brand Logo Compositing and Input Validation
Batch logo compositing SHALL normalize colorspace to 8-bit sRGB, scale proportionally within both width and height bounds, and pre-validate logo files before processing items; Brand Kit and text replacement inputs SHALL reject whitespace-only values.

#### Scenario: Corrupted logo or non-sRGB base image in batch job
- **WHEN** a batch job includes a corrupted brand logo or non-sRGB base image
- **THEN** corrupted logos log a warning and skip compositing without failing batch items, and valid logos composite cleanly in 8-bit sRGB within dual width/height bounds

### Requirement: Commercial Export Dimension Pairing and Stretch Precision
Single export requests SHALL require `target_width` and `target_height` to be specified together, and stretch mode SHALL pad/embed before cropping to guarantee exact target dimensions.

#### Scenario: Partial target dimensions rejected
- **WHEN** `SingleExportRequest` provides `target_width` without `target_height` (or vice versa)
- **THEN** schema validation fails with a validation error
