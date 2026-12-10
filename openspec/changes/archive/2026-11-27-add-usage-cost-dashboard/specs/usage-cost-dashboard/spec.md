# usage-cost-dashboard Specification

## ADDED Requirements

### Requirement: User-Scoped Usage and Cost Summary API

The system SHALL expose an authenticated `GET /api/usage/summary` endpoint accepting `days` (`7`, `30`, or `90`, default `30`) that aggregates only records owned by the authenticated user. The response MUST include KPI totals, live queue quota utilization, a continuous zero-filled daily time series of length `days`, per-tool and per-source cost/run breakdowns, recent runs, and an explicit pricing disclaimer.

#### Scenario: Aggregate user runs across a 7-day window
- **WHEN** an authenticated user with 3 completed runs (2 cloud with recorded trace cost, 1 mock with 0 cost) and 1 failed run calls `GET /api/usage/summary?days=7`
- **THEN** the response MUST return `window_days=7`, a 7-element `daily_series`, `total_runs=4`, `succeeded_runs=3`, `failed_runs=1`, accurate `total_estimated_cost`, and populated `by_tool` and `by_source` breakdowns

#### Scenario: Empty account returns zeroed metrics cleanly
- **WHEN** a newly registered user with no runs calls `GET /api/usage/summary?days=30`
- **THEN** the response MUST return `200`, `total_runs=0`, `total_estimated_cost=0.0`, `success_rate=0.0`, and a 30-element zero-filled `daily_series`

### Requirement: Usage & Cost Dashboard UI

The frontend SHALL provide a protected `/usage` route linked from Workspace navigation displaying KPI cards, a `7d` / `30d` / `90d` window selector, a daily cost and run volume visualization, per-tool and per-provider breakdowns, live queue quota utilization, recent run links to `/editor/:sessionId`, and the estimated-cost disclaimer.

#### Scenario: Switch time window and inspect tool breakdown
- **WHEN** an authenticated user visits `/usage` and switches the window selector from `30d` to `7d`
- **THEN** the page MUST request `GET /api/usage/summary?days=7` and render the updated totals, chart, and breakdown rows
