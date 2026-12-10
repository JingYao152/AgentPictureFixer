## 1. Contracts and Schemas

- [x] 1.1 Add `AgentExecutionMode` (`auto`/`react`/`plan`) and optional `mode` to `CreateAgentTurnRequest`; add `resolved_mode`, `iterations`, and `stop_reason` to `AgentTurnResponse` with backward-compatible defaults. Verify with `cd backend && uv run python -c "from app.schemas.agent import CreateAgentTurnRequest, AgentTurnResponse; print(CreateAgentTurnRequest.model_json_schema())"`.
- [x] 1.2 Add bounded trace schemas (`ReactTraceEntry` with iteration, tool, params summary, status, revision id, observation; optional `ReactTurnTrace`) for persistence and API validation. Verify with a new schema unit test in `backend/tests/test_agent_execution_modes.py`.
- [x] 1.3 Confirm the change needs no Alembic migration; run `cd backend && uv run alembic heads` and record that only `agent_messages.meta` JSONB is used.

## 2. Mode Router

- [x] 2.1 Implement `backend/app/agent/mode_router.py` with deterministic rules: explicit override, iterative markers → `react`, multi-action/async/destructive → `plan`, advisory/ambiguous → `clarify`, default → `plan`. Verify with `cd backend && uv run pytest tests/test_agent_mode_router.py -q`.
- [x] 2.2 Implement the clarification path: planner call without tool bindings, one question or up to three concrete options, deterministic template fallback. Verify with router tests covering Chinese and English prompts and a model-failure fallback.
- [x] 2.3 Add tests proving `auto` never routes a single explicit sync edit away from the existing single-step plan behavior, and explicit `react`/`plan` bypasses all markers. Run `cd backend && uv run pytest tests/test_agent_mode_router.py -q`.

## 3. ReAct State Machine

- [x] 3.1 Add `backend/app/agent/react.py` with a LangGraph `Reason -> Act -> Observe -> End` graph, a bounded state (iteration, trace, last tool signature, stop reason, handoff plan), and dependency-injected model/tool functions for tests. Verify with `cd backend && uv run pytest tests/test_agent_react.py -q`.
- [x] 3.2 Implement the `Reason` node using the existing planner model construction, canvas summary, conversation history, and ToolRegistry signatures; parse a single tool call or final text. Verify with fake-model tests for tool call, final text, and invalid output.
- [x] 3.3 Implement the `Act` node with `ToolRegistry.get_spec(...).validate_params`, `apply_sync_tool_to_document`, and `commit_revision`; re-read the current revision before each act and abort on revision conflict. Verify two sequential sync iterations create two revisions and the second observation exposes the first edit.
- [x] 3.4 Implement guardrails: max 6 iterations, stop after 2 consecutive identical tool calls, reject locked-layer mutations before execution, and preserve prior revisions on tool failure. Verify each stop reason with targeted tests in `tests/test_agent_react.py`.
- [x] 3.5 Implement async handoff: when the selected tool is `ASYNC_WORKER`, end the graph with `stop_reason="async_handoff"` and return the tool/params for a one-step plan. Verify no inline execution and no extra iteration in tests.

## 4. Agent Service Integration

- [x] 4.1 Update `backend/app/services/agent_svc.py::create_turn` to accept `mode`, call the router, and dispatch to `clarify`, `react`, or the existing `plan_graph`. Verify with API/service tests for all three branches.
- [x] 4.2 Persist requested/resolved mode, iterations, stop reason, and bounded `react_trace` in user/assistant message meta; return the same fields in `AgentTurnResponse`. Verify with a test that reloads messages and checks the trace.
- [x] 4.3 Reuse the existing history loader for ReAct; add a compact summary of prior ReAct steps (tool, relevant params, status, revision) and ensure full documents/assets are excluded. Verify a follow-up "再亮一点，大小保持" test sees the current exposure and scale.
- [x] 4.4 Implement async handoff persistence: create a one-step `ExecutionPlan`, persist user/assistant messages, and call `PlanService.advance_plan` with existing single-step auto-execution semantics. Verify a test using `remove_background` receives a plan and no second ReAct iteration.
- [x] 4.5 Define failure persistence for ReAct: completed revisions remain, the assistant message carries `stop_reason`/error/trace, and no orphan user message is left. Verify with a simulated second-iteration tool failure test.

## 5. API and SSE

- [x] 5.1 Update `backend/app/api/agent.py` to validate and pass `mode`; return `resolved_mode`, `iterations`, `stop_reason`; map invalid mode and planner errors to the existing error envelope. Verify with `cd backend && uv run pytest tests/test_agent_execution_modes.py -q`.
- [x] 5.2 Add an `agent_step` event publisher using the existing session Redis channel/SSE endpoint, with session id, turn/message id, iteration, tool, status, revision id, and bounded observation. Verify event payloads in a backend SSE test.
- [x] 5.3 Update `frontend/src/api/generated/` via `just gen-api`; verify the generated types expose `mode`, `resolved_mode`, `iterations`, and `stop_reason` with `cd frontend && pnpm typecheck`.

## 6. Frontend

- [x] 6.1 Add a three-option mode selector (`自动` / `ReAct` / `计划执行`) to `AgentBar` with Apple HIG styling, default `auto`, and disabled state while a turn or task runs. Verify with `cd frontend && pnpm test -- src/features/agent-bar/__tests__/AgentBar.test.tsx`.
- [x] 6.2 Wire `StudioEditorPage` to hold the selected mode, send it with `createAgentTurnApiSessionsSessionIdAgentTurnsPost`, and display the resolved mode badge. Verify with a component test that asserts the request body and the rendered badge.
- [x] 6.3 Add a `ReactTraceList` component and extend `useSSE` to handle `agent_step`; render tool, status, revision, and observation for ReAct turns only. Verify with `frontend/src/features/agent-bar/__tests__/useSSE.test.tsx` and a new trace component test.
- [x] 6.4 Add localized strings for the selector, resolved-mode badge, async handoff, stop reasons, and ReAct trace in `zh-CN.json` and `en.json`. Verify `cd frontend && pnpm typecheck` and the AgentBar tests.
- [x] 6.5 Keep `PlanReviewCard` as the only plan-mode review UI; ensure ReAct turns do not render a plan card and plan turns do not render a ReAct trace. Verify with component tests for both modes.
- [x] 6.6 Confirm refresh recovery: mode, trace, and plan status are reconstructed from persisted messages/plans without relying on SSE replay. Verify with a frontend test that remounts with persisted data.

## 7. Evaluation and Documentation

- [x] 7.1 Extend `backend/tests/eval/models.py` and `runner.py` with optional expected `mode`, `resolved_mode`, `max_iterations`, and scripted multi-turn responses, while keeping existing cases valid. Verify with `cd backend && uv run pytest tests/eval -q`.
- [x] 7.2 Add eval cases for iterative ReAct routing, multi-step plan routing, ambiguous clarification, explicit override, max iterations, duplicate tool, and async handoff. Verify `just eval` from the repository root reports the new cases.
- [x] 7.3 Update `ARCHITECTURE.md` and `docs/interview/` with the two modes, the auto-router rules, the async handoff, and the revision/confirmation trade-offs. Verify the documents reference the implemented files and passing tests.
- [x] 7.4 Run a manual browser acceptance: select Auto, ReAct, and Plan; submit an iterative prompt, a multi-step prompt, and an ambiguous prompt; refresh after each; capture traces and revisions. Verify the observed behavior matches the spec scenarios.

## 8. Final Verification

- [x] 8.1 Run backend quality gates: `cd backend && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest`. All must pass.
- [x] 8.2 Run frontend quality gates: `cd frontend && npx @biomejs/biome check src && pnpm typecheck && pnpm test`. All must pass.
- [x] 8.3 Run `just verify` (backend/frontend checks, tests, and offline eval) and confirm the new eval cases are included.
- [x] 8.4 Update this change's checkboxes only after the corresponding commands pass; leave any failure with the command output and the shortest reproduction step.
