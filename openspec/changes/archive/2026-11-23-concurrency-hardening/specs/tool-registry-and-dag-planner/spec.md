# tool-registry-and-dag-planner Delta

## MODIFIED Requirements

### Requirement: Step-by-Step DAG Dispatch and Partial Failure Handling

The engine SHALL execute plan steps in readiness order. A step is ready only when every dependency has status `succeeded` and the step has no dispatched run. Synchronous tools SHALL execute in-process within 20ms, persist a new revision, mark the step `succeeded`, and immediately allow downstream steps to run. Asynchronous tools SHALL have one persistent logical ToolRun per attempt, use that run's identifier for ARQ delivery, mark the step `queued` or `running`, and pause further progress on that branch. At most one asynchronous step per plan MAY be in flight at a time; while any step of the plan is in flight, or while another run holds the session's execution slot, the engine SHALL NOT dispatch a step that would commit a revision. Delivery MAY be retried with the same run identifier; a claimed or terminal run MUST NOT start again. The plan MUST remain `running` (or `queued` when every unfinished step is waiting for confirmation or an external run) until no step is still open, then settle to `completed` when all steps succeeded, `failed` when any step failed, or `cancelled` when remaining steps were cancelled. A failed step MUST block its dependents while preserving all earlier revisions.

#### Scenario: Sequential step execution with SSE progress

- **WHEN** an approved multi-step plan executes
- **THEN** each step MUST update its `ToolRun`/status, broadcast a `plan_updated` event with the plan id and step statuses, and preserve the existing live tool progress events on the session SSE channel.

#### Scenario: Dependency-gated execution

- **WHEN** step B depends on step A and step A has not succeeded
- **THEN** step B MUST NOT be dispatched.

#### Scenario: Synchronous chain completes in one pass

- **WHEN** an approved plan contains only synchronous tools with sequential dependencies
- **THEN** the engine MUST execute every step in order and settle the plan to `completed`.

#### Scenario: Asynchronous step hands off and plan stays running

- **WHEN** a ready step is an asynchronous tool
- **THEN** the engine MUST create exactly one `ToolRun`, enqueue it, mark the step `queued`, and MUST NOT mark the plan `completed` until that run reaches a terminal state.

#### Scenario: Independent asynchronous branches do not race

- **WHEN** a plan contains two steps that are ready at the same time and both are asynchronous
- **THEN** only one of them MUST have an in-flight `ToolRun`, and the second MUST be dispatched only after the first reaches a terminal state.

#### Scenario: Sync step waits for an in-flight run

- **WHEN** a synchronous step becomes ready while an asynchronous run for the session is still active
- **THEN** the engine MUST leave the synchronous step undispatched and resume it after the active run reaches a terminal state.

#### Scenario: Execution abort on step failure

- **WHEN** a step in a multi-step plan encounters an unhandled exception or worker error
- **THEN** the engine MUST mark that step `failed`, mark the plan `failed`, halt subsequent dependent steps, and preserve all completed prior revisions.
