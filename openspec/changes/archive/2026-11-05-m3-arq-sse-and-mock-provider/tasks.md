## 1. Vision Providers & Mock Engine

- [x] 1.1 Implement abstract `BaseVisionProvider` in `backend/app/providers/base.py` defining standard async vision operations, and verify via `cd backend && uv run pyright app/providers/base.py`
- [x] 1.2 Implement `MockVisionProvider` in `backend/app/providers/mock_provider.py` using `pyvips` with procedural gradients, alpha cutouts, and BlurHash extraction, and verify via `cd backend && uv run pyright app/providers/mock_provider.py`
- [x] 1.3 Write provider unit tests in `backend/tests/test_providers.py`, and verify via `cd backend && uv run pytest tests/test_providers.py`

## 2. ARQ Worker & Redis Pub/Sub Event Pipeline

- [x] 2.1 Implement ARQ worker settings and job tasks in `backend/app/worker/worker.py` with `tool_runs.id == ARQ job_id` and Redis Pub/Sub broadcasting, and verify via `cd backend && uv run pyright app/worker/worker.py`
- [x] 2.2 Implement Redis connection manager and job queueing service in `backend/app/services/queue_svc.py`, and verify via `cd backend && uv run pyright app/services/queue_svc.py`
- [x] 2.3 Write worker and queue unit tests in `backend/tests/test_worker.py`, and verify via `cd backend && uv run pytest tests/test_worker.py`

## 3. FastAPI SSE Stream & Candidate Generation Endpoints

- [x] 3.1 Implement SSE event schemas in `backend/app/schemas/sse.py` and race-free SSE endpoint (`GET /api/sessions/{session_id}/events`) in `backend/app/api/events.py`, and verify via `cd backend && uv run pyright app/api/events.py`
- [x] 3.2 Implement candidate generation and async execution endpoints in `backend/app/api/sessions.py`, and verify via `cd backend && uv run pyright app/api/sessions.py`
- [x] 3.3 Write SSE and async session integration tests in `backend/tests/test_events.py`, and verify via `cd backend && uv run pytest tests/test_events.py`

## 4. OpenAPI Sync, Frontend SSE Hook & Dynamic Island AgentBar

- [x] 4.1 Update OpenAPI specification and re-generate frontend TypeScript SDK, and verify via `just gen-api && cd frontend && pnpm tsc --noEmit`
- [x] 4.2 Implement React SSE hook (`useSSE.ts`) and Dynamic Island AgentBar (`AgentBar.tsx`) with animated progress in `frontend/src/features/agent-bar/`, and verify via `cd frontend && pnpm tsc --noEmit && npx @biomejs/biome check src/features/agent-bar`
- [x] 4.3 Run full project verification across backend and frontend, and verify via `just check`
