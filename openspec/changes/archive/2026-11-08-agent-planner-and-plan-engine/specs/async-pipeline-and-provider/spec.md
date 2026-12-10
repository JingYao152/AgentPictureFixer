# async-pipeline-and-provider Delta

## ADDED Requirements

### Requirement: Plan Continuation from Worker Completion
When an ARQ tool run belongs to an execution plan, the worker SHALL advance its parent plan after the run reaches a terminal state: update the matching step by `run_id`, persist the result or failure, dispatch any newly ready steps (synchronous steps in-process, asynchronous steps through ARQ), and settle the plan only when no step remains open. The worker MUST broadcast a `plan_updated` event carrying the plan id, plan status, and per-step statuses in addition to the existing `step_completed` or `error` event. If the plan cannot be found, the worker MUST still finish the tool run and emit its existing tool-level events without failing the job.

#### Scenario: Async step completion advances the plan
- **WHEN** a worker finishes an asynchronous step whose `ToolRun.plan_id` is set
- **THEN** the worker MUST mark that step `succeeded` with its `run_id`, dispatch newly ready dependent steps, and broadcast a `plan_updated` event.

#### Scenario: Async step failure fails the plan branch
- **WHEN** an asynchronous step raises an error and its plan exists
- **THEN** the worker MUST mark the step and plan `failed`, leave dependent steps pending, and broadcast both the `error` and `plan_updated` events.

#### Scenario: Final async step settles the plan
- **WHEN** the last open step of a plan finishes successfully in the worker
- **THEN** the worker MUST settle the plan to `completed` and include that status in the `plan_updated` event.

#### Scenario: Orphaned run stays safe
- **WHEN** a worker completes a tool run whose parent plan no longer exists
- **THEN** the worker MUST complete the run and emit the existing tool-level event without raising a plan error.

### Requirement: Durable Plan Dispatch Recovery
The system SHALL persist a unique logical ToolRun and step association before attempting delivery, and SHALL periodically reconcile confirmed active plans and their ToolRuns. Queue delivery MAY be repeated with the same run identifier, but an already claimed or terminal run MUST NOT be started again. An interrupted worker attempt MUST be made visibly failed without automatically repeating an external provider call, and a late attempt MUST NOT overwrite a later result. This requirement does not guarantee exactly-once execution by an external provider.

#### Scenario: Process exits before enqueue
- **WHEN** a process exits after committing a queued ToolRun but before delivering it to ARQ
- **THEN** reconciliation MUST enqueue that same run and MUST NOT create a second logical ToolRun.

#### Scenario: Worker completion is not propagated
- **WHEN** a worker commits its terminal ToolRun status but exits before advancing its plan
- **THEN** reconciliation MUST apply the run status and advance eligible dependent steps.

#### Scenario: Plan advancement is interrupted
- **WHEN** a confirmed plan or an updated step is persisted but the process exits before dispatching a ready dependent step
- **THEN** reconciliation MUST advance the plan without repeating completed steps.

#### Scenario: Interrupted worker attempt
- **WHEN** a worker attempt exceeds the configured execution deadline without reaching a terminal state
- **THEN** the run MUST become visibly failed and the plan MUST permit an explicit retry without accepting a late result from that attempt. Expiry does not assert that the external provider call has stopped.
