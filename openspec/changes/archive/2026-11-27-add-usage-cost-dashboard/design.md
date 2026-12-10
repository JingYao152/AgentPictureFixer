# Design: User Usage & Cost Dashboard (`add-usage-cost-dashboard`)

## Context

All required telemetry is already persisted in existing tables:
- `tool_runs` (joined via `edit_sessions.user_id`) stores `tool_name`, `status`, `created_at`, `started_at`, `finished_at`, and `result_data["trace"]` (`cost`, `duration_ms`, `source`, `sources`).
- `batch_jobs` stores per-user batch counts and processed items.
- `edit_sessions` and `assets` store session count, asset count, and `file_size`.
- `settings.user_max_queued_runs` defines the per-user queue limit.

## Decisions

1. **Zero-migration read-only aggregation (`backend/app/services/usage_svc.py`)**:
   - Query `ToolRun` rows joined with `EditSession` for `user_id` within `[now - days, now]` (plus live active `queued`/`running` count across all time for quota).
   - Extract `cost`, `duration_ms`, and `source` from `result_data["trace"]` (falling back to top-level `result_data["cost"]` / `result_data["source"]` and timestamp deltas when `trace` is absent).
   - Zero-fill every calendar day in UTC across the requested window so frontend charts never have gaps.
2. **Pure SVG Apple-HIG visualization (`frontend/src/pages/usage/UsageDashboardPage.tsx`)**:
   - Render a clean responsive SVG bar chart for daily runs and estimated spend without adding heavy third-party charting dependencies.
   - Support toggling between `Runs` and `Cost (USD)` series and switching `7d` / `30d` / `90d`.
   - Link directly from Workspace top nav (`/usage`) alongside `/batch` and `/settings`.
