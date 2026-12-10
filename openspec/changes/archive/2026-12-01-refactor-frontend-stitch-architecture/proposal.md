# Proposal: Refactor Frontend with Google Stitch Skills & Modular Architecture (`refactor-frontend-stitch-architecture`)

## Why

The frontend has grown rapidly across four major surfaces—Editor Core (`StudioEditorPage.tsx`, 1,805 lines), Batch Studio (`BatchStudioPage.tsx`, 875 lines), Workspace (`WorkspacePage.tsx`, 472 lines), and Usage Dashboard (`UsageDashboardPage.tsx`, 373 lines)—with duplicated page headers, status pills, and large inline JSX sections. Installing Google's `stitch-skills`, synthesizing `.stitch/DESIGN.md`, and refactoring these four surfaces into modular `Readonly<Props>` components aligned with `stitch::react-components` eliminates monolithic files while keeping every existing contract, route, i18n key, and test intact.

## What Changes

- **Stitch Skills & Design System**:
  - Install 10 core skills from `google-labs-code/stitch-skills` into `.agents/skills/stitch-*` and `.claude/skills/stitch-*`.
  - Synthesize `.stitch/DESIGN.md` covering Dark/Light Apple HIG tokens, typography, `APPLE_SPRING` motion, atomic primitives, and all 4 studio surfaces.
- **Shared Atomic Primitives (`frontend/src/components/ui/`)**:
  - Add `StudioPageHeader.tsx` and `StatusPill.tsx` with `Readonly<Props>` interfaces and 100% CSS-token styling.
- **Modular Surface Refactoring**:
  - **Editor Core**: Extract `SplitCompareOverlay.tsx`, `PostSelectionBar.tsx`, and `EditorToastBanner.tsx` from `StudioEditorPage.tsx`.
  - **Batch Studio**: Extract `BatchUploadSection.tsx` and `BatchProgressPanel.tsx` from `BatchStudioPage.tsx`, and adopt `StudioPageHeader`.
  - **Usage Dashboard**: Extract `UsageKpiGrid.tsx` and `UsageDailyChart.tsx` from `UsageDashboardPage.tsx`, and adopt `StudioPageHeader`.
  - **Workspace**: Extract `SessionCard.tsx` from `WorkspacePage.tsx`.

## Capabilities

### New Capabilities

<!-- None: internal architectural refactoring & design-system documentation (`skip_specs: true`). -->

### Modified Capabilities

<!-- None: all existing routes, API calls, LayerDocument contracts, and UI behaviors remain unchanged. -->

## Impact

- `.agents/skills/stitch-*`, `.claude/skills/stitch-*`, `.stitch/DESIGN.md`
- `frontend/src/components/ui/`, `frontend/src/features/{canvas,batch,usage,workspace}/`, `frontend/src/pages/{editor,batch,usage,workspace}/`
- **Backend / OpenAPI**: Unchanged.
