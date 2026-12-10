# Change: Harden Editor Architecture and Release CI (P0)

## Why

As AI Photo Studio transitions from feature development to production release readiness, three engineering gaps remain on `main` (`fce18eb`):

1. **Monolithic Editor Orchestration**: `frontend/src/pages/editor/StudioEditorPage.tsx` has grown to **1,698 lines**, coupling SSE event handling, Agent turn/plan lifecycles, split-compare revision state, brush/SAM selection orchestration, clipboard/file image import, candidate selection, export downloads, and toast/conflict recovery inside a single component. This makes regressions hard to isolate and blocks fast iteration on upcoming P1 editor capabilities.
2. **Incomplete CI Release Gates**: `.github/workflows/ci.yml` runs unit tests and `vite build`, but neither executes Playwright E2E flows against a live backend + ARQ worker stack in mock mode nor guards frontend bundle size and `onnxruntime-web` lazy-loading. Currently, `frontend/vite.config.ts` has no `manualChunks` configuration, producing a single ~1.2 MB raw (~361 KB gzip) `index-*.js` entry bundle alongside the 28 MB `.wasm` runtime.
3. **Manual Pre-Release Verification**: `docs/deployment.md` documents local Docker Compose startup and basic health commands, but lacks an automated, zero-secret release readiness verification script and Staging/Production checklist covering real model provider capabilities, SAM2 `.onnx` / `.wasm` asset serving with CORS and `Content-Type` headers, object storage writability/reachability, and Alembic migration head / ARQ worker liveness.

## What Changes

1. **StudioEditorPage Modular Hook & Subcomponent Decomposition (`studio-layout`)**:
   - Extract 5 cohesive, strictly typed domain hooks under `frontend/src/pages/editor/hooks/` (each ≤ 380 lines) with an explicit acyclic dependency chain:
     - `useEditorNotices` — toast notifications (reusing `EditorToastTone`, including `"info"`), auto-dismiss timers, and `job.revision_conflict` recovered-asset mounting.
     - `useSplitCompare` — revision history queries, split-compare baseline selection, clip geometry, asset URL remapping, divider pointer/keyboard handlers, and revision revert mutations.
     - `useEditorSelection` — brush mask history, selection commit/undo/redo/clear, SAM point-click segmentation, hover preview wiring, and post-selection AI tool handoff.
     - `useEditorAgentSession` — SSE event subscription (`useSSE`), conversation message/plan queries, abortable agent turns, plan confirm/cancel/retry, live ReAct trace state, and drawer expansion coordination.
     - `useEditorDocumentActions` — image layer upload/drop/paste import (20 MB / MIME validation), layer adjustment/transform updates, text-stage click creation, session rename, candidate drawer selection/insertion, and single/batch ZIP export downloads.
   - Extract presentational JSX subcomponents (`StudioBottomDock`, `CompareFloatingIsland`) under `frontend/src/pages/editor/components/` so `frontend/src/pages/editor/StudioEditorPage.tsx` drops from 1,698 lines to **≤ 400 lines** as a thin composition shell, preserving all `LayerDocument` and `ToolSpec` contracts and keeping existing `StudioEditorPage.test.tsx` passing alongside new unit tests for each extracted hook.

2. **CI Mock-Mode E2E & Frontend Bundle/ONNX Guard (`ci-pipeline`)**:
   - Configure Vite vendor chunk splitting (`manualChunks` with strict pnpm package matching, including `scheduler` in `vendor-react`, without `framer-motion`) and `preview.port: 5173` + `preview.proxy` in `frontend/vite.config.ts`.
   - Add `frontend/scripts/check-bundle-budget.mjs` (`pnpm check:bundle`) and run it inside `frontend-verify` to enforce entry JS/CSS gzip budgets and guarantee `onnxruntime-web` (`ort*.js`, `ort*.wasm`) is never statically imported by initial JS chunks or preloaded by `dist/index.html` (while permitting Vite `__vite__mapDeps` dynamic-import string tables).
   - Add an `e2e-mock` job in `.github/workflows/ci.yml` (`needs: [backend-verify, frontend-verify]`) with Postgres 17 + Redis 7 service containers (`ports` mapped), `libvips fontconfig fonts-noto-cjk` system deps, Alembic migration, mock-mode API + ARQ worker + built frontend preview server, cached Playwright Chromium install (`pnpm exec playwright install --with-deps chromium`), strict stack readiness gate (`E2E_REQUIRE_STACK=1`, zero silent `test.skip`), deterministic Chromium Playwright suite (`auth`, `commercial-features`, `editor-polish`), and failure artifact upload (`frontend/test-results/`).

3. **Release Readiness Script, CORS/ONNX Serving & Deployment Docs (`deployment`)**:
   - Add a zero-secret, stdlib-only Python CLI script `scripts/release-readiness-check.py` (with human-readable + `--json` output and configurable flags/env vars including `--auth-token` for PAT `Authorization: Bearer`, `--session-cookie` for JWT `Cookie: access_token=...`, and `--local-storage-dir`) that verifies:
     - API `/api/health` and SPA deep-link routing;
     - Provider capability status (`/api/providers/capabilities`) with optional `--require-real-providers` Staging/Production gate;
     - SAM2 `.onnx` decoder endpoint (`/api/sessions/segmentation/decoder-model`) and `.wasm` static asset `Content-Type`, `Cache-Control`, `gzip`, `404` non-fallback, and strict CORS preflight headers (`Access-Control-Allow-Origin == {origin}` under `allow_credentials=True`);
     - Object storage readiness (`local` directory write probe via `--local-storage-dir` or S3/R2 bucket reachability treating unsigned `403` as reachable without logging credentials);
     - Alembic migration head alignment (`current == head`) and ARQ worker health heartbeat over Redis (supporting `AUTH`, `SELECT`, and `rediss://`).
   - Support configurable `CORS_ALLOW_ORIGINS` (defaulting to local dev origins + normalized `FRONTEND_BASE_URL`) in `backend/app/core/config.py` & `backend/app/main.py`, and add an isolated `location ~* \.onnx$` block in `frontend/nginx.conf` (without overriding `mime.types` via `types { ... }` in the combined static block).
   - Expand `docs/deployment.md` with a Staging/Production release readiness checklist, CORS configuration guide, and readiness script usage examples.

## Impact

- **Affected Specs**:
  - `studio-layout` (ADDED: modular hook and subcomponent decomposition contract for `StudioEditorPage`)
  - `ci-pipeline` (MODIFIED: frontend quality gate; ADDED: bundle/ONNX lazy-load guard and mock-mode Playwright E2E job)
  - `deployment` (MODIFIED: production web image/reverse proxy and deployment documentation; ADDED: release readiness verification script and configurable CORS / `.onnx` asset delivery)
- **Affected Code (during implementation phase)**:
  - `frontend/src/pages/editor/StudioEditorPage.tsx`, `frontend/src/pages/editor/hooks/*`, `frontend/src/pages/editor/components/*`
  - `frontend/vite.config.ts`, `frontend/package.json`, `frontend/scripts/check-bundle-budget.mjs`, `.github/workflows/ci.yml`
  - `scripts/release-readiness-check.py`, `backend/app/core/config.py`, `backend/app/main.py`, `frontend/nginx.conf`, `docs/deployment.md`
- **Contract Compatibility**: Zero breaking changes to `LayerDocument`, `ToolSpec`, or `backend/openapi.json` schemas.
