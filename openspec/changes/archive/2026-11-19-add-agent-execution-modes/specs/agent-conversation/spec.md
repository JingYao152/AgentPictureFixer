## ADDED Requirements

### Requirement: Turn Execution Mode Contract

`POST /api/sessions/{session_id}/agent/turns` SHALL accept an optional `mode` field with values `auto`, `react`, and `plan`, defaulting to `auto`. When omitted, the endpoint MUST preserve the externally observable behavior of the current Plan-And-Execute turn contract. The response SHALL include `resolved_mode`, `iterations`, and `stop_reason`. The persisted user message metadata SHALL record the requested mode; the persisted assistant message metadata SHALL record the resolved mode and any bounded execution trace. Invalid mode values MUST fail with a 422 validation error before any message, plan, tool run, or revision is persisted.

#### Scenario: Explicit mode is echoed and persisted
- **WHEN** a client submits a valid turn with `mode="react"`
- **THEN** the response MUST report `resolved_mode="react"` and the persisted user and assistant messages MUST expose the requested and resolved modes.

#### Scenario: Omitted mode remains backward compatible
- **WHEN** an existing client submits a turn without `mode`
- **THEN** the endpoint MUST treat the turn as `auto`, and a non-iterative instruction MUST resolve to Plan-And-Execute with the same plan and revision semantics as before.

#### Scenario: Invalid mode is rejected before persistence
- **WHEN** a client submits `mode="unsupported"`
- **THEN** the request MUST fail with HTTP 422 and MUST NOT persist a user message, assistant message, plan, tool run, or revision.

#### Scenario: Mode fields survive reload
- **WHEN** the conversation is fetched after a completed turn
- **THEN** the messages MUST expose the requested and resolved modes and the trace summary needed to render the turn after a page reload.

### Requirement: Ambiguous Instruction Clarification Contract

When a turn resolves under `auto` and the instruction lacks a measurable editing target while admitting multiple plausible interpretations, the agent SHALL return a conversational clarification reply instead of a plan. The reply MUST contain a question or a small set of concrete options. The turn MUST persist the user message and assistant message atomically, MUST set the assistant message `plan_id` to null, and MUST NOT create an `ExecutionPlan`, `ToolRun`, or revision.

#### Scenario: Ambiguous instruction asks for clarification
- **WHEN** the user says "帮我把它弄得好看一点" without specifying brightness, color, composition, or size
- **THEN** the assistant MUST reply with a clarification question or options, MUST return `plan: null`, and MUST leave the revision unchanged.

#### Scenario: Advisory question returns advice
- **WHEN** the user asks "你觉得这张照片怎么调会更好看？"
- **THEN** the assistant MUST return concrete advice without creating a plan or revision.

#### Scenario: Clarification does not create work
- **WHEN** a clarification reply is persisted
- **THEN** the database MUST contain a paired user and assistant message and MUST contain no new execution plan, tool run, or revision for that turn.
