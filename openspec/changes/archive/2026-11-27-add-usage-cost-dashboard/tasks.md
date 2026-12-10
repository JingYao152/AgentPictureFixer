# Tasks: User Usage & Cost Dashboard (`add-usage-cost-dashboard`)

## 1. Backend Schemas, Aggregation Service, and API
- [x] 1.1 Create `backend/app/schemas/usage.py` defining `UsageSummaryResponse`, `UsageTotals`, `QuotaUsageView`, `DailyUsagePoint`, `ToolUsageBreakdown`, `SourceUsageBreakdown`, and `RecentRunItem`.
- [x] 1.2 Create `backend/app/services/usage_svc.py` implementing `get_user_usage_summary` over `ToolRun`, `EditSession`, `BatchJob`, and `Asset` with zero-filled daily series and trace cost extraction.
- [x] 1.3 Create `backend/app/api/usage.py` exposing `GET /api/usage/summary?days=7|30|90`, and register in `backend/app/api/__init__.py` and `backend/app/main.py`.
- [x] 1.4 Add backend unit tests in `backend/tests/test_usage_dashboard.py`.

## 2. OpenAPI SDK & Frontend Dashboard UI
- [x] 2.1 Regenerate `backend/openapi.json` and frontend TypeScript SDK via `npm run gen:api`.
- [x] 2.2 Add `en-US` and `zh-CN` i18n keys for the Usage & Cost Dashboard.
- [x] 2.3 Implement `frontend/src/pages/usage/UsageDashboardPage.tsx`, register `/usage` route in `frontend/src/App.tsx`, and add navigation link in `WorkspacePage.tsx`.
- [x] 2.4 Add frontend unit tests in `frontend/src/pages/usage/__tests__/UsageDashboardPage.test.tsx`.

## 3. Verification
- [x] 3.1 Run Ruff, Pyright, Pytest, Biome, TypeScript, and Vitest across all changes.
