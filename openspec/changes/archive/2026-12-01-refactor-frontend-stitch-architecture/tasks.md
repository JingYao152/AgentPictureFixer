# Tasks: Refactor Frontend with Google Stitch Skills & Modular Architecture

## 1. Stitch Skills & Design System

- [x] 1.1 Install 10 core Stitch skills into `.agents/skills/stitch-*` and `.claude/skills/stitch-*` and verify:
  `ls -1 .claude/skills | grep "^stitch-" | wc -l`
- [x] 1.2 Generate `.stitch/DESIGN.md` and add `StudioPageHeader.tsx` + `StatusPill.tsx` in `frontend/src/components/ui/`, then verify types:
  `test -s .stitch/DESIGN.md && cd frontend && pnpm typecheck`

## 2. Modular Surface Refactoring

- [x] 2.1 Refactor `StudioEditorPage.tsx` by extracting `SplitCompareOverlay.tsx`, `PostSelectionBar.tsx`, and `EditorToastBanner.tsx`.
  Verify: `cd frontend && pnpm vitest run src/pages/editor/__tests__/StudioEditorPage.test.tsx`
- [x] 2.2 Refactor `BatchStudioPage.tsx` by extracting `BatchUploadSection.tsx` and `BatchProgressPanel.tsx` and adopting `StudioPageHeader`.
  Verify: `cd frontend && pnpm vitest run src/pages/batch/__tests__/BatchStudioPage.test.tsx`
- [x] 2.3 Refactor `UsageDashboardPage.tsx` (`UsageKpiGrid.tsx`, `UsageDailyChart.tsx`, `StudioPageHeader`) and `WorkspacePage.tsx` (`WorkspaceShowcaseSection.tsx`).
  Verify: `cd frontend && pnpm vitest run src/pages/usage/__tests__/UsageDashboardPage.test.tsx src/pages/workspace/__tests__/WorkspacePage.test.tsx`

## 3. Full Verification & OpenSpec Validation

- [x] 3.1 Run full frontend Biome lint, TypeScript check, Vitest suite, Vite production build, and OpenSpec validation:
  `cd frontend && pnpm exec biome check src && pnpm typecheck && pnpm test && pnpm build && cd .. && openspec validate refactor-frontend-stitch-architecture`
