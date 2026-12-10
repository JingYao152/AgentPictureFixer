# error-contract Delta

## MODIFIED Requirements

### Requirement: Revision conflicts carry stable codes

A rejected revision write SHALL return a stable error code `session.revision_conflict` with `params` containing the expected base revision and the current revision. A worker run whose result cannot be applied to a newer revision SHALL emit `job.revision_conflict` with the same parameters, plus `produced_asset_ids` listing any assets the run registered before the conflict. These codes SHALL be part of the single error catalogue and localizable by the client.

#### Scenario: Session conflict is localizable

- **WHEN** a `PATCH /api/sessions/{session_id}` document update is rejected because the base revision is stale
- **THEN** the response MUST include `error_code: "session.revision_conflict"` and `params` with the expected and current revision numbers

#### Scenario: Worker conflict is localizable

- **WHEN** a worker cannot apply its result because the session advanced
- **THEN** the emitted error event and the persisted run MUST carry `job.revision_conflict` with the expected and current revision numbers

#### Scenario: Worker conflict reports produced assets

- **WHEN** a worker produced one or more assets before its revision commit was rejected
- **THEN** `params.produced_asset_ids` MUST list those asset ids so the client can offer to apply them to the latest revision.

## ADDED Requirements

### Requirement: Execution admission rejection carries a stable code

A submission rejected because the session already has a queued or running asynchronous run SHALL return `session.execution_in_progress` with `params` containing `active_run_id` and `tool_name`. The code SHALL be declared in the error catalogue and resolved to localized text by the client.

#### Scenario: Busy session rejection is localizable

- **WHEN** the client submits an asynchronous tool while another run holds the session
- **THEN** the response MUST include `error_code: "session.execution_in_progress"` and `params.active_run_id`

#### Scenario: Busy session rejection names the active task

- **WHEN** the interface renders that rejection
- **THEN** it MUST show the localized message and identify the active task by its tool name.
