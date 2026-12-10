# Tasks: End-to-End Tests for Commercial Features

## 1. Backend E2E Suite

- [x] 1.1 Create `backend/tests/e2e/test_commercial_features_e2e.py` covering marketing templates, batch processing pipeline + ZIP export, usage summary aggregation, and SAM embedding/decoder endpoint contracts.
- [x] 1.2 Verify backend lint, typecheck, and test collection pass:
  `cd backend && uv run ruff check tests/e2e/test_commercial_features_e2e.py && uv run pyright tests/e2e/test_commercial_features_e2e.py && uv run pytest tests/e2e/test_commercial_features_e2e.py -m e2e --collect-only -q`

## 2. Frontend Playwright E2E Suite

- [x] 2.1 Create `frontend/e2e/commercial-features.spec.ts` covering Workspace navigation, Marketing Template modal launch, `/batch` upload + execution + ZIP export, and `/usage` dashboard rendering + window switching.
- [x] 2.2 Verify frontend lint, typecheck, and Playwright test discovery pass:
  `cd frontend && npx @biomejs/biome check e2e/commercial-features.spec.ts && pnpm typecheck && pnpm exec playwright test e2e/commercial-features.spec.ts --list`

## 3. Verification & OpenSpec Validation

- [x] 3.1 Run `openspec validate add-commercial-features-e2e`.
- [x] 3.2 Run `just check-backend` / `just check-frontend` static gates (live `just test-e2e` / `just test-frontend-e2e` gated on running local stack).
