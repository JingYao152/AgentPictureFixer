# Implementation Tasks: Harden Editor Architecture and Release CI (P0)

## Phase 1: StudioEditorPage Modular Hook & Subcomponent Decomposition

- [x] 1.1 Extract `frontend/src/pages/editor/hooks/useEditorNotices.ts` (toast queue reusing `EditorToastTone` including `"info"`, 4.5s auto-dismiss, `job.revision_conflict` recovered-asset mounting) and add `frontend/src/pages/editor/hooks/__tests__/useEditorNotices.test.ts`.
  - Verification: `cd frontend && pnpm test src/pages/editor/hooks/__tests__/useEditorNotices.test.ts && pnpm typecheck`
- [x] 1.2 Extract `frontend/src/pages/editor/hooks/useSplitCompare.ts` (revision history queries, split baseline selection, clip geometry, asset URL remapping, divider pointer/keyboard handlers, revert mutation) and add `frontend/src/pages/editor/hooks/__tests__/useSplitCompare.test.ts`.
  - Verification: `cd frontend && pnpm test src/pages/editor/hooks/__tests__/useSplitCompare.test.ts && pnpm typecheck`
- [x] 1.3 Extract `frontend/src/pages/editor/hooks/useEditorSelection.ts` (brush mask local history, commit/undo/redo/clear, SAM point-click segmentation, hover preview wiring, AI tool handoff) and add `frontend/src/pages/editor/hooks/__tests__/useEditorSelection.test.ts`.
  - Verification: `cd frontend && pnpm test src/pages/editor/hooks/__tests__/useEditorSelection.test.ts && pnpm typecheck`
- [x] 1.4 Extract `frontend/src/pages/editor/hooks/useEditorAgentSession.ts` (`useSSE` wiring, messages/plans queries, abortable agent turns, plan confirm/cancel/retry, live ReAct steps, drawer expansion) and add `frontend/src/pages/editor/hooks/__tests__/useEditorAgentSession.test.ts`.
  - Verification: `cd frontend && pnpm test src/pages/editor/hooks/__tests__/useEditorAgentSession.test.ts && pnpm typecheck`
- [x] 1.5 Extract `frontend/src/pages/editor/hooks/useEditorDocumentActions.ts` (image upload/drop/paste import with 20 MB & MIME validation, layer adjustments/updates, text-stage click, session rename, candidate selection/insertion, single & batch ZIP export) and add `frontend/src/pages/editor/hooks/__tests__/useEditorDocumentActions.test.ts`.
  - Verification: `cd frontend && pnpm test src/pages/editor/hooks/__tests__/useEditorDocumentActions.test.ts && pnpm typecheck`
- [x] 1.6 Extract presentational JSX subcomponents (`frontend/src/pages/editor/components/StudioBottomDock.tsx`, `frontend/src/pages/editor/components/CompareFloatingIsland.tsx`), refactor `frontend/src/pages/editor/StudioEditorPage.tsx` to compose the 5 hooks and subcomponents, enforce line budgets (`StudioEditorPage.tsx` ≤ 400 lines, each hook ≤ 380 lines), and verify zero regressions.
  - Verification: `wc -l frontend/src/pages/editor/StudioEditorPage.tsx frontend/src/pages/editor/hooks/*.ts && cd frontend && pnpm exec biome check src && pnpm typecheck && pnpm test`

## Phase 2: Vite Chunk Splitting, Bundle/ONNX Guard & CI Mock E2E

- [x] 2.1 Update `frontend/vite.config.ts` to add `build.rollupOptions.output.manualChunks` (strict pnpm package-name matching: `vendor-react` with `scheduler`, `vendor-konva`, `vendor-motion` without `framer-motion`, `vendor-query`; excluding `onnxruntime-web`) and `preview.port: 5173` + `preview.proxy` (`/api`, `/mcp` → `http://127.0.0.1:8000`).
  - Verification: `cd frontend && pnpm build && ls -lh dist/assets/`
- [x] 2.2 Implement `frontend/scripts/check-bundle-budget.mjs` enforcing entry JS gzip ≤ 250 KB, total initial-load JS gzip ≤ 420 KB, entry CSS gzip ≤ 25 KB, zero `ort`/`onnxruntime`/`.wasm` `<script>` or `modulepreload` in `dist/index.html`, and zero static `import ... from "./ort..."` in initial JS chunks (allowing `__vite__mapDeps` dynamic-import path strings); register `"check:bundle"` in `frontend/package.json`.
  - Verification: `cd frontend && pnpm build && pnpm check:bundle`
- [x] 2.3 Update `frontend/e2e/stack.ts` and E2E specs to support `E2E_REQUIRE_STACK=1` so CI fails loudly instead of calling `test.skip` when any service is down.
  - Verification: `cd frontend && pnpm exec tsc -p tsconfig.e2e.json --noEmit`
- [x] 2.4 Update `.github/workflows/ci.yml`: add `pnpm check:bundle` to `frontend-verify` and add the `e2e-mock` job (`needs: [backend-verify, frontend-verify]`, Postgres 17 + Redis 7 services with mapped `ports`, `libvips fontconfig fonts-noto-cjk`, cached `pnpm exec playwright install --with-deps chromium`, Alembic upgrade, mock API + ARQ worker + `vite preview`, `E2E_REQUIRE_STACK=1` Chromium Playwright suite `auth.spec.ts` / `commercial-features.spec.ts` / `editor-polish.spec.ts`, upload `frontend/test-results/` on failure).
  - Verification: `python3 -c "import yaml; yaml.safe_load(open('.github/workflows/ci.yml'))" && git diff --check .github/workflows/ci.yml`

## Phase 3: Release Readiness Script, CORS/ONNX Serving & Deployment Docs

- [x] 3.1 Add `cors_allow_origins` (validator supporting comma-separated strings and JSON arrays, merging `urlsplit`-normalized `frontend_base_url` origin) to `backend/app/core/config.py` and wire it in `backend/app/main.py`; add unit tests verifying custom Staging origins pass `OPTIONS` preflight.
  - Verification: `cd backend && uv run ruff check . && uv run pyright && uv run pytest tests/test_cors.py`
- [x] 3.2 Update `frontend/nginx.conf` to add an isolated `location ~* \.onnx$` block with `default_type application/octet-stream`, immutable caching (`Cache-Control: public, max-age=2592000, immutable`), and `try_files $uri =404` without overriding `mime.types` via `types { ... }`.
  - Verification: `docker compose --profile app config --quiet`
- [x] 3.3 Create `scripts/release-readiness-check.py` (Python stdlib only, zero hardcoded secrets, credential redaction, `--json` output) covering `/api/health` + SPA routing, `/api/providers/capabilities` (`--auth-token` PAT / `--session-cookie` JWT / `--require-real-providers`), SAM2 `.onnx` + `.wasm` + strict CORS preflight (`--require-sam-onnx`), object storage (`--check-storage`, `--local-storage-dir`, S3/R2 unsigned `403` reachable), and Alembic head + Redis ARQ heartbeat (`--check-alembic`, `--redis-url` with `AUTH`/`SELECT`/`rediss://`), plus unit tests in `backend/tests/test_release_readiness_script.py`.
  - Verification: `python3 scripts/release-readiness-check.py --help && cd backend && uv run pytest tests/test_release_readiness_script.py`
- [x] 3.4 Expand `docs/deployment.md` and `.env.example` with `CORS_ALLOW_ORIGINS` documentation and a complete Staging/Production Release Readiness Verification checklist & CLI guide.
  - Verification: `git diff --check docs/deployment.md .env.example`

## Phase 4: Final End-to-End Verification

- [x] 4.1 Run full backend, frontend, bundle budget, and OpenAPI drift verification across the repository.
  - Verification: `cd backend && uv run ruff check . && uv run pyright && uv run pytest && cd ../frontend && pnpm exec biome check src && pnpm typecheck && pnpm test && pnpm build && pnpm check:bundle`
