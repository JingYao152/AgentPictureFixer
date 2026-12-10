# Agent Planner and Plan Execution Engine

## Why

The current LangGraph planner is a keyword switch (`if "去背景" in prompt`) that understands only six hard-coded phrases, so any real user instruction outside that list silently falls back to image generation. Its plan runner also executes steps in a single loop and marks the whole plan `completed` before async steps finish, which makes multi-step HITL plans unreliable and impossible to resume after a page refresh. The tutorial's chapters 5 and 9 solve exactly this: an LLM planner bound to the real ToolRegistry signatures, plus a readiness engine that lets each async step hand off to the ARQ worker and continue the plan when it lands.

## What Changes

- Replace keyword-only decomposition with a LangChain `ChatOpenAI.bind_tools` planner that converts every registered `ToolSpec` into an OpenAI function schema, sends a canvas summary plus the user goal, and reads back `tool_calls` through LangGraph `plan -> verify -> END`. Keep the deterministic keyword planner as an offline fallback when no planning model is configured or the model call fails.
- Assemble planner output into a stable DAG: auto-assign `step_N` ids, default each step's `depends_on` to the previous step, then run the existing registry/parameter/8-step/Kahn validation.
- Add a readiness-driven plan runner: a step becomes ready only when all dependencies succeeded; `SYNC_DOCUMENT` steps execute immediately and loop forward, `ASYNC_WORKER` steps are queued and pause the plan, and the ARQ worker advances the plan when the `ToolRun` finishes.
- Add plan lifecycle actions beyond confirm: cancel remaining pending/waiting steps (cancelling queued runs), retry the last failed step, and settle the plan to `completed` / `failed` / `cancelled` only when no step is still open.
- Expose plan state for refresh recovery: `GET /api/sessions/{session_id}/plans` returns recent plans with per-step status, and surface `plan_updated` SSE events. The frontend plan card renders live statuses, calls confirm/cancel/retry, and restores the latest unfinished plan after reload.
- **BREAKING**: `PlanStatus` gains `queued`; `DAGStep.status` gains `waiting`, `queued`, and `cancelled`. OpenAPI and the generated TypeScript SDK are regenerated.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `tool-registry-and-dag-planner`: planning becomes LLM-driven with a deterministic fallback, plan assembly defaults dependencies, and execution becomes readiness-driven with cancel/retry/settle and refresh recovery.
- `async-pipeline-and-provider`: worker completion must advance its parent plan (mark the step terminal, dispatch newly ready steps, settle the plan) and emit plan-level updates alongside existing tool progress events.

## Impact

- Backend: `app/agent/graph.py`, new `app/agent/planner.py` (LLM binding + fallback), `app/agent/plan.py` (assembly/readiness/settle), `app/services/plan_svc.py`, `app/api/plans.py`, `app/worker/worker.py`, `app/schemas/plan.py`, `app/core/config.py`, Alembic migration for nullable `base_revision_id`.
- Frontend: `features/agent-bar/PlanReviewCard.tsx`, `pages/editor/StudioEditorPage.tsx`, `features/agent-bar/useSSE.ts`, regenerated `api/generated/*`.
- Dependencies: activate the already-declared `langchain-openai` dependency and add a `planner_model` setting; no new package beyond that.
- Tests: planner fallback/LLM conversion, assembly/readiness/settle unit tests, API cancel/retry/list tests, worker plan-continuation test.
