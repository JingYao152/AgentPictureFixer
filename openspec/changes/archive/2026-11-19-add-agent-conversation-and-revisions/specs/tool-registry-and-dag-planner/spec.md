## MODIFIED Requirements

### Requirement: Unified 21 ToolRegistry Architecture
The system SHALL provide a centralized `ToolRegistry` housing typed `ToolSpec` definitions for all 26 editing tools (15 `SYNC_DOCUMENT` operations and 11 `ASYNC_WORKER` operations). Each `ToolSpec` MUST specify a tool name, description, execution mode (`SYNC_DOCUMENT` or `ASYNC_WORKER`), and a Pydantic v2 argument validation schema. The synchronous registry SHALL include `add_text_layer`, `update_text_layer`, and `revert_revision`. The asynchronous registry SHALL include `relight` and `upscale` so the existing worker handlers are reachable.

#### Scenario: Tool registration and argument schema retrieval
- **WHEN** a client or planning agent queries `ToolRegistry.get_spec(tool_name)`
- **THEN** the system MUST return the registered `ToolSpec` including its parameter schema and execution mode without dynamic branching.

#### Scenario: Invalid tool argument rejection
- **WHEN** tool invocation parameters fail Pydantic model validation (such as out-of-range color adjustment or invalid crop dimensions)
- **THEN** the registry validator MUST raise a validation exception and reject execution before mutating document or queue state.

#### Scenario: Text layer tools are registered
- **WHEN** a client or planning agent queries the registry for `add_text_layer` or `update_text_layer`
- **THEN** both MUST exist with `SYNC_DOCUMENT` mode and a parameter schema covering text content, font family, font size, and font color.

#### Scenario: Text update rejects a raster layer
- **WHEN** `update_text_layer` targets a layer whose kind is `raster`
- **THEN** execution MUST be rejected before any document mutation.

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

## ADDED Requirements

### Requirement: Non-Ping-Pong Revision Revert Execution
When `revert_revision` executes inside a plan, the engine SHALL resolve either the explicit `target_revision_number` or the nearest prior non-revert revision when `target_revision_number` is omitted, and SHALL commit a new forward revision restoring that document snapshot.

#### Scenario: Consecutive undo steps back without ping-pong
- **WHEN** revision R3 was created by reverting R2 back to R1 and the user requests another undo without specifying a revision number
- **THEN** `revert_revision` MUST resolve to R0 rather than bouncing back to R2.
