## ADDED Requirements

### Requirement: Strict Lock Ordering for Plan and ToolRun Mutations
Every database transaction locking both `ExecutionPlan` and `ToolRun` SHALL acquire `ExecutionPlan` first and `ToolRun` second (in ascending UUID order when locking multiple runs). `plan_recovery.expire_stale_runs` MUST NOT re-lock a CAS-expired `ToolRun` with `with_for_update=True` before calling `PlanService.advance_after_tool_run`, preventing PostgreSQL AB-BA deadlocks.

#### Scenario: Concurrent plan cancellation and stale-run expiry do not deadlock
- **WHEN** `PlanService.cancel_plan` and `plan_recovery.expire_stale_runs` operate on the same plan and run concurrently
- **THEN** both paths MUST acquire `ExecutionPlan` before any `ToolRun` lock (and `cancel_plan` MUST lock target `ToolRun` rows in ascending UUID order), preventing PostgreSQL AB-BA deadlock errors.

#### Scenario: Expire stale runs hands off without pre-locking ToolRun
- **WHEN** `expire_stale_runs` commits a CAS status transition to `failed` for a plan-bound `ToolRun`
- **THEN** it MUST invoke `PlanService.advance_after_tool_run` without first holding a `FOR UPDATE` lock on that `ToolRun`.

### Requirement: Lightweight Recent Revision Summary Loading
When constructing planner or observation canvas context, `plan_svc` SHALL query only the lightweight metadata columns (`id`, `revision_number`, `action_summary`, `created_at`) of the most recent 5 revisions (`ORDER BY revision_number DESC LIMIT 5`) and MUST NOT load full historical `Revision.document` JSONB payloads.

#### Scenario: Canvas context loads only 5 lightweight revision summaries
- **WHEN** a session has 50 historical revisions with large `LayerDocument` JSONB payloads and `plan_svc` builds canvas context
- **THEN** the recent-revisions query MUST fetch at most 5 rows and MUST NOT select `Revision.document` for historical rows.

## MODIFIED Requirements

### Requirement: Step-by-Step DAG Dispatch and Partial Failure Handling
The engine SHALL execute ready plan steps iteratively in a `while` loop without tail recursion. Consecutive ready `SYNC_DOCUMENT` steps SHALL execute in one transaction (with per-step savepoints preserving earlier revisions on failure) and publish `revision_updated` after commit. Ready `ASYNC_WORKER` steps SHALL create one `ToolRun`, commit, enqueue, and exit the loop immediately; at most one async step per plan or session MAY be in flight at a time, and no revision-writing step MAY dispatch while any run is active.

#### Scenario: Sequential step execution with SSE progress
- **WHEN** an approved multi-step plan executes
- **THEN** each step MUST update its `ToolRun`/status, broadcast a `plan_updated` event with the plan id and step statuses, and preserve the existing live tool progress events on the session SSE channel.

#### Scenario: Dependency-gated execution
- **WHEN** step B depends on step A and step A has not succeeded
- **THEN** step B MUST NOT be dispatched.

#### Scenario: Synchronous chain completes in one pass
- **WHEN** an approved plan contains only synchronous tools with sequential dependencies
- **THEN** `advance_plan` MUST execute every step iteratively inside a `while` loop without tail recursion in a single transaction, publish `revision_updated` for each committed revision in order, and settle the plan to `completed`.

#### Scenario: Asynchronous step hands off and plan stays running
- **WHEN** a ready step is an asynchronous tool
- **THEN** the engine MUST create exactly one `ToolRun`, enqueue it, mark the step `queued`, exit the iterative loop immediately, and MUST NOT mark the plan `completed` until that run reaches a terminal state.

#### Scenario: Independent asynchronous branches do not race
- **WHEN** a plan contains two steps that are ready at the same time and both are asynchronous
- **THEN** only one of them MUST have an in-flight `ToolRun`, and the second MUST be dispatched only after the first reaches a terminal state.

#### Scenario: Sync step waits for an in-flight run
- **WHEN** a synchronous step becomes ready while an asynchronous run for the session is still active
- **THEN** the engine MUST leave the synchronous step undispatched and resume it after the active run reaches a terminal state.

#### Scenario: Execution abort on step failure
- **WHEN** a step in a multi-step plan encounters an unhandled exception or worker error
- **THEN** the engine MUST roll back only the failing step (via savepoint for batched sync steps), mark that step and the plan `failed`, halt subsequent dependent steps, and preserve all completed prior revisions.
