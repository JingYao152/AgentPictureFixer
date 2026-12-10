# cloud-models-sam-and-export Delta

## ADDED Requirements

### Requirement: Tool-created text layers export

The composite exporter SHALL render text layers created or edited through the text tools with their configured content, font, size, color, opacity, and transform. Batch export revisions containing such text layers SHALL use the same fidelity path as single export.

#### Scenario: Single export includes tool-created text

- **WHEN** a document containing a tool-created text layer is exported
- **THEN** the composite MUST render the text with its configured content, font, size, color, opacity, and transform.

#### Scenario: Batch export includes text layers

- **WHEN** a batch export includes revisions containing tool-created text layers
- **THEN** every packaged image MUST satisfy the same text rendering fidelity rules as single export.
