# Design: LLM Planner and Plan Execution Engine

## Context

See `proposal.md` for motivation and the delta specs for required behavior. The existing `app/agent/graph.py` is a LangGraph `plan -> validate -> execute -> END` graph where `plan` is keyword matching and `execute` only flips a status. `app/services/plan_svc.py` then runs steps in one loop, dispatches async steps but immediately marks the plan `completed`. `ExecutionPlan.dag_steps` is JSONB and `ToolRun.plan_id` already links runs to plans, so the persistence primitives needed for a resumable engine exist. `langchain-core`, `langchain-openai`, and `langgraph` are already declared dependencies; `langchain_openai` is currently unused.

## Goals / Non-Goals

**Goals:**

- LLM-first planning that understands every registered tool, with a fast deterministic fallback.
- One execution model for both sync and async steps: readiness → dispatch → terminal → advance → settle.
- Durable plan state that survives a page refresh and supports confirm, cancel, and retry.
- Keep the existing API shape (`create`/`confirm`/`cancel`) and add only the endpoints the UI needs (`list`, `retry`).

**Non-Goals:**

- No new `AgentRun`/conversation table; plan history remains `ExecutionPlan` rows.
- No token-streaming planner output and no LangGraph checkpoint persistence.
- No changes to the 21 tool definitions, provider contracts, or worker vision handlers.
- No new frontend design system; the existing `PlanReviewCard` is extended in place.

## Decisions

### 1. LLM planner module with lazy model construction and silent fallback

Add `app/agent/planner.py`:

- `build_tool_schemas()` converts each `ToolSpec.params_schema` with `langchain_core.utils.function_calling.convert_to_openai_function`, then overwrites `name`/`description` from the spec.
- `plan_with_llm(goal, canvas_context) -> list[dict] | None` constructs `ChatOpenAI(model=settings.planner_model, base_url=settings.openai_base_url, api_key=settings.openai_api_key, temperature=0)` once (cached), binds the schemas, and returns `message.tool_calls` as `{"tool": name, "params": args}`. Some OpenAI-compatible gateways return only one function call per turn, so it follows up with the prior message plus “continue with unplanned operations” until the model returns no new calls, capped at 8 steps. It returns `None` when no planner model is configured or the call raises, which triggers the existing keyword planner.
- `canvas_context` is a short deterministic string: canvas dimensions, ordered layers (`id=name` plus role and hidden flag), active layer, and revision number. It deliberately reuses the `LayerDocument` contract instead of adding new schemas.

Why not a separate provider abstraction? The OpenAI-compatible endpoint is already the project's chat/image gateway (`openai_base_url`, `openai_api_key`); `ChatOpenAI` is the smallest addition and is the tutorial's approach. Why silent fallback? Planning must stay available in offline/test environments and the API must not return a 500 because a model is down.

`PlannerConfig` is exposed as two new settings: `planner_model` (default `codex/gpt-6.1-sol`, the local Magpie chat model) and `planner_enabled` (default `True`). Tests that need determinism monkeypatch `app.agent.planner.plan_with_llm` to return `None` or a fixed list.

### 2. Assembly lives in `app/agent/plan.py`; validation stays in `validator.py`

New `app/agent/plan.py` provides pure, side-effect-free helpers over `DAGStep`:

- `assemble_steps(raw)` assigns `step_N` ids, defaults missing `depends_on` to the previous step, and stamps initial statuses (`pending` for single-step, `waiting` for multi-step).
- `ready_steps(steps)` returns steps with status `pending`, no `run_id`, and all dependencies `succeeded`.
- `settle_status(steps)` maps open/succeeded/failed/cancelled step sets to `queued`/`running`/`completed`/`failed`/`cancelled`.
- `cancel_remaining(steps)` marks `pending`/`waiting` as `cancelled` and leaves dispatched runs alone.

`validator.validate_dag_plan` keeps its current job (registry, params, 8-step cap, Kahn cycle detection) and is called after assembly. Splitting pure assembly/readiness from registry validation keeps the planner graph testable without a database and avoids rewriting the existing validator tests.

### 3. Execution engine is readiness-driven, not index-driven

`PlanService.advance_plan(plan, db)` replaces the sequential loop:

1. Load the current document once.
2. Repeat until no ready step remains: for each ready step, either mutate the document and persist a revision (`SYNC_DOCUMENT`), or create one `ToolRun`, enqueue it, and record `run_id` + `queued` (`ASYNC_WORKER`). Persist plan steps after each dispatch and emit `plan_updated`.
3. Settle the plan. If any step is `queued`/`running`, the plan stays `running`; if all unfinished steps are `waiting`, it becomes `queued`; terminal sets map to `completed`/`failed`/`cancelled`.

`confirm_plan` flips `waiting` → `pending` and calls `advance_plan`. `cancel_plan` flips `pending`/`waiting` → `cancelled`, sets queued `ToolRun`s to `cancelled`, attempts `QueueService.abort_tool_job`, then settles. `retry_plan` resets the last `failed` step to `pending`, clears `run_id`, and calls `advance_plan`.

### 4. Worker continuation via a lazy import

`worker.execute_tool_job` already holds `ToolRun.plan_id`. After the run reaches a terminal state and the run row is committed, the worker calls `PlanService.advance_after_tool_run(db, tool_run)` (lazy import inside the function to avoid the `plan_svc -> worker.publish_session_event` import cycle). That method matches the step by `run_id`, writes the terminal status, advances newly ready steps, settles the plan, and publishes `plan_updated`.

Why lazy import instead of moving `publish_session_event`? Moving it would touch every caller; one local import is a smaller diff and the cycle only exists at module import time.

### 5. Schema and migration changes

- `DAGStep.status`: add `waiting`, `queued`, `cancelled`.
- `PlanStatus`: add `queued`.
- `PlanResponse` unchanged otherwise; `GET /api/sessions/{session_id}/plans?limit=20` returns `list[PlanResponse]`.
- `ExecutionPlan.base_revision_id` becomes nullable (`op.alter_column(..., nullable=True)`) because a session may not have a revision when a plan is proposed. Existing rows are unaffected.

### 6. Frontend restores and mirrors server plan state

- `useSSE` gains `onPlanUpdated`; `plan_updated` events carry `{plan_id, status, steps}`.
- `StudioEditorPage` loads `GET .../plans` on mount and selects the newest plan with status `pending_confirm`/`queued`/`running`. SSE updates replace the active plan in place; `step_completed` also invalidates the session query.
- `PlanReviewCard` becomes status-aware: per-step status badge, confirm only for `pending_confirm`, cancel for `pending_confirm`/`queued`/`running`, retry for `failed`. The cancel button calls the cancel API rather than just hiding the card.

## Risks / Trade-offs

- **LLM planner latency/cost on every prompt** → fallback keyword planner only when the model is unconfigured or errors; planning runs at most 8 follow-up turns per user message and stops as soon as a turn adds no new step.
- **Model emits plausible but invalid tool arguments** → assembly + registry/Pydantic validation rejects the whole plan; no partial execution.
- **Worker process and API process race on the same plan JSONB** → transitions lock and reload the plan row before changing `dag_steps`. A queued `ToolRun` and its step's `run_id` are committed together; the run id is reused as the ARQ job id. Periodic reconciliation retries queued runs and advances confirmed plans after interrupted dispatch or continuation. Redis enqueue is at-least-once; the database run state prevents a duplicate message from starting an already claimed run. This does not guarantee that an external provider executes exactly once.
- **Worker interrupted during an external call** → do not automatically replay a possibly charged operation. An attempt exceeding its execution deadline becomes a visible failure that can be retried explicitly; this deadline does not assert that an external call has stopped. Every worker database write must verify the run is still running while holding its row lock through commit, so a late result cannot overwrite the failed run. Retrying creates a new run identifier.
- **Redis Pub/Sub delivery is transient** → plan state is persisted in PostgreSQL; reconciliation must not depend on an event subscriber receiving a notification. A durable event log would be needed to guarantee delivery of every transition.
- **OpenAI-compatible endpoint does not support `bind_tools`** → the call raises; `plan_with_llm` logs once and returns `None`, so the keyword fallback keeps the product usable.
- **`queued` plan status is a breaking schema addition** → SDK regenerated and the frontend treats unknown statuses as non-terminal to avoid a stuck card.
- **Cancel cannot stop a job already running in ARQ** → the worker sets the run to `cancelled` only if it has not started; a running vision call is allowed to finish, but its step is ignored by the plan.

## Migration Plan

1. Add the Alembic revision for nullable `execution_plans.base_revision_id`; run `alembic upgrade head`.
2. Deploy backend first (new endpoints are additive; `confirmed` behavior unchanged).
3. Regenerate OpenAPI and the TypeScript SDK, then deploy frontend.
4. Rollback: revert the frontend and run the Alembic downgrade; new plan rows never depended on null `base_revision_id`, and old rows remain valid.
