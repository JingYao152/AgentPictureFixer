# Design: GitHub Actions CI Quality Gate

## Workflow Structure (`.github/workflows/ci.yml`)

- **Triggers**:
  - `push`: `branches: [main]`
  - `pull_request`: `branches: [main]`
  - `workflow_dispatch`
- **Permissions**: Least-privilege `contents: read`.
- **Concurrency**: `group: ci-${{ github.workflow }}-${{ github.ref }}` with `cancel-in-progress: true`.

## Jobs

1. **`backend-verify` (`ubuntu-latest`, `defaults.run.working-directory: backend`)**:
   - `sudo apt-get update && sudo apt-get install -y --no-install-recommends libvips fontconfig fonts-noto-cjk` (matches `backend/Dockerfile` runtime dependencies for `pyvips` and CJK text export tests).
   - `astral-sh/setup-uv@v5` with `enable-cache: true`, `cache-dependency-glob: "backend/uv.lock"`, and `python-version: "3.13"`.
   - `uv sync --frozen`.
   - Run:
     - `uv run ruff check .`
     - `uv run pyright` (picks up `backend/pyproject.toml` from `working-directory: backend`)
     - `uv run pytest` (includes `tests/eval` offline suite; `e2e` and `live` markers are skipped by default).
     - OpenAPI drift check: export `app.openapi()` to `/tmp/openapi.generated.json` with `json.dumps(app.openapi(), indent=2)` and `diff -u openapi.json /tmp/openapi.generated.json`.
2. **`frontend-verify` (`ubuntu-latest`, `defaults.run.working-directory: frontend`)**:
   - `pnpm/action-setup@v4` with `version: 10.0.0`.
   - `actions/setup-node@v4` with `node-version: "22"`, `cache: "pnpm"`, and `cache-dependency-path: frontend/pnpm-lock.yaml`.
   - `pnpm install --frozen-lockfile`.
   - Run:
     - `pnpm exec biome check src`
     - `pnpm typecheck`
     - `pnpm test`
     - `pnpm build`
3. **`docker-validate` (`ubuntu-latest`)**:
   - Run `docker compose --profile app config --quiet` to verify `docker-compose.yml` interpolation and schema validity without requiring `.env`.
