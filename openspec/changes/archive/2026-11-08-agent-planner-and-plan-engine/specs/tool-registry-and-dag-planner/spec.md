# tool-registry-and-dag-planner Delta

## MODIFIED Requirements

### Requirement: LangGraph Planning and DAG Generation
The system SHALL provide a LangGraph state machine (`Plan -> Validate -> End`) that converts natural language user prompts into a structured `ExecutionPlan` containing `DAGStep` nodes. The planning node MUST use a configured planning model bound to all registered `ToolSpec` signatures (OpenAI function calling shape), passing a canvas summary (canvas size, ordered layer ids/names, active layer) with the user goal. When no planning model is configured, or the model call fails, the planner MUST fall back to the deterministic keyword planner instead of failing the request. Each generated node MUST specify a unique step identifier, tool name, validated input parameters, and upstream dependency references (`depends_on`).

#### Scenario: Multi-step prompt decomposition
- **WHEN** a user submits a composite instruction (such as "remove background, flip horizontally, and increase warmth") and a planning model is configured
- **THEN** the planning engine MUST send the goal and canvas summary to the model with all 21 tool signatures bound, and MUST generate a multi-node DAG whose steps reference registered tools and validated parameters.

#### Scenario: Single-step prompt direct plan
- **WHEN** a user submits a single-action instruction (such as "flip horizontally")
- **THEN** the planning engine MUST generate a single-node DAG and designate it for immediate auto-execution.

#### Scenario: Planner unavailable falls back deterministically
- **WHEN** the planning model is not configured or the model call raises an error
- **THEN** the engine MUST produce steps using the deterministic keyword planner and MUST return a successful plan rather than an HTTP error.

#### Scenario: Model returns unknown or invalid tools
- **WHEN** the model emits a tool call for an unregistered tool or parameters that fail schema validation
- **THEN** the plan MUST be rejected with a validation error and no step may execute.

### Requirement: Step-by-Step DAG Dispatch and Partial Failure Handling
The engine SHALL execute plan steps in readiness order. A step is ready only when every dependency has status `succeeded` and the step has no dispatched run. Synchronous tools SHALL execute in-process within 20ms, persist a new revision, mark the step `succeeded`, and immediately allow downstream steps to run. Asynchronous tools SHALL have one persistent logical ToolRun per attempt, use that run's identifier for ARQ delivery, mark the step `queued` or `running`, and pause further progress on that branch. Delivery MAY be retried with the same run identifier; a claimed or terminal run MUST NOT start again. The plan MUST remain `running` (or `queued` when every unfinished step is waiting for confirmation or an external run) until no step is still open, then settle to `completed` when all steps succeeded, `failed` when any step failed, or `cancelled` when remaining steps were cancelled. A failed step MUST block its dependents while preserving all earlier revisions.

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

#### Scenario: Execution abort on step failure
- **WHEN** a step in a multi-step plan encounters an unhandled exception or worker error
- **THEN** the engine MUST mark that step `failed`, mark the plan `failed`, halt subsequent dependent steps, and preserve all completed prior revisions.

## ADDED Requirements

### Requirement: Plan Assembly and Dependency Defaults
After planning, the engine SHALL assemble steps before validation: auto-assign missing identifiers as `step_1`…`step_N` in plan order, default a missing `depends_on` list to the immediately preceding step, preserve explicit dependencies, reject references to unknown steps and self-dependencies, reject plans over 8 steps, and run Kahn topological sorting for cycle detection. The assembled plan MUST persist the resolved dependencies and initial step statuses.

#### Scenario: Missing dependencies default to sequential order
- **WHEN** the model returns three steps without `depends_on`
- **THEN** step 1 MUST have no dependency, step 2 MUST depend on step 1, and step 3 MUST depend on step 2.

#### Scenario: Explicit dependencies survive assembly
- **WHEN** a step explicitly declares `depends_on: ["step_1", "step_2"]`
- **THEN** the assembled step MUST retain both dependencies and be ordered after both.

#### Scenario: Unknown dependency rejected
- **WHEN** a step depends on an identifier that is not part of the plan
- **THEN** validation MUST reject the plan and no step may execute.

### Requirement: Plan Lifecycle Control and Recovery
The system SHALL expose plan state as a durable, refresh-safe resource. `GET /api/sessions/{session_id}/plans` MUST return the session's recent plans, newest first, each with the persisted per-step status. Cancelling a plan MUST mark all `pending` and `waiting` steps `cancelled`, cancel still-queued `ToolRun`s where possible, and settle the plan once no step remains open. Retrying MUST reset the last `failed` step to `pending`, clear its run reference, and resume readiness-driven execution. Every plan status transition MUST be persisted and broadcast as a `plan_updated` SSE event. After a page reload, the frontend MUST restore the latest plan whose status is `pending_confirm`, `queued`, or `running` and render its persisted step statuses.

#### Scenario: Cancel remaining steps
- **WHEN** a user cancels a running plan with one succeeded step and two pending steps
- **THEN** the two pending steps MUST become `cancelled`, any queued runs for them MUST be cancelled, and the plan MUST settle to `cancelled`.

#### Scenario: Retry a failed step
- **WHEN** a plan is `failed` because one step failed
- **THEN** `POST /api/sessions/{session_id}/plans/{plan_id}/retry` MUST reset that step to `pending`, keep prior successful steps untouched, and resume execution from readiness.

#### Scenario: Refresh restores the active plan
- **WHEN** the editor reloads while a plan is `pending_confirm`, `queued`, or `running`
- **THEN** the client MUST fetch the session plans and render the latest unfinished plan with its persisted step statuses.

#### Scenario: Plan update event
- **WHEN** any step transitions or the plan settles
- **THEN** the session SSE channel MUST receive a `plan_updated` event containing the plan id, plan status, and step statuses.
