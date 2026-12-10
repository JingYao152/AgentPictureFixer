# cloud-models-sam-and-export Delta

## ADDED Requirements

### Requirement: Prompt-guided region selection

The system SHALL support `select_region_by_prompt` as an asynchronous tool that computes a selection mask from a text prompt using a real segmentation model, persists the mask as an `Asset`, and commits it as the active selection for the session's current revision. The tool MUST NOT create a document revision and MUST NOT synthesize a geometric placeholder when a real segmentation provider is available.

#### Scenario: Prompt-guided mask is committed

- **WHEN** a user or Agent runs `select_region_by_prompt` with a prompt and no explicit mask
- **THEN** the system MUST compute the mask, persist it, and make it the active selection for the current revision.

#### Scenario: Selection is consumed by a downstream tool

- **WHEN** a downstream tool runs without an explicit mask after prompt-guided selection
- **THEN** it MUST use the committed selection mask.

#### Scenario: Segmentation unavailable

- **WHEN** no real segmentation provider is configured or the provider fails
- **THEN** the tool MUST fail or disclose the mock fallback and MUST NOT present the placeholder as a real selection.
