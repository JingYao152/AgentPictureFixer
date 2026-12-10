# agent-conversation Specification

## Purpose

Provides persistent multi-turn conversational editing threads per session, atomic turn persistence, intent routing between conversational replies and DAG plans, and non-ping-pong revision revert semantics.

## Requirements

### Requirement: Persistent Session Conversation Thread
The system SHALL persist user prompts, assistant replies, and plan references as ordered `AgentMessage` records scoped to an `EditSession`. Clients SHALL be able to retrieve the ordered conversation history via `GET /api/sessions/{session_id}/agent/messages` and submit a new conversational turn via `POST /api/sessions/{session_id}/agent/turns`.

#### Scenario: Retrieve ordered conversation history
- **WHEN** an authenticated session owner requests `GET /api/sessions/{session_id}/agent/messages`
- **THEN** the system MUST return all persisted messages for that session in ascending creation order, embedding any linked `ExecutionPlan` summary.

#### Scenario: Unauthorized session conversation access rejected
- **WHEN** a user requests or posts conversation turns for a session owned by another user
- **THEN** the system MUST reject the request with `session.not_found` without exposing messages.

### Requirement: Atomic Turn Persistence Across External Model Calls
When processing `POST /api/sessions/{session_id}/agent/turns`, the system SHALL release any database transaction before invoking any external model, including every planning-model call and every ReAct reason or observation call. It SHALL persist the user message, any generated `ExecutionPlan`, and the assistant message in a single atomic transaction after the model responds. If the model fails and no deterministic fallback applies, no orphaned user message SHALL remain persisted.

#### Scenario: Successful turn persists user and assistant messages atomically
- **WHEN** a user submits a valid turn and the planner produces a reply or plan
- **THEN** the database MUST contain both the user message and the assistant message (plus the linked plan when applicable) after the request completes.

#### Scenario: Failed turn leaves no orphaned user message
- **WHEN** the planning model fails and deterministic fallback cannot map the instruction
- **THEN** the system MUST return an error response and MUST NOT persist an orphaned user message without a paired response.

#### Scenario: ReAct iteration holds no database connection during a model call
- **WHEN** a ReAct turn executes one or more reasoning iterations, with or without an intervening tool commit
- **THEN** no database connection SHALL remain checked out while any model call is in flight, so unrelated API requests can still acquire a pooled connection.

### Requirement: Intent Routing Between Conversational Reply and Plan Execution
The planning engine SHALL distinguish four explicit outcomes: `plan` (tool calls produced), `reply` (valid conversational answer, diagnosis, or clarification without tool calls), `unsupported` (out-of-domain request), and `unavailable` (model unconfigured or transport failure). A `reply` outcome MUST be persisted as an assistant message without invoking deterministic keyword fallback or creating an `ExecutionPlan`. An `unsupported` outcome MUST return a polite refusal on `/agent/turns` while preserving `plan.instruction_unrecognized` on `POST /api/sessions/{session_id}/plans`.

In conversational editing, the agent SHALL resolve supported back-references using `agent-context-window` and bind the planned edit to the resolved layer or selection.

#### Scenario: Advisory question returns conversational reply without plan
- **WHEN** a user asks an advisory or diagnostic question (such as asking what adjustments would improve the image) and the model responds without tool calls
- **THEN** `/agent/turns` MUST persist and return an assistant reply with `plan: null` and MUST NOT fall back to deterministic keyword rules.

#### Scenario: Out-of-domain request preserves plan endpoint rejection
- **WHEN** a user submits an out-of-domain request (such as writing a poem or resume) to `POST /api/sessions/{session_id}/plans`
- **THEN** the endpoint MUST fail with `plan.instruction_unrecognized`.

#### Scenario: Multi-turn window resolves follow-up references
- **WHEN** a user submits a follow-up turn referencing an earlier turn or adjustment (such as asking to make the image warmer again)
- **THEN** the planner MUST receive the recent conversation window alongside current layer adjustment values so relative edits accumulate rather than regressing.

#### Scenario: Plan step respects the resolved layer
- **WHEN** a user asks in plan mode to scale the person they just edited
- **THEN** the validated plan step MUST target the prior portrait layer by ID, even if a different layer is currently selected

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

### Requirement: Ambiguous Aesthetic Instruction Clarification

When a user instruction contains an aesthetic goal but no measurable editing target, and more than one editing interpretation is plausible, the agent SHALL return a clarification reply instead of a plan. The reply MUST ask a question or present concrete options in the user's language. The turn MUST persist a paired user message and assistant message, MUST set `plan_id` to null, and MUST NOT create an `ExecutionPlan`, `ToolRun`, or revision.

Instructions that name at least one measurable target—exposure or brightness, contrast, color or temperature, crop or composition, size or resolution, a specific layer or background, text content or font, rotation or flip, or an active selection—MUST NOT be blocked by this clarification guard; they continue through the normal planner path.

#### Scenario: Vague aesthetic request asks for clarification
- **WHEN** the user sends "帮我把它弄得好看一点" with no target or amount
- **THEN** the assistant MUST reply with a clarification question or options, `plan` MUST be null, and the current revision MUST be unchanged.

#### Scenario: Measurable brightness request proceeds
- **WHEN** the user sends "调亮一点"
- **THEN** the agent MUST treat brightness as a measurable target and MUST NOT be blocked by the aesthetic clarification guard.

#### Scenario: Explicit target with vague wording proceeds
- **WHEN** the user sends "帮我优化一下背景，换成海边"
- **THEN** the background target MUST take precedence over the vague word and the normal planning path MUST run.

#### Scenario: English vague request asks in English
- **WHEN** the user sends "make it look better" without a target
- **THEN** the clarification reply MUST be in English and MUST contain a question or concrete options.

#### Scenario: Clarification creates no work
- **WHEN** a clarification reply is persisted
- **THEN** the database MUST contain one user message and one assistant message for the turn and MUST contain no new plan, tool run, or revision.
