# Proposal: GitHub Actions CI Quality Gate (`add-ci-workflow`)

## Why

The project maintains strict local quality gates (`just verify`: Ruff, Pyright, Biome, TypeScript, backend pytest, frontend Vitest, and offline Agent evaluation), yet the repository has no `.github/workflows/` CI pipeline to enforce these checks automatically on pushes and pull requests. Adding a deterministic, zero-secret GitHub Actions workflow prevents regressions, OpenAPI contract drift, and broken frontend builds from reaching `main`.

## What Changes

- Add `.github/workflows/ci.yml` triggered on `push` to `main`, `pull_request` to `main`, and `workflow_dispatch`, with per-ref concurrency cancellation.
- Define three parallel jobs:
  - `backend-verify`: installs `libvips` and `uv` (Python 3.13), runs `uv sync --frozen`, `ruff check .`, `pyright`, `pytest` (unit tests + offline `tests/eval`), and verifies `backend/openapi.json` has no uncommitted drift from `app.openapi()`.
  - `frontend-verify`: installs Node 22 and `pnpm@10.0.0`, runs `pnpm install --frozen-lockfile`, `npx @biomejs/biome check src`, `pnpm typecheck`, `pnpm test`, and `pnpm build`.
  - `docker-validate`: validates `docker compose --profile app config --quiet` to catch Compose YAML regressions early.
- Keep all CI jobs 100% offline-model-free (no external AI provider API keys or secrets required).

## Capabilities

### New Capabilities

- `ci-pipeline`: Automated GitHub Actions quality gate enforcing backend lint/type/unit/eval/OpenAPI-drift checks, frontend lint/type/unit/build checks, and Compose configuration validation without external provider secrets.

### Modified Capabilities

<!-- None. -->

## Impact

- **CI/CD**: New `.github/workflows/ci.yml`.
- **Production code / LayerDocument / ToolSpec**: Unchanged.
