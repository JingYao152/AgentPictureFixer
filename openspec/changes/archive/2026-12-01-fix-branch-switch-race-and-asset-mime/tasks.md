# Tasks: Fix Branch Switch Flush Race, In-Flight Epoch Isolation, and Canonical Asset MIME

## 1. Branch Switch Flush Handoff & Epoch Isolation
- [x] 1.1 Update `useDocumentHistory.ts` so `flushNow()` returns `{ flushed, revisionId }` and `resetHistoryForBranchSwitch` cleanly isolates `inFlightRef` / `inFlightPromiseRef` / `isPersisting` across branch epochs. Verify: `cd frontend && pnpm test src/features/canvas/__tests__/useDocumentHistory.test.tsx`
- [x] 1.2 Update `VersionTreePanel.tsx`, `Inspector.tsx`, and `StudioEditorPage.tsx` so `onBeforeBranchSwitch` returns `{ proceed, expectedRevisionId }`, `checkoutMutation` uses the post-flush `expectedRevisionId`, and `isSwitching` prevents concurrent clicks while flushing. Verify: `cd frontend && pnpm test src/features/inspector/__tests__/VersionTreePanel.test.tsx`

## 2. Canonical Decoded Asset MIME & Extension
- [x] 2.1 Derive canonical `(mime_type, ext)` from `meta.format_name` in `backend/app/api/assets.py` and add a regression test in `backend/tests/test_sessions.py` for JPEG bytes uploaded with `Content-Type: image/png`. Verify: `cd backend && uv run pytest tests/test_sessions.py -k "upload" -q`

## 3. Regression Tests & Full Verification
- [x] 3.1 Add unit tests covering `branchEpochRef` 409 suppression and cross-branch in-flight isolation in `useDocumentHistory.test.tsx` plus post-flush `expected_revision_id` handoff and re-entrancy guard in `VersionTreePanel.test.tsx`. Verify: `cd frontend && pnpm exec biome check src && pnpm typecheck && pnpm test src/features/canvas/__tests__/useDocumentHistory.test.tsx src/features/inspector/__tests__/VersionTreePanel.test.tsx && pnpm build`
- [x] 3.2 Run backend lint, strict typecheck, and upload tests. Verify: `cd backend && uv run ruff check . && uv run pyright && uv run pytest tests/test_sessions.py -k "upload" -q`
