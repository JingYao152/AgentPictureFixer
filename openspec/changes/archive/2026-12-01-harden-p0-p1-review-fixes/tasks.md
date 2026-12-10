# Tasks: Harden P0/P1 Code Review Fixes

## 1. Backend & Infrastructure Fixes
- [x] 1.1 Annotate `cors_allow_origins` with `NoDecode`, reject `"*"` and malformed origins, and add env + wildcard tests in `backend/tests/test_cors.py`
- [x] 1.2 Fix `_parse_alembic_revisions`, HTTP exception handling, S3/R2 404 failure, and unquoted secret redaction in `scripts/release-readiness-check.py` and add unit tests
- [x] 1.3 Refactor `backend/app/services/verify_svc.py` for short-transaction VLM re-eval, post-retry canvas re-observation, no-op/async defect billing guard, and Redis publish degradation; update `backend/tests/test_verify_qa_loop.py`
- [x] 1.4 Harden `revision_svc.py` (control chars, `"main"` fork guard, duplicate branch guard), `batch_svc.py` (sRGB/uchar logo composite, dual scaling, pre-validation), `export.py` (paired target dimensions, stretch embed), `worker.py` (text transform & mask alpha fallback), `brand_kit.py` & `defs.py` (non-whitespace validation)

## 2. Frontend & Canvas Interaction Fixes
- [x] 2.1 Fix `VersionTreePanel.tsx` `color-mix`, semantic tokens, and `py-0.5`
- [x] 2.2 Synchronize `["revision-tree", sessionId]` cache invalidation across `StudioEditorPage.tsx`, `useEditorAgentSession.ts`, and `useSplitCompare.ts`; reset undo stack + invalidate selection on revert and remove unused `doc` option
- [x] 2.3 Wire `onSelectRevision={onCompareRevision}` in `StudioBottomDock.tsx` and update `PlanReviewCard.tsx` fallback `<span>` + semantic success badge tokens
- [x] 2.4 Harden `AbortController` lifecycle in `useEditorAgentSession.ts` (abort prior controller + unmount/sessionId cleanup)
- [x] 2.5 Harden `frontend/scripts/check-bundle-budget.mjs`, `frontend/vite.config.ts`, and `frontend/e2e/stack.ts`
- [x] 2.6 Fix `BrushMaskLayer.tsx`, `BrandKitManagerModal.tsx`, `ExportModal.tsx`, `CustomTemplateModal.tsx`, and `Inspector.tsx` and update/add frontend unit tests

## 3. Verification, Archive & Commits
- [x] 3.1 Run backend verification (`uv run ruff check .`, `uv run pyright`, `uv run pytest`)
- [x] 3.2 Run frontend verification (`npx @biomejs/biome check src`, `npx tsc -b`, `npx vitest run`, `npm run build && pnpm check:bundle`)
- [x] 3.3 Validate and archive OpenSpec change `harden-p0-p1-review-fixes`, then commit by topic to `main`
