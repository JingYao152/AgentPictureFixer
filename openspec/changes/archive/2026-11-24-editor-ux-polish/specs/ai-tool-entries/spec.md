# ai-tool-entries Delta

## MODIFIED Requirements

### Requirement: Execution feedback and duplicate prevention

The AI tool surface SHALL use the existing session event stream for progress and completion, and SHALL show localized errors from the shared error envelope. While a queued or running task is active, or while a submission is pending, the surface SHALL NOT allow another submission. An accepted submission SHALL present the run as queued immediately from the 202 response, without waiting for the first worker progress event. A submission rejected because another run holds the session SHALL render the localized `session.execution_in_progress` message and identify the active tool.

#### Scenario: Active task blocks duplicate submission

- **WHEN** a queued or running tool task exists
- **THEN** every AI entry's run action MUST be disabled until it reaches a terminal state.

#### Scenario: Pending submission blocks duplicate clicks

- **WHEN** an execute-tool request is in flight
- **THEN** the run actions MUST be disabled until the request settles.

#### Scenario: Error is shown in the panel

- **WHEN** an execute-tool request fails with the shared error envelope
- **THEN** the panel MUST show the localized error message
- **AND** the run actions MUST become available again after the failure.

#### Scenario: Progress remains in the Agent Bar

- **WHEN** a directly submitted task emits progress events
- **THEN** the existing Agent Bar MUST display the progress
- **AND** the panel MUST NOT render a second progress bar.

#### Scenario: Accepted submission shows queued immediately

- **WHEN** an execute-tool request returns 202 while the worker has not started the run
- **THEN** the interface MUST show the run as queued before any progress event arrives.

#### Scenario: Busy session rejection explains the active task

- **WHEN** the server rejects a submission with `session.execution_in_progress`
- **THEN** the panel MUST show the localized message, name the active tool, and keep its run actions disabled until that task settles.
