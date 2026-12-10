## Purpose

Defines the unified 21-tool registry contract and the LangGraph multi-step DAG planning and execution engine with topological validation, cycle detection, and human-in-the-loop confirmation.

## ADDED Requirements

### Requirement: Unified 21 ToolRegistry Architecture
The system SHALL provide a centralized `ToolRegistry` housing typed `ToolSpec` definitions for all 21 editing tools (12 `SYNC_DOCUMENT` operations and 9 `ASYNC_WORKER` operations). Each `ToolSpec` MUST specify a tool name, description, execution mode (`SYNC_DOCUMENT` or `ASYNC_WORKER`), and a Pydantic v2 argument validation schema.

#### Scenario: Tool registration and argument schema retrieval
- **WHEN** a client or planning agent queries `ToolRegistry.get_spec(tool_name)`
- **THEN** the system MUST return the registered `ToolSpec` including its parameter schema and execution mode without dynamic branching.

#### Scenario: Invalid tool argument rejection
- **WHEN** tool invocation parameters fail Pydantic model validation (such as out-of-range color adjustment or invalid crop dimensions)
- **THEN** the registry validator MUST raise a validation exception and reject execution before mutating document or queue state.

### Requirement: LangGraph Planning and DAG Generation
The system SHALL provide a LangGraph state machine (`Plan -> Validate -> Execute`) that converts natural language user prompts into a structured `ExecutionPlan` containing `DAGStep` nodes. Each node MUST specify a unique step identifier, tool name, validated input parameters, and upstream dependency references (`depends_on`).

#### Scenario: Multi-step prompt decomposition
- **WHEN** a user submits a composite instruction (such as "remove background, flip horizontally, and increase warmth")
- **THEN** the planning engine MUST generate a multi-node DAG capturing the sequential dependencies and tool parameters.

#### Scenario: Single-step prompt direct plan
- **WHEN** a user submits a single-action instruction (such as "flip horizontally")
- **THEN** the planning engine MUST generate a single-node DAG and designate it for immediate auto-execution.

### Requirement: Strict DAG Plan Validation and Guardrails
Before execution, the engine SHALL validate the generated DAG against strict constraints:
1. All referenced tools MUST exist in `ToolRegistry`.
2. Input parameters MUST pass Pydantic schema validation.
3. The graph MUST be strictly acyclic (no circular dependencies).
4. The total step count MUST NOT exceed 8 steps.
5. The steps MUST be ordered into a valid topological execution sequence.

#### Scenario: Cyclic dependency rejection
- **WHEN** a generated plan contains a circular dependency (such as step A depending on step B, and step B depending on step A)
- **THEN** the validator MUST mark the plan `failed`, reject execution, and report a cycle detection error.

#### Scenario: Step count limit enforcement
- **WHEN** a plan contains more than 8 steps
- **THEN** the validator MUST reject the plan with a step limit overflow error.

### Requirement: Human-in-the-Loop (HITL) Execution Confirmation
For plans containing more than 1 step, the system MUST pause execution in state `pending_confirm` and broadcast a plan proposal event via SSE. The plan SHALL NOT execute until an authorized user sends confirmation via `POST /api/sessions/{session_id}/plans/{plan_id}/confirm`. Single-step plans SHALL execute immediately without pause.

#### Scenario: Multi-step plan confirmation gate
- **WHEN** a plan with 2 or more steps is validated
- **THEN** the system MUST set plan status to `pending_confirm`, emit a `plan_proposed` event via SSE, and wait for client confirmation.

#### Scenario: Single-step auto execution
- **WHEN** a plan with exactly 1 step is validated
- **THEN** the system MUST immediately transition to execution without requiring manual user confirmation.

### Requirement: Step-by-Step DAG Dispatch and Partial Failure Handling
The engine SHALL execute plan steps according to topological order. Synchronous tools SHALL execute in-process within 20ms and update the document tree. Asynchronous tools SHALL be dispatched to ARQ with live progress relayed to Redis Pub/Sub. If any step fails, the plan MUST enter state `failed`, emit an error event, and halt subsequent dependent steps while preserving earlier revision progress.

#### Scenario: Sequential step execution with SSE progress
- **WHEN** an approved multi-step plan executes
- **THEN** each step MUST execute in order, update its `ToolRun` record, and broadcast live step transitions to the session SSE channel.

#### Scenario: Execution abort on step failure
- **WHEN** a step in a multi-step plan encounters an unhandled exception or worker error
- **THEN** the engine MUST mark that step `failed`, set plan status to `failed`, halt subsequent dependent steps, and preserve all completed prior revisions.
