# tool-registry-and-dag-planner Delta

## ADDED Requirements

### Requirement: Selection-editing tools carry the removal intent

`EraseSelectionParams` SHALL accept an optional `prompt` describing what to remove or how the fill should look. `ReplaceSelectionParams` SHALL continue to require its `prompt`. When the planner builds an `erase_selection` or `replace_selection` step from a user instruction that names the target, it SHALL populate that step's `prompt` with the user's intent rather than dropping it.

The worker SHALL pass the resolved prompt to the inpainting provider. When no prompt is supplied, the worker SHALL use a neutral object-removal instruction and MUST NOT fall back to a generic no-op such as `"seamless inpaint"`.

#### Scenario: Planner propagates the user's target description

- **WHEN** the user asks to remove a named object and the plan contains an `erase_selection` step
- **THEN** that step's `prompt` MUST contain the user's description of the object or the removal intent.

#### Scenario: Worker uses the step prompt

- **WHEN** `erase_selection` executes with a prompt
- **THEN** the worker MUST pass that prompt to the inpainting provider instead of a fixed default.

#### Scenario: Missing prompt stays honest

- **WHEN** `erase_selection` executes without a prompt
- **THEN** the worker MUST use a neutral object-removal instruction and MUST NOT claim the selection was semantically removed without provider evidence.
