## ADDED Requirements

### Requirement: Generation honors the requested aspect ratio

The generation request's `aspect_ratio` SHALL determine the requested image dimensions when explicit width and height are absent. The provider request, the persisted candidate assets, the candidate display, and the session canvas after selection MUST agree on the resulting dimensions within rounding. An unsupported ratio MUST be rejected with a stable validation error rather than silently ignored.

#### Scenario: 16:9 generation produces 16:9 candidates

- **WHEN** a user requests generation with `aspect_ratio` 16:9 and no explicit dimensions
- **THEN** the worker MUST request 16:9 dimensions from the provider, persist candidates at that ratio, and selecting one MUST set a canvas of the same ratio

#### Scenario: Explicit dimensions take precedence

- **WHEN** a request supplies both `aspect_ratio` and explicit width and height
- **THEN** the explicit dimensions MUST be used and the resulting assets MUST match them

#### Scenario: Unsupported ratio is rejected

- **WHEN** a request supplies an aspect ratio outside the supported set
- **THEN** the system MUST reject the request before enqueueing work

### Requirement: Layer decomposition preserves unrelated layers

`decompose_layers` SHALL replace only the source layer it decomposes. Existing text layers and previously extracted object layers MUST be preserved. The repaired background MUST fill the region covered by the subject rather than leave a transparent hole.

#### Scenario: Text layer survives decomposition

- **WHEN** a document with a text layer is decomposed
- **THEN** the text layer MUST remain in the new revision

#### Scenario: Extracted object survives decomposition

- **WHEN** a document with an extracted object layer is decomposed
- **THEN** the extracted layer MUST remain in the new revision

#### Scenario: Background is repaired

- **WHEN** decomposition removes the subject from the source
- **THEN** the resulting background MUST fill the subject region from surrounding pixels

### Requirement: Mock results are never presented as real edits

When a segmentation, extraction, or decomposition task resolves to the mock provider, the system SHALL NOT present the synthetic output as a real selection or layer without disclosure. It MUST either fail the task with a stable error or persist the mock provenance and surface it persistently in the plan card, selection state, and layer metadata. A transient toast alone is insufficient.

#### Scenario: Mock selection is disclosed

- **WHEN** a selection task resolves to the mock provider and is committed
- **THEN** the selection state and any plan card MUST persistently identify the result as simulated

#### Scenario: Mock extraction is disclosed

- **WHEN** an extraction or decomposition layer is produced by the mock provider
- **THEN** the layer metadata and plan card MUST identify it as simulated rather than real

#### Scenario: Strict mode fails instead

- **WHEN** the system runs in real-only mode and no real provider serves the task
- **THEN** the task MUST fail with a stable error and MUST NOT commit a mock selection or layer
