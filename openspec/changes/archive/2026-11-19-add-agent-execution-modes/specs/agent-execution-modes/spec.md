## Purpose

Provide two selectable execution strategies for the AI photo editing agent: an iterative ReAct loop that reasons, acts, and observes one tool at a time, and the existing Plan-And-Execute DAG workflow, with automatic routing, traceable steps, and safe handoff to asynchronous tools.

## ADDED Requirements

### Requirement: Execution Mode Selection

The agent turn API SHALL accept an optional `mode` field with values `auto`, `react`, and `plan`, defaulting to `auto`. When `mode` is omitted, the observable behavior MUST remain compatible with the current Plan-And-Execute turn contract. The turn response SHALL report `resolved_mode`, `iterations`, and `stop_reason`. The user message metadata SHALL record the requested mode; the assistant message metadata SHALL record the resolved mode and a bounded execution trace.

#### Scenario: Explicit ReAct mode
- **WHEN** a client submits a turn with `mode="react"`
- **THEN** the response MUST report `resolved_mode="react"`, include the number of executed iterations, and persist a ReAct trace on the assistant message.

#### Scenario: Explicit Plan-And-Execute mode
- **WHEN** a client submits a turn with `mode="plan"`
- **THEN** the turn MUST use the existing DAG planning and HITL behavior and report `resolved_mode="plan"`.

#### Scenario: Omitted mode preserves compatibility
- **WHEN** a client submits a turn without `mode`
- **THEN** the turn MUST behave as `auto`, and an instruction that does not request iterative editing MUST resolve to Plan-And-Execute with the same externally visible plan and revision semantics as before this change.

#### Scenario: Invalid mode rejected
- **WHEN** a client submits a mode outside `auto`, `react`, and `plan`
- **THEN** the request MUST fail with a 422 validation error and MUST NOT persist messages or create a plan or revision.

#### Scenario: Mode survives refresh
- **WHEN** the client reloads the editor after a completed turn
- **THEN** the persisted messages MUST expose the requested and resolved modes, and the conversation history MUST render the same mode and trace summary.

### Requirement: Automatic Mode Routing

In `auto` mode, the system SHALL route to ReAct when the instruction explicitly asks for iterative or observational editing, such as trying one adjustment and then deciding the next step from the result. It SHALL route to Plan-And-Execute when the instruction contains multiple explicit edits, destructive operations, asynchronous tools, or work that requires human confirmation. It SHALL return a conversational reply without a plan or revision when the instruction is advisory or lacks a measurable target and has multiple plausible interpretations. Explicit `react` and `plan` selections MUST bypass automatic routing.

#### Scenario: Iterative instruction routes to ReAct
- **WHEN** the user sends an instruction such as "先提亮一点看看效果，再决定下一步"
- **THEN** `auto` MUST resolve to ReAct and the turn MUST execute one tool at a time with observations between steps.

#### Scenario: Multi-action instruction routes to plan
- **WHEN** the user sends an instruction containing multiple explicit edits, such as removing the background, flipping horizontally, and warming the image
- **THEN** `auto` MUST resolve to Plan-And-Execute and produce a validated DAG plan.

#### Scenario: Advisory or ambiguous instruction returns a reply
- **WHEN** the user asks for advice or gives an instruction with no measurable target and multiple plausible interpretations
- **THEN** `auto` MUST persist an assistant reply that asks one clarifying question or offers concrete options, MUST set `plan` to null, and MUST NOT create a tool run or revision.

#### Scenario: Explicit mode overrides routing
- **WHEN** the user explicitly selects `react` or `plan` for a turn
- **THEN** the system MUST use that mode even when automatic routing would have chosen the other mode.

### Requirement: ReAct Iterative Execution

ReAct SHALL execute at most one tool per iteration. Every `SYNC_DOCUMENT` tool MUST be validated against its registered schema, executed in-process, and committed as a revision before the next reasoning step. The observation returned to the model SHALL include the updated canvas summary, the current revision identifier or number, and a compact tool result. The loop SHALL end when the model returns no tool call, the iteration limit of 6 is reached, an asynchronous tool is selected, or a guardrail stops the loop. The final assistant message SHALL summarize the applied edits and link the latest revision.

#### Scenario: Two synchronous edits execute iteratively
- **WHEN** ReAct selects a synchronous adjustment and then another synchronous adjustment on the next iteration
- **THEN** each tool MUST create its own revision, the second observation MUST include the first revision and updated adjustment values, and the final assistant message MUST link the latest revision.

#### Scenario: Model returns a final answer
- **WHEN** the model returns text without a tool call after one or more successful iterations
- **THEN** the loop MUST stop with `stop_reason="completed"`, persist the reply, and create no additional revision.

#### Scenario: Observation exposes incremental values
- **WHEN** the first iteration changes exposure and the user's goal asks for a further relative change
- **THEN** the next observation MUST expose the current exposure so the model can compute the next delta instead of replacing it.

#### Scenario: Iteration limit stops the loop
- **WHEN** the model requests a seventh tool call
- **THEN** the system MUST NOT execute it, MUST stop with `stop_reason="max_iterations"`, and MUST report the partial result and trace.

### Requirement: ReAct Asynchronous Tool Handoff

When ReAct selects an `ASYNC_WORKER` tool, the system SHALL stop the reasoning loop and create a single-step `ExecutionPlan` for that tool, preserving the existing single-step auto-execution semantics. The turn MUST NOT wait for the worker run to finish and MUST NOT continue ReAct iterations until that run reaches a terminal state. The turn response SHALL indicate `resolved_mode="react"`, `stop_reason="async_handoff"`, and the linked plan.

#### Scenario: Background removal selected during ReAct
- **WHEN** ReAct selects `remove_background`
- **THEN** the turn MUST create a one-step plan, enqueue or execute it through the existing async path, return the plan in the response, and perform no further ReAct iteration in the same turn.

#### Scenario: Async handoff preserves plan events
- **WHEN** the handed-off plan executes
- **THEN** the existing `plan_updated` and step progress events MUST be published, and the resulting revision MUST be visible after refresh.

#### Scenario: Invalid async parameters
- **WHEN** ReAct selects an asynchronous tool with parameters that fail schema validation
- **THEN** the system MUST NOT create a ToolRun, MUST NOT create a revision, and MUST report the validation failure in the trace and assistant message.

### Requirement: Plan-And-Execute Mode

The `plan` mode SHALL use the existing DAG planner, validator, and executor without changing their contracts: plans with more than one step require confirmation, single-step plans execute immediately, and `POST /api/sessions/{session_id}/plans` retains its current behavior. The turn response SHALL set `resolved_mode="plan"`. A conversational or unsupported planner outcome MUST still persist an assistant reply without a plan.

#### Scenario: Multi-step plan requires confirmation
- **WHEN** a `plan` turn produces more than one step
- **THEN** the plan MUST enter `pending_confirm`, the PlanReviewCard MUST be shown, and no step may execute before confirmation.

#### Scenario: Single-step plan auto-executes
- **WHEN** a `plan` turn produces exactly one step
- **THEN** the plan MUST execute immediately without a confirmation gate and persist a revision when it succeeds.

#### Scenario: Advisory turn in plan mode
- **WHEN** the planner returns a conversational reply for a `plan` turn
- **THEN** the assistant reply MUST be persisted with `plan: null` and no revision.

#### Scenario: Existing plan endpoint unchanged
- **WHEN** a client uses `POST /api/sessions/{session_id}/plans` directly
- **THEN** the request and response semantics MUST remain unchanged by the mode selector.

### Requirement: ReAct Guardrails and Failure Semantics

Every ReAct tool call MUST validate against the `ToolRegistry` schema before execution. The loop MUST stop before mutation when validation fails, after 6 iterations, after 2 consecutive identical tool calls, or when a locked layer would be modified. On a tool failure, revisions completed earlier in the turn MUST remain; the turn MUST persist a user message and an assistant message containing the error, `stop_reason`, and trace, and MUST NOT leave an orphaned user message. ReAct MUST NOT execute asynchronous tools inline.

#### Scenario: Invalid parameters do not mutate the document
- **WHEN** a ReAct tool call fails schema validation
- **THEN** the document and revision history MUST be unchanged, and the assistant message MUST report the validation error with the trace.

#### Scenario: Repeated identical tool stops the loop
- **WHEN** the model requests the same tool with the same parameters for the third consecutive iteration
- **THEN** the system MUST NOT execute it and MUST stop with `stop_reason="repeated_action"`.

#### Scenario: Tool failure preserves earlier revisions
- **WHEN** the second ReAct iteration fails after the first iteration committed a revision
- **THEN** the first revision MUST remain current or recoverable, the assistant message MUST report the partial completion, and the next user turn MUST be able to continue from that revision.

#### Scenario: Locked layer protection
- **WHEN** a ReAct tool call targets a locked layer
- **THEN** execution MUST be rejected before mutation and the trace MUST identify the locked-layer guard.

### Requirement: ReAct Trace Persistence and Streaming

Each ReAct iteration SHALL publish an `agent_step` SSE event containing the session identifier, turn or message identifier, iteration number, tool name, status, linked revision when available, and a bounded observation summary. The final assistant message metadata SHALL include `agent_mode`, `resolved_mode`, `iterations`, `stop_reason`, and a bounded `react_trace` list. On refresh, the client SHALL reconstruct the trace from persisted messages; completed turns MUST NOT depend on SSE replay.

#### Scenario: Live iteration event
- **WHEN** a ReAct iteration completes successfully
- **THEN** an `agent_step` event MUST be published with the iteration, tool, status, revision, and observation summary.

#### Scenario: Refresh restores the trace
- **WHEN** the editor is reloaded after a ReAct turn
- **THEN** the persisted assistant metadata MUST allow the client to render the same iteration list and resolved mode.

#### Scenario: Trace payload is bounded
- **WHEN** a ReAct turn completes
- **THEN** the persisted trace MUST NOT contain full layer documents, image bytes, or unbounded model output.

### Requirement: Frontend Mode Selection and Trace Display

The AgentBar SHALL expose a mode selector for `auto`, `react`, and `plan`; send the selected mode with each turn; disable mode changes while a turn or tool run is active; and display the resolved mode. ReAct turns SHALL render a readable step trace with tool and status; Plan-And-Execute turns SHALL continue to use `PlanReviewCard`. Labels MUST be localized in English and Simplified Chinese, and the selector MUST default to `auto`.

#### Scenario: Select and run ReAct
- **WHEN** the user selects ReAct and submits an instruction
- **THEN** the request MUST include `mode="react"` and the drawer MUST render the resulting step trace.

#### Scenario: Plan mode renders the plan card
- **WHEN** the resolved mode is `plan` and the plan requires confirmation
- **THEN** the drawer MUST render the existing PlanReviewCard and MUST NOT render a ReAct step list for that turn.

#### Scenario: Mode switching is disabled while running
- **WHEN** a turn or asynchronous tool run is active
- **THEN** the mode selector MUST be disabled until the turn settles.

#### Scenario: Resolved mode survives refresh
- **WHEN** the user reloads after a turn
- **THEN** the selector and drawer MUST show the persisted resolved mode and trace.

### Requirement: ReAct Conversation Context

Every ReAct iteration SHALL receive the recent conversation window and current canvas summary. The history passed to the model SHALL summarize earlier ReAct steps as compact text containing the tool, relevant parameters, result status, and revision; it MUST NOT include full documents or assets. A follow-up turn SHALL default to `auto` and may resolve to a different mode based on the new instruction; an explicit mode applies only to that turn.

#### Scenario: Follow-up incremental edit
- **WHEN** the user follows a ReAct exposure edit with "再亮一点，大小保持"
- **THEN** the next turn's context MUST expose the current exposure and scale so the model can add a delta without changing size.

#### Scenario: Mode is per turn
- **WHEN** the user selected ReAct for one turn and then sends a new multi-action instruction without an explicit mode
- **THEN** the next turn MUST re-route under `auto` rather than inheriting ReAct implicitly.
