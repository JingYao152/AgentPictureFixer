# studio-layout Delta

## MODIFIED Requirements

### Requirement: Running State Two-Row Progress Layout

When a task is running, the AgentBar MUST keep the prompt composer and its current draft visible and editable, and MUST display the tool display name, animated progress bar, and percentage in a dedicated status row or area that does not replace the composer. Starting or finishing a task MUST NOT discard the draft.

#### Scenario: Task running display

- **WHEN** `activeTask.status` is `"running"` or `"queued"`
- **THEN** the AgentBar MUST show the spinner icon and tool display name
- **AND** it MUST show the animated progress bar and percentage value
- **AND** the prompt composer MUST remain visible and editable.

#### Scenario: Draft survives a task starting

- **WHEN** the user has typed a draft and a task starts
- **THEN** the draft text MUST remain in the composer and MUST still be there when the task finishes.
