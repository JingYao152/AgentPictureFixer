# async-pipeline-and-provider Delta

## ADDED Requirements

### Requirement: Session-scoped Asynchronous Execution Admission

The system SHALL allow at most one queued or running asynchronous tool run per editing session, regardless of whether the run was submitted directly, by a plan step, or by an external MCP client. A submission that arrives while another run holds the session SHALL be rejected without creating a `ToolRun`; the rejection SHALL use the stable code `session.execution_in_progress` and SHALL carry the active run id and tool name in `params`. The admission slot SHALL be released when the active run reaches a terminal state.

#### Scenario: First submission is admitted

- **WHEN** a session has no queued or running asynchronous run and the user submits one
- **THEN** the system MUST create and enqueue the run and return HTTP 202.

#### Scenario: Second submission is rejected while a run is active

- **WHEN** a session already has a queued or running asynchronous run and another submission arrives
- **THEN** the system MUST return HTTP 409 with `error_code: "session.execution_in_progress"`, include `active_run_id` and `tool_name` in `params`, and MUST NOT create a second `ToolRun`.

#### Scenario: Slot frees after a terminal state

- **WHEN** the active run succeeds, fails, or is cancelled
- **THEN** the next submission for that session MUST be admitted.

### Requirement: Queued Run Announcement

An admitted run SHALL become observable as `queued` before the worker claims it. The session event stream SHALL deliver a `run_queued` event carrying the session id, run id, and tool name, and reconnect snapshots SHALL continue to include queued runs. A `run_queued` event for a given run MUST precede that run's first `progress` event.

#### Scenario: Connected client sees the queued state

- **WHEN** a client submits a run while subscribed to the session event stream
- **THEN** it MUST receive a `run_queued` event for that run before any progress event for it.

#### Scenario: Reconnect shows the queued run

- **WHEN** a client reconnects while a run is still queued
- **THEN** the snapshot replay MUST include that run with status `queued`.

### Requirement: Conflict Artifact Recovery

When a worker cannot apply its result because the session advanced past the run's base revision, the produced assets SHALL remain registered and reachable, and the persisted run plus the emitted error event SHALL include their identifiers under `produced_asset_ids`. The run MUST still be reported as failed, and no revision SHALL be written from the stale document.

#### Scenario: Produced asset survives a revision conflict

- **WHEN** a run produces an asset but its revision commit is rejected because the session advanced
- **THEN** the asset record MUST remain in storage and the failure MUST report its id in `produced_asset_ids`.

#### Scenario: Recovery applies to the latest revision

- **WHEN** the client uses a reported `produced_asset_ids` entry after a conflict
- **THEN** it MUST be able to mount that asset on the session's latest revision without re-running the provider.
