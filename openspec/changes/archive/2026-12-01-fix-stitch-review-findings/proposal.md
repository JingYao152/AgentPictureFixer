# Proposal: Fix Stitch Architecture Review Findings (`fix-stitch-review-findings`)

## Why

Post-refactor code review of `refactor-frontend-stitch-architecture` (`8ca3107`) identified three high-severity issues:
1. `StatusPill` was created as a shared Apple HIG token badge primitive, yet `BatchStudioPage.tsx` still renders five hardcoded dark-mode `<span>` status badges (`bg-emerald-500/15`, `bg-rose-500/15`, `bg-blue-500/15`, `bg-zinc-500/20`) and `StatusPill` lacks unit tests.
2. `UsageDailyChart.tsx` introduced two regressions compared to `08871f4`: bottom axis date labels unconditionally render three `<span>` nodes (causing duplicate dates when `series.length` is 1 or 2), and bar fills regressed to an undefined `var(--color-accent-green)` / `var(--color-border)` wrapped in a redundant `<g>` node instead of `var(--color-accent-blue)` / `var(--color-surface-hover)`.
3. The 10 imported `stitch-*` skills were duplicated across `.agents/skills/` and `.claude/skills/` and bundled 18 upstream test/lock files (`package.json`, `package-lock.json`, `test/`, `tests/`).

## What Changes

- **Batch Studio & Shared `StatusPill` Primitive**:
  - Extend `StatusPill` (`Readonly<StatusPillProps>`) with an optional `icon?: ReactNode` prop.
  - Replace all five hardcoded status badge `<span>` blocks in `BatchStudioPage.tsx` (`renderStatusBadge`) with `StatusPill`, preserving icons, spin animation, and i18n labels.
  - Add unit tests in `frontend/src/components/ui/__tests__/StatusPill.test.tsx`.
- **Usage Daily Chart Regression Fix**:
  - Deduplicate bottom axis date labels in `UsageDailyChart.tsx` (`1` label for length 1, `2` for length 2, `3` for length >= 3).
  - Restore bar fill tokens to `var(--color-accent-blue)` (non-zero) and `var(--color-surface-hover)` (zero), and remove the redundant `<g>` wrapper around `<rect>`.
  - Add unit tests in `frontend/src/features/usage/__tests__/UsageDailyChart.test.tsx`.
- **Stitch Skills Repository Hygiene**:
  - Remove upstream `package.json`, `package-lock.json`, `test/`, and `tests/` files from `stitch-*` skills (18 files across both directories).
  - Replace `.claude/skills/stitch-*` duplicated directories with relative symlinks pointing to `../../.agents/skills/stitch-*` as a single source of truth.

## Capabilities

### New Capabilities

<!-- None -->

### Modified Capabilities

- `batch-processing-pipeline`: Batch job status badges use the token-driven `StatusPill` primitive instead of hardcoded dark-mode Tailwind palette classes.
- `usage-cost-dashboard`: Daily usage bar chart preserves Apple HIG color tokens across both metrics and deduplicates axis date labels for short series.

## Impact

- `frontend/src/components/ui/StatusPill.tsx` and `frontend/src/components/ui/__tests__/StatusPill.test.tsx`
- `frontend/src/pages/batch/BatchStudioPage.tsx`
- `frontend/src/features/usage/UsageDailyChart.tsx` and `frontend/src/features/usage/__tests__/UsageDailyChart.test.tsx`
- `.agents/skills/stitch-*` and `.claude/skills/stitch-*`
