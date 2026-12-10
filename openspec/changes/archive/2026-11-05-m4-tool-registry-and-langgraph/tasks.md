## 1. ToolRegistry & 21 ToolSpecs

- [x] 1.1 Implement `ToolSpec` and `ToolRegistry` in `backend/app/tools/registry.py` with argument validation schemas, and verify via `cd backend && uv run pyright app/tools/registry.py`
- [x] 1.2 Implement all 21 tool parameter schemas and registration entries (12 sync + 9 async) in `backend/app/tools/defs.py`, and verify via `cd backend && uv run pyright app/tools/defs.py`
- [x] 1.3 Write tool registry unit tests in `backend/tests/test_tools.py`, and verify via `cd backend && uv run pytest tests/test_tools.py`

## 2. LangGraph State Machine & DAG Validator

- [x] 2.1 Implement plan data contracts and schemas (`DAGStep`, `PlanState`, `PlanResponse`) in `backend/app/schemas/plan.py`, and verify via `cd backend && uv run pyright app/schemas/plan.py`
- [x] 2.2 Implement DAG plan validator with Kahn's cycle detection and max 8 step enforcement in `backend/app/agent/validator.py`, and verify via `cd backend && uv run pyright app/agent/validator.py`
- [x] 2.3 Implement LangGraph StateGraph (`Plan -> Validate -> Execute`) in `backend/app/agent/graph.py`, and verify via `cd backend && uv run pyright app/agent/graph.py`
- [x] 2.4 Write DAG validation and LangGraph unit tests in `backend/tests/test_agent.py`, and verify via `cd backend && uv run pytest tests/test_agent.py`

## 3. HITL Plan Management Endpoints & Execution Runner

- [x] 3.1 Implement plan generation and confirmation REST endpoints in `backend/app/api/plans.py`, and verify via `cd backend && uv run pyright app/api/plans.py`
- [x] 3.2 Implement topological step runner executing sync tools in-process and dispatching async tools in `backend/app/services/plan_svc.py`, and verify via `cd backend && uv run pyright app/services/plan_svc.py`
- [x] 3.3 Write plan API integration tests in `backend/tests/test_plans.py`, and verify via `cd backend && uv run pytest tests/test_plans.py`

## 4. OpenAPI Contract Sync & Frontend HITL Review Card

- [x] 4.1 Update OpenAPI specification and re-generate frontend TypeScript SDK, and verify via `just gen-api && cd frontend && pnpm tsc --noEmit`
- [x] 4.2 Implement frontend multi-step plan confirmation review card (`PlanReviewCard.tsx`) in `frontend/src/features/agent-bar/`, and verify via `cd frontend && pnpm tsc --noEmit && npx @biomejs/biome check src/features/agent-bar`
- [x] 4.3 Run full project verification across backend and frontend, and verify via `just check`
