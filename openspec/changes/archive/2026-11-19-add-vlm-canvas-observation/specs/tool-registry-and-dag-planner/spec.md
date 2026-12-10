## MODIFIED Requirements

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

## ADDED Requirements

### Requirement: Optional Selection Mask Parameter on Selection-Editing Tools
`EraseSelectionParams.mask_asset_id` and `ReplaceSelectionParams.mask_asset_id` SHALL accept `uuid.UUID | None = None` so multi-step plans can chain `select_region_by_prompt` into `erase_selection` or `replace_selection` and resolve the produced mask at dispatch time.

#### Scenario: Schema accepts omitted mask_asset_id
- **WHEN** `EraseSelectionParams` or `ReplaceSelectionParams` is validated with `layer_id` and no `mask_asset_id`
- **THEN** Pydantic schema validation MUST succeed with `mask_asset_id` set to `None`.
