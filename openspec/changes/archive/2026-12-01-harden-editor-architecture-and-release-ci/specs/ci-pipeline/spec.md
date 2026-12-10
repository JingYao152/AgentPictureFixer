## MODIFIED Requirements

### Requirement: Automated Frontend and Compose Quality Gate

The workflow SHALL include `frontend-verify` and `docker-validate` jobs that enforce Biome lint, TypeScript `tsc -b`, Vitest unit tests, production Vite build, frontend bundle budget and ONNX lazy-load checks (`pnpm check:bundle`), and `docker compose --profile app config --quiet` without external credentials.

#### Scenario: Frontend job catches lint, type, unit test, or build failure
- **WHEN** a commit introduces a Biome, TypeScript, Vitest, or Vite build error
- **THEN** the `frontend-verify` job MUST fail on the pull request before merge

#### Scenario: Frontend job catches bundle budget or ONNX lazy-load regression
- **WHEN** a commit breaks the frontend bundle budget or leaks `onnxruntime-web` into the initial HTML/entry chunk
- **THEN** `pnpm check:bundle` MUST fail inside `frontend-verify` before merge

#### Scenario: Compose validation catches invalid service configuration
- **WHEN** `docker-compose.yml` contains invalid syntax or broken interpolation
- **THEN** the `docker-validate` job MUST fail on the pull request

## ADDED Requirements

### Requirement: Frontend Bundle Budget and ONNX Lazy-Load Guard

`frontend/vite.config.ts` SHALL split stable vendor chunks via `manualChunks` (using strict pnpm package-name matching with `scheduler` in `vendor-react`, without unused `framer-motion`) while keeping `onnxruntime-web` dynamically imported, and `frontend/scripts/check-bundle-budget.mjs` (`pnpm check:bundle`) SHALL verify `frontend/dist/` size budgets and ONNX lazy-load isolation after every production build.

#### Scenario: Oversized entry bundle fails CI
- **WHEN** the gzipped entry JS chunk (`index-*.js`) exceeds 250 KB, total initial-load JS (entry + `modulepreload` chunks in `dist/index.html`) exceeds 420 KB gzip, or entry CSS (`index-*.css`) exceeds 25 KB gzip
- **THEN** `pnpm check:bundle` MUST print the measured raw and gzip sizes against each threshold and exit with a non-zero status code

#### Scenario: Static ONNX import or preload leaks into initial HTML
- **WHEN** `dist/index.html` includes a `<script>` or `<link rel="modulepreload">` referencing `ort`, `onnxruntime`, or `.wasm`, or an initial JS chunk contains a static `import ... from "./ort..."` statement (while allowing Vite `__vite__mapDeps` dynamic-import path strings)
- **THEN** `pnpm check:bundle` MUST fail with a diagnostic naming the offending file

### Requirement: Mock-Mode Playwright E2E CI Gate

`.github/workflows/ci.yml` SHALL include an `e2e-mock` job gated by `needs: [backend-verify, frontend-verify]` that provisions Postgres 17 and Redis 7 service containers with mapped `ports`, installs `libvips`, `fontconfig`, and `fonts-noto-cjk`, runs Alembic migrations, boots the mock-mode API (`VISION_PROVIDER_MODE=mock`), ARQ worker, and built frontend preview (`preview.port: 5173` + `preview.proxy`) without external AI secrets, installs cached Playwright Chromium (`pnpm exec playwright install --with-deps chromium`), executes Chromium Playwright E2E specs with `E2E_REQUIRE_STACK=1`, and uploads `frontend/test-results/` on failure.

#### Scenario: Mock-mode E2E verifies full stack on pull request
- **WHEN** a pull request passes `backend-verify` and `frontend-verify`
- **THEN** `e2e-mock` MUST run `e2e/auth.spec.ts`, `e2e/commercial-features.spec.ts`, and `e2e/editor-polish.spec.ts` against the live mock stack without external provider API keys

#### Scenario: Unhealthy stack fails loudly instead of silently skipping
- **WHEN** the API, ARQ worker, Redis, or frontend server fails to become ready in `e2e-mock` with `E2E_REQUIRE_STACK=1`
- **THEN** the job MUST fail with a non-zero exit code rather than silently skipping E2E specs via `test.skip`

#### Scenario: Failure artifacts are preserved for debugging
- **WHEN** any Playwright assertion fails in `e2e-mock`
- **THEN** the workflow MUST upload `frontend/test-results/` traces and screenshots as a job artifact
