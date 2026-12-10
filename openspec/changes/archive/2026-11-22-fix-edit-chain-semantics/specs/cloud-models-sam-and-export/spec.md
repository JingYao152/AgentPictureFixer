# cloud-models-sam-and-export Delta

## MODIFIED Requirements

### Requirement: Prompt-guided region selection
The system SHALL support `select_region_by_prompt` as an asynchronous tool that computes a selection mask from a text prompt, persists the mask as an `Asset`, and commits it as the active selection for the session's current revision. The tool MUST NOT create a document revision and MUST NOT synthesize a geometric placeholder when a real segmentation provider is available.

When the selected segmentation provider accepts prompt-guided segmentation, the tool SHALL pass the prompt to that provider. When the selected provider is point-only, the tool SHALL first localize the described target on the source image using the configured vision-language model and convert the resulting bounding box into positive points for that provider. If the model cannot localize the target, the tool MUST fail with the stable `selection.grounding_failed` error and MUST NOT commit an empty mask.

#### Scenario: Prompt-guided mask is committed
- **WHEN** a user or Agent runs `select_region_by_prompt` with a prompt and no explicit mask
- **THEN** the system MUST compute the mask, persist it, and make it the active selection for the current revision.

#### Scenario: Selection is consumed by a downstream tool
- **WHEN** a downstream tool runs without an explicit mask after prompt-guided selection
- **THEN** it MUST use the committed selection mask.

#### Scenario: Point-only provider is grounded first
- **WHEN** the selected segmentation provider supports points but not text prompts
- **THEN** the tool MUST obtain the target bounding box from the vision-language model, convert it to positive points, and pass those points to the provider.

#### Scenario: Grounding cannot find the target
- **WHEN** the vision-language model cannot produce a bounding box for the described target
- **THEN** the tool MUST fail with `selection.grounding_failed` and MUST NOT commit a mask or report success.

#### Scenario: Segmentation unavailable
- **WHEN** no real segmentation provider is configured or the provider fails
- **THEN** the tool MUST fail or disclose the mock fallback and MUST NOT present the placeholder as a real selection.

## ADDED Requirements

### Requirement: OCR text layers preserve source style cues

Text layers created from OCR boxes SHALL carry style attributes derived from the source region rather than fixed defaults. The system SHALL sample the dominant text color from pixels inside the box, SHALL derive the font size from the box height within the existing `[1, 1000]` bounds, and SHALL keep the box position as the layer's canvas position. When the exact source font cannot be identified, the system SHALL use a documented fallback font family and MUST still preserve the sampled color and estimated size.

#### Scenario: Colored title keeps its color

- **WHEN** OCR creates a text layer for a gold title on a dark background
- **THEN** the text layer's `font_color` MUST approximate the sampled gold color rather than defaulting to white.

#### Scenario: Font size follows the box height

- **WHEN** OCR creates a text layer from a box whose height is much larger than the default font size
- **THEN** the text layer's `font_size` MUST scale with the box height and MUST remain within the schema bounds.

#### Scenario: Fallback font is explicit

- **WHEN** the source font cannot be identified
- **THEN** the text layer MUST use the documented fallback font family and the export MUST render it with the preserved color and size.
