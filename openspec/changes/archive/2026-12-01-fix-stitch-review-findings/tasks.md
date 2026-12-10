# Tasks: Fix Stitch Architecture Review Findings

## 1. Wire `StatusPill` into `BatchStudioPage` & Add Unit Tests

- [x] 1.1 Add optional `icon?: ReactNode` prop to `frontend/src/components/ui/StatusPill.tsx` (`Readonly<StatusPillProps>`) and replace all 5 hardcoded status `<span>` badges in `frontend/src/pages/batch/BatchStudioPage.tsx` (`renderStatusBadge`) with `StatusPill`.
- [x] 1.2 Add unit tests in `frontend/src/components/ui/__tests__/StatusPill.test.tsx` covering all tones (`neutral`, `info`, `success`, `warning`, `danger`), optional icon rendering, children text, and `data-testid`.

## 2. Fix `UsageDailyChart` Boundary Labels & Color Token Regressions

- [x] 2.1 Update `frontend/src/features/usage/UsageDailyChart.tsx` to deduplicate bottom date labels for 1-day, 2-day, and 3+-day series, restore `var(--color-accent-blue)` and `var(--color-surface-hover)` bar fills (matching `08871f4`), and remove the redundant `<g>` wrapper.
- [x] 2.2 Add unit tests in `frontend/src/features/usage/__tests__/UsageDailyChart.test.tsx` covering 1-day, 2-day, and multi-day date label deduplication as well as bar fill tokens for non-zero (`cost` and `runs`) and zero values.

## 3. Clean Up & Deduplicate Stitch Skills

- [x] 3.1 Delete upstream `package.json`, `package-lock.json`, `test/`, and `tests/` from `stitch-*` skills (18 redundant files total) and replace `.claude/skills/stitch-*` copies with relative symlinks to `../../.agents/skills/stitch-*`. Verify all 10 symlinks resolve cleanly with `ls -L`.

## 4. Verification & Archiving

- [x] 4.1 Run `npx biome check src`, `npx tsc -b`, `npx vitest run`, and `npm run build` in `frontend/` with 0 errors, then run `openspec validate fix-stitch-review-findings`.
