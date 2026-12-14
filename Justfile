# AI Photo Studio — Unified Command Runner

default:
    @just --list

# Start backend development server
dev-backend:
    cd backend && uv run uvicorn app.main:app --reload --port 8000

# Start local unified ARQ background worker
dev-worker:
    cd backend && uv run arq app.worker.worker.WorkerSettings

# Start frontend development server
dev-frontend:
    cd frontend && pnpm dev

# Start local infrastructure (PostgreSQL 17, Redis 7)
infra-up:
    docker compose up -d

# Stop local infrastructure
infra-down:
    docker compose down

# Start the full Docker stack (migrate, API, worker, and web)
up:
    docker compose --profile app up -d --build

# Stop the full Docker stack; volumes and data are kept
down:
    docker compose --profile app down

# Follow logs from the full Docker stack
logs:
    docker compose --profile app logs -f

# Show status of the full Docker stack
ps:
    docker compose --profile app ps

# Run all code quality checks (Ruff, Pyright, Biome, TypeScript)
check: check-backend check-frontend

# Run every quality gate, test suite, and the offline agent evaluation
verify: check-backend check-frontend test-backend test-frontend eval

# Run backend quality checks
check-backend:
    cd backend && uv run ruff check .
    cd backend && uv run pyright

# Run frontend quality checks
check-frontend:
    cd frontend && pnpm exec biome check src
    cd frontend && pnpm typecheck

# Auto-fix code formatting and linting
lint:
    cd backend && uv run ruff check --fix . && uv run ruff format .
    cd frontend && pnpm exec biome check --write src

# Run backend unit tests
test-backend:
    cd backend && uv run pytest

# Run frontend unit tests
test-frontend:
    cd frontend && pnpm test

# Run the offline agent behavior evaluation and write JSON/Markdown reports
eval:
    cd backend && uv run pytest tests/eval -q

# Run the live agent behavior evaluation against the configured planning model
eval-live:
    cd backend && uv run python -m tests.eval --mode live

# Record the latest live report as the regression baseline (no model calls)
eval-baseline:
    cd backend && uv run python -m tests.eval --mode live --from-report artifacts/eval/live-latest.json

# Run live evaluation and promote verified passing fixtures into cases.json
eval-record:
    cd backend && uv run python -m tests.eval --mode live --record-fixtures

# Preview verified fixture updates without writing case files
eval-record-dry:
    cd backend && uv run python -m tests.eval --mode live --record-fixtures --dry-run

# Replay the latest recorded snapshot completely offline
eval-replay:
    cd backend && uv run python -m tests.eval --mode replay

# Run the model-free smoke path against a local stack (Postgres, Redis, API, worker)
smoke:
    cd backend && E2E=1 uv run pytest -m e2e tests/e2e/test_mock_pipeline.py -q -s

# Run live provider tests against NVIDIA
test-live:
    cd backend && REAL_PROVIDER_SMOKE=1 uv run pytest -m live

# Run live end-to-end tests (backend, worker, Postgres, Redis must be running)
test-e2e:
    cd backend && E2E=1 uv run pytest -m e2e

# Run browser end-to-end tests (full stack must be running)
test-frontend-e2e:
    cd frontend && pnpm exec playwright test

# Generate frontend TypeScript SDK from backend OpenAPI spec
gen-api:
    cd backend && uv run python -c "import json; from app.main import app; open('openapi.json', 'w').write(json.dumps(app.openapi(), indent=2) + '\n')"
    cd frontend && pnpm gen:api
