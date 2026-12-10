# Contributing to AI Photo Studio

Thank you for your interest in contributing to **AI Photo Studio** (`AgentPictureFixer`)!

## Prerequisites

- **Python 3.13+** with [`uv`](https://docs.astral.sh/uv/)
- **Node.js 22+** with [`pnpm`](https://pnpm.io/) (v10+)
- **Docker & Docker Compose** (for PostgreSQL 17, Redis 7, and full-stack runs)
- **[`just`](https://github.com/casey/just)** command runner
- System libraries for local backend development: `libvips` (e.g., `brew install vips` on macOS or `sudo apt-get install libvips` on Ubuntu)

## Local Development Setup

```bash
cp .env.example .env
cd backend && uv sync --frozen && cd ..
cd frontend && pnpm install --frozen-lockfile && cd ..
just infra-up          # Start PostgreSQL 17 and Redis 7
just dev-backend       # Start FastAPI (:8000)
# In separate terminals:
cd backend && uv run arq app.worker.worker.WorkerSettings
just dev-frontend      # Start Vite dev server (:5173)
```

## Engineering Conventions

Please read [`CONSTITUTION.md`](CONSTITUTION.md) and [`ARCHITECTURE.md`](ARCHITECTURE.md) before making architectural changes:

1. **Contract-First OpenAPI Sync**: Backend Pydantic v2 schemas (`backend/app/schemas/`) are the Single Source of Truth. After modifying API schemas or endpoints, regenerate the TypeScript SDK:
   ```bash
   just gen-api
   ```
2. **Backend Style & Typing**: Follow the Google Python Style Guide with 100% type annotations and Google docstrings. Do not place runtime-evaluated Pydantic/SQLAlchemy/FastAPI types inside `if TYPE_CHECKING:` blocks.
3. **Frontend State & UI**: TanStack Query owns server state; Zustand owns transient viewport state. Use Apple HIG `ScrubberSlider` rather than raw `<input type="range">`.
4. **OpenSpec Workflow**: Substantial features and architectural changes are proposed under `openspec/changes/<change-id>/` (`proposal.md`, `design.md`, `tasks.md`, and delta `specs/`) and validated with `openspec validate <change-id>` before merging.

## Verification Gates

Run all quality gates before opening a pull request:

```bash
just verify
```

This runs:
- `cd backend && uv run ruff check .`
- `cd backend && uv run pyright`
- `cd frontend && pnpm exec biome check src`
- `cd frontend && pnpm typecheck`
- `cd backend && uv run pytest`
- `cd frontend && pnpm test`
- `cd backend && uv run pytest tests/eval -q`

If you modify backend API schemas, also verify there is no OpenAPI drift (`git diff backend/openapi.json frontend/src/api/generated`).

## Pull Request Process

1. Fork the repository and create a feature branch from `main` (e.g., `feat/my-feature` or `fix/my-fix`).
2. Keep commits focused and use [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`, `chore:`, `test:`).
3. Ensure `just verify` and `pnpm build && pnpm check:bundle` pass locally.
4. Never commit `.env` files, API keys, or local artifacts.
5. Fill out the PR template and link any related issues.
