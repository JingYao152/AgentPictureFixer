# tool-registry-and-dag-planner Specification

## Purpose

Defines the unified 28-tool registry contract and the LangGraph multi-step DAG planning and execution engine with topological validation, cycle detection, and human-in-the-loop confirmation.

## Requirements

### Requirement: Unified 21 ToolRegistry Architecture
The system SHALL provide a centralized `ToolRegistry` housing typed `ToolSpec` definitions for all 28 editing tools (17 `SYNC_DOCUMENT` operations and 11 `ASYNC_WORKER` operations). Each `ToolSpec` MUST specify a tool name, description, execution mode (`SYNC_DOCUMENT` or `ASYNC_WORKER`), and a Pydantic v2 argument validation schema. The synchronous registry SHALL include `add_text_layer`, `update_text_layer`, `revert_revision`, `set_blend_mode`, and `apply_layer_mask`. The asynchronous registry SHALL include `relight` and `upscale` so the existing worker handlers are reachable.

#### Scenario: Tool registration and argument schema retrieval
- **WHEN** a client or planning agent queries `ToolRegistry.get_spec(tool_name)`
- **THEN** the system MUST return the registered `ToolSpec` including its parameter schema and execution mode without dynamic branching.

#### Scenario: Invalid tool argument rejection
- **WHEN** tool invocation parameters fail Pydantic model validation (such as out-of-range color adjustment, unsupported blend mode, or invalid crop dimensions)
- **THEN** the registry validator MUST raise a validation exception and reject execution before mutating document or queue state.

#### Scenario: Text layer tools are registered
- **WHEN** a client or planning agent queries the registry for `add_text_layer` or `update_text_layer`
- **THEN** both MUST exist with `SYNC_DOCUMENT` mode and a parameter schema covering text content, font family, font size, and font color.

#### Scenario: Text update rejects a raster layer
- **WHEN** `update_text_layer` targets a layer whose kind is `raster`
- **THEN** execution MUST be rejected before any document mutation.

#### Scenario: Blend mode and layer mask tools are registered
- **WHEN** a client or planning agent queries the registry for `set_blend_mode` or `apply_layer_mask`
- **THEN** both MUST exist with `SYNC_DOCUMENT` mode, validate `blend_mode` or `mask_asset_id`/`clear`/`inverted` parameters, and mutate the target layer non-destructively.

#### Scenario: Relight and upscale are registered
- **WHEN** a client or planning agent inspects the registry
- **THEN** `relight` and `upscale` MUST exist with `ASYNC_WORKER` mode and validated parameter schemas.

#### Scenario: Revision revert tool is registered
- **WHEN** a client or planning agent queries the registry for `revert_revision`
- **THEN** it MUST exist with `SYNC_DOCUMENT` mode and an optional non-negative `target_revision_number` parameter.

### Requirement: LangGraph Planning and DAG Generation
The system SHALL provide a LangGraph state machine (`Plan -> Validate -> End`) that converts natural language user prompts into a structured `ExecutionPlan` containing `DAGStep` nodes or a conversational outcome. The planning node MUST use a configured planning model bound to all registered `ToolSpec` signatures (OpenAI function calling shape), passing a rich canvas summary (canvas size, ordered layer ids/names/roles, layer transforms, non-zero color adjustment values, text layer attributes up to 120 characters, active selection status, active layer, and recent revision summaries) alongside recent conversation history and the user goal. When no planning model is configured, or the model call fails (`unavailable`), the planner MUST fall back to the deterministic keyword planner instead of failing the request, provided the instruction maps to a registered tool through a deterministic rule. When the model explicitly returns a conversational reply without tool calls (`reply`), the planner MUST NOT invoke deterministic fallback. When the instruction is out of domain (`unsupported`) or deterministic fallback cannot map it, `POST /api/sessions/{session_id}/plans` MUST fail with `plan.instruction_unrecognized` and MUST NOT synthesize a text-to-image step. Each generated node MUST specify a unique step identifier, tool name, validated input parameters, and upstream dependency references (`depends_on`).

#### Scenario: Multi-step prompt decomposition
- **WHEN** a user submits a composite instruction (such as "remove background, flip horizontally, and increase warmth") and a planning model is configured
- **THEN** the planning engine MUST send the goal and canvas summary to the model with all 26 tool signatures bound, and MUST generate a multi-node DAG whose steps reference registered tools and validated parameters.

#### Scenario: Single-step prompt direct plan
- **WHEN** a user submits a single-action instruction (such as "flip horizontally")
- **THEN** the planning engine MUST generate a single-node DAG and designate it for immediate auto-execution.

#### Scenario: Planner unavailable falls back deterministically
- **WHEN** the planning model is not configured or the model call raises an error, and the instruction maps to a deterministic rule
- **THEN** the engine MUST produce steps using the deterministic keyword planner and MUST return a successful plan rather than an HTTP error.

#### Scenario: Planner unavailable rejects unrecognized instructions
- **WHEN** the planning model is not configured or the model call raises an error, and no deterministic rule matches the instruction
- **THEN** the engine MUST fail with `plan.instruction_unrecognized` and MUST NOT enqueue generation or any other tool.

#### Scenario: Model returns unknown or invalid tools
- **WHEN** the model emits a tool call for an unregistered tool or parameters that fail schema validation
- **THEN** the plan MUST be rejected with a validation error and no step may execute.

#### Scenario: Text instruction produces a text tool step
- **WHEN** a user asks to add or edit text on the canvas and a planning model is configured
- **THEN** the generated plan MUST use `add_text_layer` or `update_text_layer` with validated parameters.

#### Scenario: Text layer content is visible to the planner
- **WHEN** the canvas contains a text layer
- **THEN** the canvas summary MUST include its text content, truncated to a bounded length, so the planner can target the correct layer.

#### Scenario: Canvas summary exposes current transforms, adjustments, and text
- **WHEN** the canvas contains layers with non-zero color adjustments, transforms, or text content
- **THEN** the canvas summary MUST include those current values and recent revision summaries so the planner can compute incremental edits and target the right layer or revision.

### Requirement: Strict DAG Plan Validation and Guardrails
Before execution, the engine SHALL validate the generated DAG against strict constraints:
1. All referenced tools MUST exist in `ToolRegistry`.
2. Input parameters MUST pass Pydantic schema validation.
3. The graph MUST be strictly acyclic (no circular dependencies).
4. The total step count MUST NOT exceed 8 steps.
5. The steps MUST be ordered into a valid topological execution sequence.
6. Any `erase_selection` or `replace_selection` step without an explicit `mask_asset_id` MUST either have an active committed selection in the session or depend on an upstream `select_region_by_prompt` step in the same plan.

#### Scenario: Cyclic dependency rejection
- **WHEN** a generated plan contains a circular dependency (such as step A depending on step B, and step B depending on step A)
- **THEN** the validator MUST mark the plan `failed`, reject execution, and report a cycle detection error.

#### Scenario: Step count limit enforcement
- **WHEN** a plan contains more than 8 steps
- **THEN** the validator MUST reject the plan with a step limit overflow error.

#### Scenario: Selection-editing step chained after prompt selection passes validation
- **WHEN** a plan contains `select_region_by_prompt` followed by `erase_selection` or `replace_selection` without an explicit `mask_asset_id`
- **THEN** DAG validation MUST accept the plan so the downstream step can consume the mask produced by the upstream step.

#### Scenario: Selection-editing step without mask, active selection, or upstream selection fails validation
- **WHEN** a plan contains `erase_selection` or `replace_selection` with `mask_asset_id: null`, no active session selection exists, and no upstream `select_region_by_prompt` dependency is present
- **THEN** DAG validation MUST reject the plan before execution.

### Requirement: Human-in-the-Loop (HITL) Execution Confirmation
For plans containing more than 1 step, the system MUST pause execution in state `pending_confirm` and return or broadcast a plan proposal. The frontend `AgentBar` SHALL render the spring-animated `PlanReviewCard` displaying the proposed DAG steps, input arguments, and dependencies. The plan SHALL NOT execute until an authorized user sends confirmation via `POST /api/sessions/{session_id}/plans/{plan_id}/confirm`. Single-step plans SHALL execute immediately without pause.

#### Scenario: Multi-step plan confirmation gate
- **WHEN** a plan with 2 or more steps is validated
- **THEN** the system MUST set plan status to `pending_confirm`, emit a `plan_proposed` event via SSE, and wait for client confirmation.

#### Scenario: Client confirmation triggers plan execution
- **WHEN** the user approves the proposed plan in `PlanReviewCard` and sends `POST /api/sessions/{session_id}/plans/{plan_id}/confirm`
- **THEN** the engine MUST transition plan status to `running` and begin topological DAG step execution.

#### Scenario: Single-step auto execution
- **WHEN** a plan with exactly 1 step is validated
- **THEN** the system MUST immediately transition to execution without requiring manual user confirmation.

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

### Requirement: Asynchronous tool execution completeness
Every tool registered with execution mode `ASYNC_WORKER` SHALL have an explicit worker execution path that produces a document, selection, or asset result. A tool without an execution path MUST fail with a stable error and MUST NOT report success. A tool whose result is a selection only MAY persist selection state without creating a document revision.

#### Scenario: Registered asynchronous tool executes
- **WHEN** any registered `ASYNC_WORKER` tool is dispatched
- **THEN** the worker MUST execute its explicit handler and persist the produced result.

#### Scenario: Unhandled asynchronous tool fails
- **WHEN** an `ASYNC_WORKER` tool has no explicit handler
- **THEN** the run MUST fail with a stable error code and MUST NOT emit a success event.

#### Scenario: Selection-only tool
- **WHEN** `select_region_by_prompt` completes
- **THEN** it MUST persist a mask asset and selection state for the current revision without creating a new revision.

#### Scenario: Object extraction is idempotent
- **WHEN** `extract_object_to_layer` is repeated for the same source layer and mask in the same revision
- **THEN** the worker MUST return the existing extracted layer and MUST NOT create a duplicate layer.

#### Scenario: Extraction inherits source appearance
- **WHEN** an object is extracted to a new layer
- **THEN** the new layer MUST inherit the source layer's transform, opacity, and color adjustments.

#### Scenario: Extraction rejects a non-raster source
- **WHEN** the source layer is a text layer or has no asset
- **THEN** extraction MUST fail without creating a layer.

#### Scenario: Outpaint respects document limits
- **WHEN** target dimensions multiplied by the requested scale exceed the document canvas maximum
- **THEN** the run MUST fail validation without modifying the document.

### Requirement: Asynchronous tool dispatch validation
The execute-tool API SHALL accept only tools registered with `ASYNC_WORKER` mode and SHALL validate `input_params` against the tool's Pydantic schema before creating a `ToolRun` or enqueueing a job. Unknown tools, synchronous tools, and invalid parameters MUST be rejected with a stable validation error and MUST NOT enqueue work. When `erase_selection` or `replace_selection` is dispatched directly without an explicit `mask_asset_id` and the session has no active committed selection for the current revision, the endpoint MUST reject the request with `selection.required` (HTTP 422) and MUST NOT enqueue work.

#### Scenario: Unknown or synchronous tool rejected
- **WHEN** a client submits an unregistered tool name or a `SYNC_DOCUMENT` tool to the execute-tool endpoint
- **THEN** the request MUST be rejected before any ToolRun or queue entry is created.

#### Scenario: Invalid parameters rejected
- **WHEN** `input_params` fail the ToolSpec schema
- **THEN** the request MUST return a stable validation error and MUST NOT enqueue work.

#### Scenario: Valid asynchronous tool enqueued
- **WHEN** a registered `ASYNC_WORKER` tool receives valid parameters
- **THEN** the system MUST persist one ToolRun and enqueue it with the run id as the job id.

#### Scenario: Direct selection edit without active selection rejected
- **WHEN** a client calls `POST /api/sessions/{session_id}/execute-tool` for `erase_selection` or `replace_selection` without `mask_asset_id` and no active selection exists
- **THEN** the endpoint MUST return HTTP 422 with `error_code: "selection.required"` and MUST NOT create a `ToolRun`.

### Requirement: Declared tool parameters take effect

Every parameter declared in a `ToolSpec` or plan request schema SHALL either affect execution or be removed from the contract. In particular, `layer_id` on background removal, region selection, and extraction SHALL select the named layer; `source_asset_id` on decomposition SHALL select the named asset; `base_revision_id` on plan creation SHALL either constrain execution or be removed; and `modified_steps` on plan confirmation SHALL either be applied or be removed. Locked layers MUST NOT be deleted, reordered, hidden, or have their opacity changed by either the user or the Agent.

#### Scenario: layer_id selects the layer

- **WHEN** a background-removal or extraction request names a `layer_id`
- **THEN** the worker MUST operate on that layer rather than falling back to the active or first layer

#### Scenario: source_asset_id selects the asset

- **WHEN** a decomposition request names a `source_asset_id`
- **THEN** the worker MUST decompose that asset

#### Scenario: Ignored contract fields are removed

- **WHEN** a plan request field cannot affect execution
- **THEN** the field MUST be removed from the API schema rather than accepted and silently discarded

#### Scenario: Locked layer is protected

- **WHEN** a delete, reorder, visibility, or opacity operation targets a locked layer
- **THEN** the operation MUST be rejected with a stable locked-layer error

### Requirement: Failed plans expose a reason

A failed plan SHALL expose a human-readable and localizable failure reason in its persisted state and API response, and the plan card SHALL display it. Plan error state MUST survive a refresh.

#### Scenario: Plan failure shows a reason

- **WHEN** a plan fails because a step failed
- **THEN** the plan response MUST include the failing step and a localizable reason, and the plan card MUST display it

#### Scenario: Failure reason survives refresh

- **WHEN** the user reloads after a plan failed
- **THEN** the restored plan card MUST still show the failure reason

### Requirement: Non-Ping-Pong Revision Revert Execution
When `revert_revision` executes inside a plan, the engine SHALL resolve either the explicit `target_revision_number` or the nearest prior non-revert revision when `target_revision_number` is omitted, and SHALL commit a new forward revision restoring that document snapshot.

#### Scenario: Consecutive undo steps back without ping-pong
- **WHEN** revision R3 was created by reverting R2 back to R1 and the user requests another undo without specifying a revision number
- **THEN** `revert_revision` MUST resolve to R0 rather than bouncing back to R2.

### Requirement: Optional Selection Mask Parameter on Selection-Editing Tools
`EraseSelectionParams.mask_asset_id` and `ReplaceSelectionParams.mask_asset_id` SHALL accept `uuid.UUID | None = None` so multi-step plans can chain `select_region_by_prompt` into `erase_selection` or `replace_selection` and resolve the produced mask at dispatch time.

#### Scenario: Schema accepts omitted mask_asset_id
- **WHEN** `EraseSelectionParams` or `ReplaceSelectionParams` is validated with `layer_id` and no `mask_asset_id`
- **THEN** Pydantic schema validation MUST succeed with `mask_asset_id` set to `None`.

### Requirement: Selection-editing tools carry the removal intent

`EraseSelectionParams` SHALL accept an optional `prompt` describing what to remove or how the fill should look. `ReplaceSelectionParams` SHALL continue to require its `prompt`. When the planner builds an `erase_selection` or `replace_selection` step from a user instruction that names the target, it SHALL populate that step's `prompt` with the user's intent rather than dropping it.

The worker SHALL pass the resolved prompt to the inpainting provider. When no prompt is supplied, the worker SHALL use a neutral object-removal instruction and MUST NOT fall back to a generic no-op such as `"seamless inpaint"`.

#### Scenario: Planner propagates the user's target description

- **WHEN** the user asks to remove a named object and the plan contains an `erase_selection` step
- **THEN** that step's `prompt` MUST contain the user's description of the object or the removal intent.

#### Scenario: Worker uses the step prompt

- **WHEN** `erase_selection` executes with a prompt
- **THEN** the worker MUST pass that prompt to the inpainting provider instead of a fixed default.

#### Scenario: Missing prompt stays honest

- **WHEN** `erase_selection` executes without a prompt
- **THEN** the worker MUST use a neutral object-removal instruction and MUST NOT claim the selection was semantically removed without provider evidence.

### Requirement: Reference Layer Parameters on Generative Tools
`GenerateImageParams`, `ReplaceSelectionParams`, and `ReplaceBackgroundParams` in `ToolRegistry` SHALL accept an optional `reference_layer_ids` field (`list[str]`, maximum 4 items). The planner and validator SHALL reject plans referencing non-existent layer IDs or exceeding 4 reference layers before execution.

#### Scenario: Reject more than four reference layers
- **WHEN** a tool call supplies 5 `reference_layer_ids`
- **THEN** `ToolRegistry.validate_params` MUST raise a validation error before enqueuing any worker job.

#### Scenario: Reject unknown reference layer ID in plan validation
- **WHEN** a planned step specifies a `reference_layer_ids` entry absent from the current `LayerDocument`
- **THEN** plan validation MUST reject the plan without mutating the session.

### Requirement: Text-extracting decomposition tool contract

The `decompose_layers` `ToolSpec` SHALL expose an optional boolean `include_text` parameter defaulting to `false`. The parameter MUST affect execution: when `true`, the worker SHALL run OCR text extraction as part of decomposition; when `false` or omitted, decomposition MUST keep its current cost and behavior. The planning model SHALL receive the parameter through the bound `ToolSpec` schema. When the planning model is unavailable, the deterministic planner SHALL map explicit text-extraction instructions, including "拆层并识别文字", "拆出文字层", and "decompose layers with OCR", to `decompose_layers` with `include_text=true`.

#### Scenario: Parameter defaults to false

- **WHEN** a client or planner inspects the `decompose_layers` schema
- **THEN** `include_text` MUST be present as an optional boolean defaulting to `false`.

#### Scenario: Parameter changes execution

- **WHEN** a decomposition request sets `include_text=true`
- **THEN** the worker MUST perform OCR text extraction and insert editable text layers
- **AND** the parameter MUST NOT be accepted and ignored.

#### Scenario: Deterministic planner recognizes text extraction

- **WHEN** the planning model is unavailable and the user asks to decompose layers while extracting text
- **THEN** the deterministic planner MUST produce a `decompose_layers` step with `include_text=true`
- **AND** a plain decomposition request without text wording MUST use `include_text=false`.

#### Scenario: Text layers remain editable

- **WHEN** OCR text layers are inserted by decomposition
- **THEN** they MUST be valid targets for the existing text-layer update tool
- **AND** updating their content, font family, font size, or font color MUST persist in the document.

### Requirement: Strict Schema Contract on Text Replacement Tool
`ReplaceTextRegionParams` SHALL enforce `ConfigDict(extra="forbid")`, type `mask_asset_id` as `uuid.UUID | None`, and reject whitespace-only `font_family` values when provided.

#### Scenario: Unknown fields or invalid mask UUID or blank font_family rejected
- **WHEN** a caller submits `replace_text_region` with an unknown parameter, a non-UUID `mask_asset_id`, or `font_family="   "`
- **THEN** Pydantic parameter validation MUST reject the payload with a validation error before execution or enqueueing.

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
