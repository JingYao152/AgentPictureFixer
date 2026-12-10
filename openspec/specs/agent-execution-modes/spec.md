# agent-execution-modes Specification

## Purpose

Provide two selectable execution strategies for the AI photo editing agent: an iterative ReAct loop that reasons, acts, and observes one tool at a time, and the existing Plan-And-Execute DAG workflow, with automatic routing, traceable steps, and safe handoff to asynchronous tools.

## Requirements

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

A standalone `auto` instruction that exactly matches one supported preset name or application phrase SHALL resolve to a single-step Plan-And-Execute edit with the preset's color patch and the document's active layer as its target. The planner MUST produce this step deterministically. Questions, negations, and compound requests SHALL retain their full input for normal routing.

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

#### Scenario: Standalone preset creates a deterministic plan
- **WHEN** `auto` receives "调成日系清新" with an editable raster layer active
- **THEN** the turn MUST create a plan with one `adjust_color` step containing the catalog values and MUST skip the LLM planner

#### Scenario: Preset name in a question or compound request
- **WHEN** `auto` receives "这张图适合日系清新吗？" or "调成日系清新，然后去背景"
- **THEN** the full instruction MUST reach normal routing and MUST NOT be reduced to the standalone preset step

### Requirement: ReAct Iterative Execution
ReAct SHALL execute at most one tool per iteration, validating and committing each `SYNC_DOCUMENT` tool before the next step. `vlm_desc` SHALL be computed once at turn initialization and stored in `ReactGraphState` (and multimodal base64 thumbnails sent only on iteration 0) to avoid redundant VLM RTTs and base64 re-sends. The loop SHALL end on final answer, 6 iterations, 45s outer budget expiry, async handoff, or guardrail stop, linking the latest revision.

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

#### Scenario: Multi-iteration ReAct computes vlm_desc once and avoids repeated base64 payloads
- **WHEN** ReAct runs 4 synchronous adjustment iterations with a separate `vlm_model` configured
- **THEN** `describe_canvas_with_vlm` MUST be invoked at most once during turn initialization, its result MUST be stored in `ReactGraphState` and reused across iterations 2–4, and the canvas thumbnail base64 payload MUST NOT be re-transmitted on every iteration.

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
The `plan` mode SHALL use the existing DAG planner, validator, and executor via native async LangGraph execution (`await graph.ainvoke(...)` with `async def plan_node`) without changing their contracts: multi-step plans require confirmation, single-step plans execute immediately, and `POST /api/sessions/{session_id}/plans` is unchanged. The turn response SHALL set `resolved_mode="plan"`, and conversational, circuit-open, or unsupported outcomes MUST still persist a clean reply or fallback.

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

#### Scenario: Plan node executes asynchronously via pooled client
- **WHEN** a `plan` turn invokes `plan_node`
- **THEN** `plan_node` MUST await `plan_with_llm(...)` using the `LLMClientFactory` pooled async client under the 45-second turn budget and preserve single-step auto-execution and multi-step `pending_confirm` semantics.

### Requirement: ReAct Guardrails and Failure Semantics
Every ReAct tool call MUST validate against `ToolRegistry` before execution. The loop MUST stop before mutation on validation failure, after 6 iterations, after 2 consecutive identical calls, on 45s timeout budget expiry, when the LLM circuit breaker is open, or on a locked layer. Earlier committed revisions MUST remain intact, and the turn MUST persist user and assistant messages with error, `stop_reason`, and trace without leaving an orphaned user message.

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

#### Scenario: Circuit breaker open stops ReAct cleanly while preserving prior revisions
- **WHEN** the LLM circuit breaker opens during iteration 2 after iteration 1 committed a revision
- **THEN** ReAct MUST fast-fail without blocking on upstream network I/O, keep iteration 1's revision intact, and persist an assistant message reporting the partial completion and `stop_reason="model_unavailable"`.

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

The AgentBar SHALL expose a mode selector for `auto`, `react`, and `plan`; send the selected mode with each turn; disable mode changes while a turn or tool run is active; and display the resolved mode. ReAct turns SHALL render a readable step trace with localized human-readable action titles and concise parameter summaries instead of raw internal tool identifiers in the default view, allow expanding truncated step observations, and offer interactive revision actions on steps linked to a revision to compare or revert to that revision. Terminal Plan-And-Execute cards (`completed` or `cancelled`) inside conversation history SHALL collapse to a compact single-line summary expandable on demand, while `pending_confirm`, `queued`, `running`, and `failed` plan cards remain expanded. Labels MUST be localized in English and Simplified Chinese, and the selector MUST default to `auto`.

#### Scenario: Select and run ReAct
- **WHEN** the user selects ReAct and submits an instruction
- **THEN** the request MUST include `mode="react"` and the drawer MUST render the resulting step trace using localized action titles without raw internal tool identifiers in the default view.

#### Scenario: Plan mode renders the plan card
- **WHEN** the resolved mode is `plan` and the plan requires confirmation
- **THEN** the drawer MUST render the existing PlanReviewCard and MUST NOT render a ReAct step list for that turn.

#### Scenario: Interactive revision inspection on a ReAct step
- **WHEN** a ReAct trace step reports a linked revision number
- **THEN** activating the step's revision action MUST let the user either enter Split View comparing against that revision or revert the canvas to that revision.

#### Scenario: Completed plan card collapses in conversation history
- **WHEN** a plan inside the conversation drawer settles to `completed` or `cancelled`
- **THEN** its inline card MUST collapse to a compact expandable summary row so older turns do not crowd the thread.

#### Scenario: Mode switching is disabled while running
- **WHEN** a turn or asynchronous tool run is active
- **THEN** the mode selector MUST be disabled until the turn settles.

#### Scenario: Resolved mode survives refresh
- **WHEN** the user reloads after a turn
- **THEN** the selector and drawer MUST show the persisted resolved mode and trace.

### Requirement: ReAct Conversation Context

Every ReAct iteration SHALL receive the recent conversation window and current canvas summary. The history passed to the model SHALL summarize earlier ReAct steps as compact text containing the tool, relevant parameters, result status, and revision; it MUST NOT include full documents or assets. A follow-up turn SHALL default to `auto` and may resolve to a different mode based on the new instruction; an explicit mode applies only to that turn.

When a supported follow-up resolves a target through `agent-context-window`, ReAct SHALL receive the resolved target and its current values. Mutating tool calls addressing that reference MUST use the resolved target and pass existing layer and revision checks.

#### Scenario: Follow-up incremental edit
- **WHEN** the user follows a ReAct exposure edit with "再亮一点，大小保持"
- **THEN** the next turn's context MUST expose the current exposure and scale so the model can add a delta without changing size.

#### Scenario: Mode is per turn
- **WHEN** the user selected ReAct for one turn and then sends a new multi-action instruction without an explicit mode
- **THEN** the next turn MUST re-route under `auto` rather than inheriting ReAct implicitly.

#### Scenario: ReAct cannot edit a different layer for a resolved reference
- **WHEN** a follow-up binds "它" to the portrait layer and the model proposes changing the background layer for that reference
- **THEN** target validation MUST block the proposed change before it creates a revision

### Requirement: Resilient Multi-Line Agent Composer
The `AgentBar` composer SHALL use an auto-sizing multi-line text input that submits on `Enter` (outside IME composition), inserts a newline on `Shift+Enter`, restores the previous user prompt on `ArrowUp` when the input is empty, and preserves the unsent prompt text in the input whenever turn submission fails or the event stream is disconnected.

#### Scenario: Failed turn submission preserves composer draft
- **WHEN** the user submits a prompt and the turn request fails or the session stream is disconnected
- **THEN** the submitted prompt text MUST remain editable in the composer so the user can retry without retyping.

#### Scenario: Multi-line entry and history recall
- **WHEN** the user presses `Shift+Enter` while typing in `AgentBar`
- **THEN** a newline MUST be inserted without submitting the turn
- **AND** pressing `ArrowUp` while the composer is empty MUST populate the most recent user prompt from the active session.

### Requirement: In-Flight Turn Cancellation
While a conversational turn request is pending (including multi-iteration ReAct reasoning), the `AgentBar` SHALL display an explicit stop action that aborts the pending client request and restores composer interactivity cleanly.

#### Scenario: User stops a long-running ReAct turn
- **WHEN** a turn submission is pending and the user activates the stop action
- **THEN** the client MUST abort the pending turn request and re-enable the composer without losing the conversation history.

### Requirement: Context-Aware Empty-Canvas Quick Prompts
When an editor session has no conversation messages yet and the document contains zero layers (`layers.length === 0`), the quick prompt chips SHALL present generation-oriented prompts suitable for an empty canvas instead of image-editing prompts that assume an existing photo.

#### Scenario: Blank canvas displays generation quick prompts
- **WHEN** a user opens a blank canvas session with zero layers and zero conversation messages
- **THEN** the quick prompt chips MUST offer blank-canvas creation prompts rather than background-removal or color-grading prompts.

### Requirement: Native Async LLM and VLM Execution
`plan_with_llm`, `describe_canvas_with_vlm`, `clarify_instruction`, `ground_region`, and `graph.py:plan_node` SHALL execute as native `async def` coroutines using `await model.ainvoke(...)` and MUST NOT call synchronous `model.invoke(...)` on the event loop. When `auto` resolves to `clarify`, `create_turn` SHALL skip `observe_canvas` and use a text-only layer summary.

#### Scenario: Concurrent agent turns do not block the event loop
- **WHEN** multiple sessions concurrently invoke `plan_with_llm`, `clarify_instruction`, or `plan_node` against an external LLM endpoint
- **THEN** each model call MUST await `ainvoke(...)` asynchronously so unrelated HTTP health checks and SSE streams continue responding without event-loop stalls.

#### Scenario: Clarify branch skips canvas rendering
- **WHEN** `create_turn` routes an ambiguous or advisory prompt to `resolved_mode="clarify"`
- **THEN** the service MUST NOT invoke `observe_canvas` or `pyvips` rendering and MUST pass only the text-only layer summary to `await clarify_instruction(...)`.

### Requirement: Unified LLM Client Pool, Timeouts, and Circuit Breaker
All `ChatOpenAI` clients SHALL be created via `LLMClientFactory` (`backend/app/agent/llm_factory.py`) with a shared `httpx.AsyncClient(http2=True)` pool (`max_connections=200`, `max_keepalive_connections=50`), cached by `(model, base_url, api_key_hash)`, with `Timeout(connect=5.0, read=25.0, write=10.0, pool=5.0)` and `max_retries=1`. `create_turn` and `run_react_loop` SHALL enforce a 45s outer timeout, and a circuit breaker SHALL open 30s after 5 consecutive 5xx/timeout failures.

#### Scenario: Shared client pool reuses HTTP/2 transport and cache key
- **WHEN** `planner.py`, `mode_router.py`, `region_grounding.py`, and `verify_svc.py` request clients for the same `(model, base_url, api_key_hash)`
- **THEN** `LLMClientFactory` MUST inject the shared `httpx.AsyncClient` with `http2=True` (`max_connections=200`, `max_keepalive_connections=50`), `Timeout(connect=5.0, read=25.0, write=10.0, pool=5.0)`, and `max_retries=1`, without storing raw API keys in cache keys.

#### Scenario: Outer 45-second turn budget bounds hung execution
- **WHEN** a `create_turn` or `run_react_loop` invocation exceeds the 45.0-second `asyncio.wait_for` budget
- **THEN** the system MUST abort further model calls, preserve any revisions already committed earlier in the turn, and persist a structured assistant fallback/error message rather than hanging indefinitely.

#### Scenario: Circuit breaker opens after 5 consecutive upstream 5xx or timeout failures
- **WHEN** an LLM endpoint records 5 consecutive 5xx or timeout errors
- **THEN** the circuit breaker MUST open for 30 seconds and immediately degrade subsequent calls (e.g., deterministic clarification or `PlannerOutcome(mode="unavailable")`) without issuing upstream network requests, and MUST probe recovery after 30 seconds.

#### Scenario: 4xx client errors do not trip the circuit breaker
- **WHEN** an LLM endpoint returns 5 or more consecutive HTTP `4xx` client errors (such as `400`, `401`, or `422`)
- **THEN** the circuit breaker MUST NOT increment its consecutive failure counter and MUST remain `CLOSED` so valid subsequent requests are not blocked.

### Requirement: Session-Scoped Agent Concurrency Lock and Idempotency
`POST /api/sessions/{session_id}/agent/turns` SHALL acquire Redis lock `lock:agent_turn:{session_id}` (TTL 60s with automatic renewal and owner-verified release) before executing a turn, returning HTTP `409` on contention. The endpoint SHALL also support an optional `Idempotency-Key` header via Redis `SET NX EX 300` to replay completed turn responses and prevent duplicate plans or out-of-order messages.

#### Scenario: Concurrent turn on the same session returns 409 Conflict
- **WHEN** a second `POST /api/sessions/{session_id}/agent/turns` request arrives while `lock:agent_turn:{session_id}` is held by an in-flight turn
- **THEN** the API MUST reject the second request with HTTP `409` (`agent.turn_in_progress`) without invoking any LLM, creating an `ExecutionPlan`, or persisting messages.

#### Scenario: Weak-network retry with same Idempotency-Key replays cached result
- **WHEN** a client retries `POST /api/sessions/{session_id}/agent/turns` with an `Idempotency-Key` whose previous turn completed within 300 seconds
- **THEN** the API MUST return the cached `AgentTurnResponse` from Redis without re-executing `create_turn`, creating a duplicate plan, or double-billing tokens.

#### Scenario: In-progress Idempotency-Key returns 409 and failure releases marker
- **WHEN** a duplicate request arrives with an `Idempotency-Key` whose Redis record is still `state="in_progress"`, or when the original turn fails with a 422 or unhandled error before completion
- **THEN** the concurrent duplicate MUST receive HTTP `409` (`agent.turn_in_progress`), and on failure the original turn MUST delete the `in_progress` key so the client can safely retry with the same `Idempotency-Key`.

#### Scenario: Long-running turn renews session lock before TTL expiry
- **WHEN** a valid multi-iteration ReAct turn executes longer than 20 seconds within its 45-second budget
- **THEN** the lock renewal task MUST extend `lock:agent_turn:{session_id}` TTL while the owner token still matches and MUST release the lock via compare-and-delete when the turn settles or fails.
