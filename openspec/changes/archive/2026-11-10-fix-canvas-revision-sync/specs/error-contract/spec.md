## ADDED Requirements

### Requirement: Revision conflicts carry stable codes

A rejected revision write SHALL return a stable error code `session.revision_conflict` with `params` containing the expected base revision and the current revision. A worker run whose result cannot be applied to a newer revision SHALL emit `job.revision_conflict` with the same parameters. These codes SHALL be part of the single error catalogue and localizable by the client.

#### Scenario: Session conflict is localizable

- **WHEN** a `PATCH /api/sessions/{session_id}` document update is rejected because the base revision is stale
- **THEN** the response MUST include `error_code: "session.revision_conflict"` and `params` with the expected and current revision numbers

#### Scenario: Worker conflict is localizable

- **WHEN** a worker cannot apply its result because the session advanced
- **THEN** the emitted error event and the persisted run MUST carry `job.revision_conflict` with the expected and current revision numbers
