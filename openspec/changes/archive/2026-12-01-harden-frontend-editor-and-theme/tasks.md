# Tasks: Harden Frontend Editor, Version Tree, Semantic Tokens, and Coverage

## 1. Version Tree Cache, Dirty Guard & Branch Validation Tests
- [x] 1.1 Invalidate `["revision-tree", sessionId]` inside `applyCandidate` in `frontend/src/pages/editor/hooks/useEditorDocumentActions.ts`. Verify: `cd frontend && pnpm test src/pages/editor`
- [x] 1.2 Add a `branchEpochRef` guard in `frontend/src/features/canvas/useDocumentHistory.ts` to discard superseded prior-branch `PATCH` errors after `resetHistoryForBranchSwitch`, and guard branch checkout/fork in `VersionTreePanel.tsx` / `StudioEditorPage.tsx` when `isDirty || isPersisting`. Verify: `cd frontend && pnpm test src/features/inspector src/features/canvas`
- [x] 1.3 Add unit tests in `backend/tests/test_revision_branching.py` covering control characters, `"main"` fork rejection, and duplicate branch name rejection. Verify: `cd backend && uv run pytest tests/test_revision_branching.py -q`

## 2. Hook Line-Budget Compliance & Typed Export Payloads
- [x] 2.1 Extract pure helpers from `useEditorDocumentActions.ts`, `useEditorAgentSession.ts`, and `useSplitCompare.ts` into `frontend/src/pages/editor/helpers/` so every hook under `frontend/src/pages/editor/hooks/` is `<= 380` lines, and type export calls with generated `SingleExportRequest` / `BatchExportRequest`. Verify: `wc -l frontend/src/pages/editor/StudioEditorPage.tsx frontend/src/pages/editor/hooks/*.ts && cd frontend && pnpm typecheck`

## 3. Semantic Theme Tokens, `BrushMaskLayer`, i18n, and a11y
- [x] 3.1 Replace hardcoded Tailwind color classes with semantic CSS tokens in `PlanReviewCard.tsx` (`:219,:395`), `ReactTraceList.tsx` (`:27`), `CandidateDrawer.tsx` (`:151`), `MarketingTemplateModal.tsx`, `MarketingTemplatesSection.tsx`, `WorkspacePage.tsx` (`:356`); align `StatusPill.tsx` border/info tokens with `.stitch/DESIGN.md`; fix `py-0.2` -> `py-0.5` in `Inspector.tsx` (`:665-675`). Verify: `cd frontend && pnpm exec biome check src && pnpm typecheck`
- [x] 3.2 Update `BrushMaskLayer.tsx` to gate `Konva.Animation` on `enabled && strokes.some((s) => s.tool === "brush")` and attach `window` `mouseup`/`touchend` cleanup while drawing. Verify: `cd frontend && pnpm test src/features/canvas/__tests__/BrushMaskLayer.test.tsx`
- [x] 3.3 Localize `"runs"` in `UsageDailyChart.tsx` (`:80`) via `en.json`/`zh.json` and add localized `aria-label` to the step delete button in `BatchPipelineConfigSection.tsx` (`:196-203`). Verify: `cd frontend && pnpm test src/features/usage src/features/batch`

## 4. Missing Regression Tests & Full Frontend Verification
- [x] 4.1 Add unit tests for `BrushMaskLayer` (animation gating, `stage.scaleX()` tap threshold, draft reset on disable, outside-stage pointer-up), `useEditorAgentSession` (`AbortController` abort/unmount/`sessionId` change), and `PlanReviewCard` (`<span>` fallback when `onSelectRevision` is omitted). Verify: `cd frontend && pnpm test src/features/canvas/__tests__/BrushMaskLayer.test.tsx src/pages/editor/hooks/__tests__/useEditorAgentSession.test.ts src/features/agent-bar/__tests__/PlanReviewCard.test.tsx`
- [x] 4.2 Run full frontend lint, typecheck, test suite, and build. Verify: `cd frontend && pnpm exec biome check src && pnpm typecheck && pnpm test && pnpm build`
