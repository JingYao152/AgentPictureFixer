# Change Proposal: Harden Frontend Editor Hooks, Version Tree Safety, Semantic Tokens, and Coverage

## Why
A cross-cutting audit of the 2026-12-01 frontend Stitch refactor, Version Tree/Brush Refine, and P0/P1 hardening changes identified three P1 behavioral/spec issues and several P2 interaction, accessibility, i18n, and test-coverage gaps:
1. **Version tree cache & dirty-edit race (`version-tree-branching`)**:
   - `useEditorDocumentActions.ts:288-291` (`applyCandidate`) invalidates `["revisions", sessionId]` but omits `["revision-tree", sessionId]`, leaving `VersionTreePanel` stale after candidate selection.
   - Branch checkout/fork (`VersionTreePanel.tsx:81-95`, `StudioEditorPage.tsx:178-192`, `useDocumentHistory.ts:167-181,305-340`) silently discards unsaved local edits when `history.isDirty`, omits `expected_revision_id` on fork, and can surface a false save conflict if an in-flight `PATCH` from the prior branch settles with HTTP 409 after `resetHistoryForBranchSwitch`.
2. **Hook line-budget overflow & untyped export payloads (`studio-layout`)**:
   - Three hooks exceed the `≤ 380` line cap mandated by `openspec/specs/studio-layout/spec.md:284-289`: `useEditorDocumentActions.ts` (401 lines), `useEditorAgentSession.ts` (389 lines), and `useSplitCompare.ts` (382 lines).
   - Export calls in `useEditorDocumentActions.ts:327-379` build raw `Record<string, unknown>` payloads instead of using the generated `SingleExportRequest` / `BatchExportRequest` OpenAPI types.
3. **Residual dark-only hardcoded Tailwind colors (`theme-system`)**:
   - `PlanReviewCard.tsx:219,395`, `ReactTraceList.tsx:27`, `CandidateDrawer.tsx:151`, `MarketingTemplateModal.tsx:80-109`, `MarketingTemplatesSection.tsx:135-177`, and `WorkspacePage.tsx:356` still use hardcoded `bg-emerald-500/20`, `bg-black/*`, `bg-white/*`, `hover:bg-red-600/85`, and `border-t-white` classes; `Inspector.tsx:665-675` retains invalid `py-0.2` classes.
4. **Canvas, i18n, a11y, and test gaps (`canvas-and-webgl`, `batch-processing-pipeline`, `usage-cost-dashboard`)**:
   - `BrushMaskLayer.tsx:270,333-357,433-448` runs a 60fps `Konva.Animation` even when only eraser strokes exist and leaves `isDrawing.current = true` when pointer is released outside the Konva stage.
   - `UsageDailyChart.tsx:80` hardcodes English `"runs"` inside SVG `<title>`; `BatchPipelineConfigSection.tsx:196-203` step delete button lacks `aria-label`; `StatusPill.tsx:15-21` omits borders/tokens described in `.stitch/DESIGN.md:72`.
   - Unit tests are missing for several hardened behaviors: `revision_svc.py` (control chars, `"main"` fork, duplicate branch), `BrushMaskLayer`, `useEditorAgentSession` `AbortController`, and `PlanReviewCard` `<span>` fallback.

## What Changes
- **Version Tree Cache & Dirty-State Guard (`version-tree-branching`)**: Invalidate `["revision-tree", sessionId]` in `applyCandidate`, guard branch checkout/fork when `isDirty || isPersisting` (flush or prompt before switching), and ignore superseded in-flight `PATCH` failures after `resetHistoryForBranchSwitch`. Add backend branch-validation unit tests.
- **Hook Modularity & Typed Export Payloads (`studio-layout`)**: Extract pure helpers from `useEditorDocumentActions.ts`, `useEditorAgentSession.ts`, and `useSplitCompare.ts` so every hook under `frontend/src/pages/editor/hooks/` stays `≤ 380` lines; type single/batch export requests with generated `SingleExportRequest` and `BatchExportRequest`. Capture Stitch shared primitive standards (`StudioPageHeader`, `StatusPill`, `Readonly<Props>`).
- **Complete Semantic Token Migration (`theme-system`)**: Replace remaining hardcoded Tailwind color classes across `PlanReviewCard`, `ReactTraceList`, `CandidateDrawer`, `MarketingTemplateModal`, `MarketingTemplatesSection`, `WorkspacePage`, and align `StatusPill` borders/info tokens with `.stitch/DESIGN.md`; fix `py-0.2` -> `py-0.5` in `Inspector.tsx`.
- **BrushMaskLayer, i18n, a11y & Regression Tests (`canvas-and-webgl`, `batch-processing-pipeline`, `usage-cost-dashboard`)**: Gate `Konva.Animation` on brush strokes + attach window `mouseup`/`touchend` cleanup; localize `UsageDailyChart` SVG `<title>`; add `aria-label` to `BatchPipelineConfigSection` delete button; add missing unit tests.

## Impact
- Affected capabilities: `version-tree-branching`, `canvas-and-webgl`, `studio-layout`, `theme-system`, `batch-processing-pipeline`, `usage-cost-dashboard`.
- Affected code: `frontend/src/pages/editor/hooks/`, `frontend/src/features/{canvas,inspector,agent-bar,marketing-templates,batch,usage}/`, `frontend/src/components/ui/StatusPill.tsx`, `frontend/src/pages/workspace/WorkspacePage.tsx`, `backend/tests/test_revision_branching.py`, and frontend Vitest suites.
