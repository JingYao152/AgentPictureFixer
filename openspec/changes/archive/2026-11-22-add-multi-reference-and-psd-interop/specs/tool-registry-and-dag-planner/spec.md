# tool-registry-and-dag-planner Specification — Delta

## ADDED Requirements

### Requirement: Reference Layer Parameters on Generative Tools
`GenerateImageParams`, `ReplaceSelectionParams`, and `ReplaceBackgroundParams` in `ToolRegistry` SHALL accept an optional `reference_layer_ids` field (`list[str]`, maximum 4 items). The planner and validator SHALL reject plans referencing non-existent layer IDs or exceeding 4 reference layers before execution.

#### Scenario: Reject more than four reference layers
- **WHEN** a tool call supplies 5 `reference_layer_ids`
- **THEN** `ToolRegistry.validate_params` MUST raise a validation error before enqueuing any worker job.

#### Scenario: Reject unknown reference layer ID in plan validation
- **WHEN** a planned step specifies a `reference_layer_ids` entry absent from the current `LayerDocument`
- **THEN** plan validation MUST reject the plan without mutating the session.
