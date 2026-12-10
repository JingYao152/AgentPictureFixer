# tool-registry-and-dag-planner Delta

## MODIFIED Requirements

### Requirement: Unified 21 ToolRegistry Architecture

The system SHALL provide a centralized `ToolRegistry` housing typed `ToolSpec` definitions for all 23 editing tools (14 `SYNC_DOCUMENT` operations and 9 `ASYNC_WORKER` operations). Each `ToolSpec` MUST specify a tool name, description, execution mode (`SYNC_DOCUMENT` or `ASYNC_WORKER`), and a Pydantic v2 argument validation schema. The two text tools SHALL be `add_text_layer` and `update_text_layer`; both are synchronous document tools.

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

### Requirement: LangGraph Planning and DAG Generation

The system SHALL provide a LangGraph state machine (`Plan -> Validate -> End`) that converts natural language user prompts into a structured `ExecutionPlan` containing `DAGStep` nodes. The planning node MUST use a configured planning model bound to all registered `ToolSpec` signatures (OpenAI function calling shape), passing a canvas summary (canvas size, ordered layer ids/names/roles, truncated text layer content, active layer) with the user goal. When no planning model is configured, or the model call fails, the planner MUST fall back to the deterministic keyword planner instead of failing the request. Each generated node MUST specify a unique step identifier, tool name, validated input parameters, and upstream dependency references (`depends_on`).

#### Scenario: Multi-step prompt decomposition

- **WHEN** a user submits a composite instruction (such as "remove background, flip horizontally, and increase warmth") and a planning model is configured
- **THEN** the planning engine MUST send the goal and canvas summary to the model with all registered tool signatures bound (23 at the time of this change), and MUST generate a multi-node DAG whose steps reference registered tools and validated parameters.

#### Scenario: Single-step prompt direct plan

- **WHEN** a user submits a single-action instruction (such as "flip horizontally")
- **THEN** the planning engine MUST generate a single-node DAG and designate it for immediate auto-execution.

#### Scenario: Planner unavailable falls back deterministically

- **WHEN** the planning model is not configured or the model call raises an error
- **THEN** the engine MUST produce steps using the deterministic keyword planner and MUST return a successful plan rather than an HTTP error.

#### Scenario: Model returns unknown or invalid tools

- **WHEN** the model emits a tool call for an unregistered tool or parameters that fail schema validation
- **THEN** the plan MUST be rejected with a validation error and no step may execute.

#### Scenario: Text instruction produces a text tool step

- **WHEN** a user asks to add or edit text on the canvas and a planning model is configured
- **THEN** the generated plan MUST use `add_text_layer` or `update_text_layer` with validated parameters.

#### Scenario: Text layer content is visible to the planner

- **WHEN** the canvas contains a text layer
- **THEN** the canvas summary MUST include its text content, truncated to a bounded length, so the planner can target the correct layer.
