## ADDED Requirements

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

## MODIFIED Requirements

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
