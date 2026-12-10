# Tasks: Harden CI Bundle Guard, Release Readiness CLI, Node 22 Engines, and Spec Hygiene

## 1. Bundle Guard Minified-Import Fix
- [x] 1.1 Fix `staticOrtImportRe` / `staticAnyImportRe` in `frontend/scripts/check-bundle-budget.mjs` to match minified Rollup named/default/namespace/side-effect imports (`import{...}from"./..."`) and add a unit test verifying direct and transitive minified ONNX leaks fail. Verify: `cd frontend && pnpm build && pnpm check:bundle && pnpm test scripts`

## 2. Release Readiness CLI & CORS Config Hardening
- [x] 2.1 Update `scripts/release-readiness-check.py` to fail `--require-sam-onnx` without auth headers, catch `(OSError, ValueError)` on malformed `--redis-url` ports, default `--local-storage-dir` to `backend/storage`, and verify `Access-Control-Allow-Credentials: true` on CORS preflight. Verify: `cd backend && uv run pytest tests/test_release_readiness_script.py -q`
- [x] 2.2 Validate `frontend_base_url` against wildcards and non-HTTP(S) schemes in `backend/app/core/config.py` and add unit tests in `backend/tests/test_cors.py`. Verify: `cd backend && uv run pytest tests/test_cors.py -q`

## 3. Node 22 Engine Declaration & OpenSpec Hygiene
- [x] 3.1 Add `"engines": { "node": ">=22.0.0" }` to `frontend/package.json`. Verify: `node -e "const p=require('./frontend/package.json'); if (p.engines?.node !== '>=22.0.0') process.exit(1)"`
- [x] 3.2 Backfill concrete `## Purpose` descriptions across the 8 `TBD` specs in `openspec/specs/` (`batch-processing-pipeline`, `brand-kit`, `browser-sam2-onnx-preview`, `ci-pipeline`, `eval-record-replay`, `marketing-templates`, `usage-cost-dashboard`, `version-tree-branching`) and replace `Project ID: TBD` in `.stitch/DESIGN.md`. Verify: `rg -n "TBD" openspec/specs .stitch/DESIGN.md; test $? -eq 1`

## 4. Full Verification
- [x] 4.1 Run backend lint/typecheck/tests and frontend build/bundle guard. Verify: `cd backend && uv run ruff check . && uv run pyright && uv run pytest tests/test_cors.py tests/test_release_readiness_script.py -q && cd ../frontend && pnpm build && pnpm check:bundle`
