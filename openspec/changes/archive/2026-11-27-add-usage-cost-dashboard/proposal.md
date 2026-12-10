# Proposal: User Usage & Cost Dashboard (`add-usage-cost-dashboard`)

## Why

The backend already records per-call estimated costs and provider provenance inside `ToolRun.result_data["trace"]` (`execution_trace_svc.py`) and enforces per-user queue limits (`quota_svc.py`), yet users have no user-level visibility into their cumulative AI runs, estimated spend, provider mix (cloud/local/mock), storage footprint, or queue utilization. Adding an aggregated usage & cost dashboard closes the observability and commercial-readiness loop without requiring new database tables.

## What Changes

- Add `backend/app/schemas/usage.py`, `backend/app/services/usage_svc.py`, and `backend/app/api/usage.py` exposing `GET /api/usage/summary?days=7|30|90` for the authenticated user:
  - Totals: run counts, success rate, total estimated USD cost, average duration, session count, batch job/item counts, asset count, and storage bytes.
  - Live queue quota: active queued/running runs vs. `user_max_queued_runs` limit.
  - Continuous zero-filled daily time series (`date`, `run_count`, `succeeded_count`, `failed_count`, `estimated_cost`).
  - Per-tool and per-provider-source breakdowns plus the 15 most recent runs with links to `/editor/:sessionId`.
  - Explicit pricing disclaimer stating costs are estimated from configured provider unit rates.
- Sync the OpenAPI schema and frontend TypeScript SDK (`npm run gen:api`).
- Add a dedicated `/usage` Usage & Cost Dashboard page (`frontend/src/pages/usage/UsageDashboardPage.tsx`) linked from Workspace top navigation, featuring KPI cards, an interactive SVG daily spend/runs chart, tool/source breakdown bars, recent runs table, `7d`/`30d`/`90d` selector, and full `en-US` / `zh-CN` localization.

## Impact

- **Backend**: New schema, service, router (`app/api/usage.py`), router registration in `app/api/__init__.py` and `app/main.py`, and unit tests (`backend/tests/test_usage_dashboard.py`). No database migration required.
- **Frontend**: New `/usage` route (`App.tsx`), `UsageDashboardPage.tsx`, Workspace navigation link, i18n keys, and Vitest component tests (`UsageDashboardPage.test.tsx`).
