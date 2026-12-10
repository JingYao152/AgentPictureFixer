## Context

See `proposal.md` for motivation. The current `create_turn` path loads session history and canvas context, invokes the LangGraph `plan_graph`, then persists messages plus an optional `ExecutionPlan`; `PlanService.advance_plan` executes sync steps in-process with `apply_sync_tool_to_document` + `commit_revision`, and dispatches async steps to ARQ. `AgentMessage.meta` is JSONB, `useSSE` already receives session events, and `AgentBar` renders messages plus `PlanReviewCard`. The project is contract-first: backend Pydantic schemas are the source of truth and the TypeScript SDK is generated.

The change must preserve the existing plan endpoint and plan-card behavior, avoid a database migration, and keep each sync tool call in the <20ms path.

## Goals / Non-Goals

**Goals:**

- Add per-turn `auto` / `react` / `plan` selection with an additive API contract and an Auto default that preserves current behavior for non-iterative prompts.
- Implement ReAct as a real reason → act → observe loop over the existing ToolRegistry, with one tool per iteration, revision commits, bounded traces, and deterministic guardrails.
- Hand asynchronous tools off to the existing plan/worker path instead of blocking a conversational request.
- Persist and stream enough trace data for the UI and refresh recovery without a migration.
- Cover routing, loop behavior, handoff, failure semantics, and the frontend with automated tests and offline eval cases.

**Non-Goals:**

- Changing any ToolSpec parameter, tool semantics, provider routing, or the `LayerDocument` contract.
- Parallel tool calls or multiple tools per ReAct iteration.
- Waiting inline for ARQ/worker completion during a ReAct turn.
- Replacing the DAG planner, validator, HITL confirmation, or `PlanReviewCard`.
- New database tables/columns or a new SSE transport.
- Real-provider image quality work.

## Decisions

### D1. Mode is a per-turn field, not a session setting

`CreateAgentTurnRequest.mode` is optional (`auto` by default). The user message meta records the requested mode; the assistant meta records the resolved mode. No session column or migration.

- Why: the strategy belongs to the work being requested; a session-level preference becomes stale and adds migration/UI scope.
- Alternatives: a session-level `agent_mode` column (rejected: migration, stale preference), a global server setting (rejected: no user control).

### D2. Auto routing is a conservative deterministic router, not a second LLM call

`mode_router.py` classifies the instruction before planning:

- explicit `react` / `plan` always wins;
- iterative markers such as “先…看看效果”“一步步”“根据结果再决定”“试着调…再…” → `react`;
- multiple explicit edit actions, destructive tools, or asynchronous needs → `plan`;
- advisory or low-specificity aesthetic requests with multiple plausible interpretations → `clarify`;
- everything else → `plan`, preserving current behavior.

`clarify` calls the planner model without tool bindings and asks for one question or a few concrete options; a deterministic template is the fallback. The router is testable without a model call.

- Why: a deterministic classifier is cheap, predictable, and easy to eval; the default `plan` avoids surprising existing clients.
- Alternatives: ask the planner to return a `mode` field (extra prompt surface, weaker determinism), always route to ReAct (regresses existing plan/HITL behavior).

### D3. ReAct is a separate LangGraph StateGraph

Add `agent/react.py` with a state machine `Reason -> Act -> Observe -> End` rather than a hand-written `while` loop. State includes session id, prompt, iteration, trace, last tool signature, stop reason, pending reply, and an optional handoff plan. The graph shares `plan_with_llm`'s model construction, canvas summary, conversation history, and ToolRegistry schemas.

- Why: consistent with the existing `plan_graph`, streamable transitions, and easy to test with fake models.
- Alternatives: a plain async loop (simpler but divergent from the existing agent architecture), re-planning a full DAG each iteration (not ReAct, more tokens/latency).

### D4. ReAct reuses the sync execution helpers and commits one revision per successful tool

`Act` validates via `ToolRegistry.get_spec(...).validate_params`, then calls `apply_sync_tool_to_document` and `commit_revision` from `plan_svc`. It re-reads the session/current revision before each iteration; a concurrent manual edit aborts the turn with the existing revision-conflict semantics. Each successful sync tool creates its own revision and emits `agent_step`.

- Why: one implementation of document mutation and revision CAS; observations see real post-edit values; partial work remains recoverable.
- Alternatives: one revision for the whole turn (loses observation/recovery), a second executor (duplication and drift).

### D5. Async tools stop ReAct and hand off to a one-step plan

When `Act` sees `execution_mode == "ASYNC_WORKER"`, the graph ends with `stop_reason="async_handoff"`. `agent_svc` creates a one-step `ExecutionPlan` with the same fields as the current plan path, persists user/assistant messages, and calls `PlanService.advance_plan` so the existing single-step auto-execution and worker/SSE path runs. No ReAct iteration follows until the run is terminal.

- Why: conversational requests must not hold a connection for a 1–15s (or longer) provider call; the plan path already has cancellation, recovery, and traceability.
- Alternatives: await the worker inside the turn (timeouts, poor UX), restrict ReAct to sync tools (cannot express background removal).

### D6. Persist the trace in `AgentMessage.meta`, bounded and refresh-safe

Assistant meta adds `agent_mode`, `resolved_mode`, `iterations`, `stop_reason`, and `react_trace` (max 6 entries: iteration, tool, bounded params, status, revision id, observation summary ≤ 300 chars). User meta adds `agent_mode_requested`. Full documents, image bytes, and raw model output are excluded.

- Why: JSONB already exists; refresh recovery needs no new endpoint or migration.
- Alternatives: an `agent_turn_steps` table (overkill for 6 bounded entries), a synthetic plan row for every ReAct turn (mixes plan semantics and HITL).

### D7. Stream `agent_step` events on the existing session channel

Each ReAct iteration publishes an `agent_step` event through the existing session Redis Pub/Sub and SSE endpoint. Payload: session id, assistant message/turn id, iteration, tool name, status, revision id, bounded observation. Plan mode continues to use `plan_updated` and existing step events.

- Why: the SSE transport and reconnect behavior already exist; the UI can show progress without polling.
- Alternatives: poll turn status (worse latency/UX), a second SSE endpoint (duplicate infrastructure).

### D8. Frontend mode selector is controlled per turn

`StudioEditorPage` holds the selected mode for the next turn and passes it to `AgentBar`; `createAgentTurn` sends it. The selector is disabled while `turnMutation.isPending` or a task is active. The drawer renders `ReactTraceList` for ReAct turns and keeps `PlanReviewCard` for plan turns. Labels are in `zh-CN.json` and `en.json`; the default is `auto`.

- Why: mode is per-turn in the API; no Zustand persistence or session-settings UI is needed.
- Alternatives: a persisted Zustand preference (misleading across turns), a session-level settings control (more scope, no contract support).

### D9. Extend the turn contract explicitly, then regenerate the SDK

`CreateAgentTurnRequest` gains `mode`; `AgentTurnResponse` gains `resolved_mode`, `iterations`, and `stop_reason`. Existing fields remain. The OpenAPI schema is regenerated with `pnpm gen:api`; frontend imports generated types.

- Why: contract-first convention and typed selector/trace UI.
- Alternatives: free-form `meta` only (weaker contract, no generated types or validation).

### D10. Extend the eval harness with scripted multi-turn responses

The offline eval runner gains optional expected `mode`, `resolved_mode`, `max_iterations`, and scripted response sequences so a ReAct case can replay tool → observation → final text. Cases cover iterative routing, multi-step plan routing, clarification, explicit override, max iterations, duplicate tool, and async handoff.

- Why: the existing eval is the project's behavioral regression gate; ReAct must be covered there, not only by unit tests.
- Alternatives: unit tests only (no cross-cutting evidence for the portfolio).

## Risks / Trade-offs

- **ReAct loops or emits invalid tools** → registry validation, max 6 iterations, 2 consecutive identical calls stop, fake-model unit tests, eval cases.
- **More revisions per turn** → each sync step is a revision; action summaries stay compact, undo/revert already operates per revision. Document this in the UI copy and interview notes.
- **Auto-router misclassification** → conservative default `plan`, explicit selector, marker-based tests, and eval cases; ambiguous requests go to clarification rather than an arbitrary edit.
- **Async handoff surprises the user** → the drawer shows a “已转为计划执行” badge and the PlanReviewCard; the response carries `stop_reason="async_handoff"`.
- **Extra model calls increase latency** → ReAct runs only when explicitly selected or clearly iterative; observations are compact; the 6-iteration cap bounds cost.
- **Concurrent manual edits during ReAct** → re-read current revision before each act; abort with the existing revision-conflict semantics and keep prior revisions.
- **Trace bloat or sensitive payloads** → bounded fields and no documents/images; only tool names, params summaries, revisions, and short observations.
- **No real async provider in local testing** → existing mock fallback and execution trace continue to disclose `source=mock`; this change adds no new provider requirement.

## Migration Plan

1. Backend first: add optional schema fields and the `auto` default; existing clients continue to resolve to plan. Deploy with no database migration.
2. Frontend second: regenerate the SDK, add the selector and trace UI; older clients remain valid because `mode` is optional.
3. Rollback: revert the backend/frontend release. `mode` is additive and ignored by older servers only if they have not been upgraded, so deploy backend before frontend.
4. No data migration or backfill; existing messages without mode metadata render as plan turns.

## Open Questions

- Whether to expose a dedicated ReAct trace API later; the persisted assistant meta is sufficient for this change and a new endpoint can be added without changing the spec contract.
- Whether ReAct should include a VLM visual observation by default; deterministic canvas summaries are used first to bound latency and cost, and the existing verify loop remains the visual QA path.
