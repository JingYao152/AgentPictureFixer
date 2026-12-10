## ADDED Requirements

### Requirement: Editor gap errors carry stable codes

Unrecognized edit instructions, locked-layer mutations, and rejected mock-source operations SHALL each carry a distinct stable error code from the single catalogue: `plan.instruction_unrecognized`, `layer.locked`, and `task.mock_source_rejected`. The codes SHALL be returned on the API response and on any SSE error event, with structured `params`.

#### Scenario: Unrecognized instruction is localizable

- **WHEN** the planner cannot map an edit instruction to a tool
- **THEN** the response MUST include `plan.instruction_unrecognized` and the original instruction in `params`

#### Scenario: Locked layer error is localizable

- **WHEN** an operation targets a locked layer
- **THEN** the response MUST include `layer.locked` and the layer identifier in `params`

#### Scenario: Mock rejection is localizable

- **WHEN** a selection or extraction task is rejected because only a mock provider is available
- **THEN** the error MUST include `task.mock_source_rejected` and the task name in `params`
