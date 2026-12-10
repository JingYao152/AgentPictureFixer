## 1. Version Control & Repository Baseline

- [x] 1.1 Initialize Git repository in project root and verify clean initialization via `git status`
- [x] 1.2 Create comprehensive root `.gitignore` covering Python/uv, Node/pnpm, macOS, Docker volumes, and AI model binaries, and verify rules via `git check-ignore`
- [x] 1.3 Copy blueprint document to root `ARCHITECTURE.md` and write root `CLAUDE.md` engineering constitution, and verify files exist

## 2. Backend Workspace Setup

- [x] 2.1 Scaffold `backend/` directory tree (`app/`, `core/`, `models/`, `schemas/`, `api/`, `services/`, `agent/`, `tools/`, `providers/`, `worker/`) and write `backend/CLAUDE.md`
- [x] 2.2 Create `backend/pyproject.toml` enforcing Python 3.13+, Ruff with `preview = true` and `flake8-type-checking` runtime whitelist, and Pyright `strict` mode
- [x] 2.3 Initialize virtual environment using `uv` and verify `uv run ruff check .` passes cleanly

## 3. Frontend Workspace Setup

- [x] 3.1 Scaffold `frontend/` directory tree (`src/api/`, `src/styles/`, `src/components/`, `src/features/`, `src/stores/`) and write `frontend/CLAUDE.md`
- [x] 3.2 Create `frontend/package.json` locking React 19, `react-konva`, Zustand, TanStack Query, Motion, and Biome/TypeScript tooling
- [x] 3.3 Create `frontend/src/styles/apple-theme.css` with Apple Design Tokens and configure Vite / Tailwind CSS v4

## 4. Local Infrastructure & Tooling Orchestration

- [x] 4.1 Create `docker-compose.yml` for PostgreSQL 17, Redis 7, and RustFS services
- [x] 4.2 Create root `Justfile` with commands (`dev-backend`, `dev-frontend`, `check`, `lint`) and verify `just --list` works
- [x] 4.3 Update `openspec/config.yaml` with architecture context and linting rules
- [x] 4.4 Commit initial scaffolding to Git repository and verify clean working directory
