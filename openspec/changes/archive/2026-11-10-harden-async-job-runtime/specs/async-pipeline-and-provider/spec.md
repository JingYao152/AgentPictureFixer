## ADDED Requirements

### Requirement: Tool runs have a closed lifecycle

Every tool run, whether created by a plan, `/execute-tool`, or `/generate`, SHALL reach a terminal state (`succeeded`, `failed`, or `cancelled`) without manual intervention. The worker SHALL NOT automatically re-execute an interrupted attempt: an attempt that exceeds its deadline MUST become `failed` with a timeout error, and a later attempt or late provider result MUST NOT overwrite a terminal state. Each asynchronous tool SHALL declare a timeout at least as large as its worst-case execution time; a task that performs multiple provider calls SHALL be split into separate runs or configured with a deadline covering all calls.

#### Scenario: Interrupted attempt becomes failed

- **WHEN** a worker attempt is cancelled by its execution deadline or the worker process exits
- **THEN** the run MUST become `failed` with a timeout error and MUST NOT remain `running`

#### Scenario: Automatic retry cannot report success without execution

- **WHEN** a queue delivery is repeated for a run that is already claimed or terminal
- **THEN** the repeated attempt MUST NOT execute the task again and MUST NOT mark the run succeeded

#### Scenario: Late result cannot overwrite a terminal state

- **WHEN** a provider returns after the run has been failed or cancelled
- **THEN** the late result MUST be discarded and the terminal status MUST remain unchanged

#### Scenario: Long multi-call task fits its deadline

- **WHEN** a task requires multiple sequential provider calls
- **THEN** its configured deadline MUST cover the worst-case sum of those calls, or the task MUST be split into separate runs

### Requirement: Tool runs are queryable and cancellable

The system SHALL expose an owner-scoped tool-run query and cancellation endpoint. A queued run MUST be cancellable before it starts. A running run MUST accept a cancellation request, transition to `cancelled` at the next safe point, and ignore any provider result that arrives afterwards. Cancelling a plan SHALL report the real resulting status rather than reporting the plan as still running.

#### Scenario: Query a tool run

- **WHEN** the owner requests a tool run by identifier
- **THEN** the system MUST return its status, progress, error, and result metadata without exposing credentials

#### Scenario: Cancel a queued run

- **WHEN** the owner cancels a run that has not started
- **THEN** the run MUST become `cancelled` and MUST NOT execute

#### Scenario: Cancel a running run

- **WHEN** the owner cancels a running run
- **THEN** the run MUST become `cancelled` at its next safe point and the provider result produced afterwards MUST NOT modify the session

#### Scenario: Cancel a plan with a running step

- **WHEN** the owner cancels a plan whose step is running
- **THEN** the response MUST report either the cancelled terminal state or an explicit cancellation-in-progress state, and MUST NOT report the plan as normally running

### Requirement: SSE replay is bounded to actionable events

The SSE endpoint SHALL replay only runs that are queued or running, plus terminal runs recent enough to be relevant to an open editor. Historical succeeded or failed runs MUST NOT be replayed as new events, and a reconnect MUST NOT re-trigger completion or error UI for runs the client already observed.

#### Scenario: Connect with only historical runs

- **WHEN** a client connects to a session whose runs all reached a terminal state before the connection
- **THEN** the endpoint MUST NOT emit those historical runs as fresh completion or error events

#### Scenario: Connect during active work

- **WHEN** a client connects while a run is queued or running
- **THEN** the endpoint MUST replay that run's current status as a progress event

#### Scenario: Reconnect does not duplicate completion

- **WHEN** a client reconnects after already receiving a completion event
- **THEN** the reconnect snapshot MUST NOT cause the client to present the same completion again
