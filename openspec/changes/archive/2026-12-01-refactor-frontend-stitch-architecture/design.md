# Design: Refactor Frontend with Google Stitch Skills & Modular Architecture

## 1. Stitch `react-components` Standards Applied

- Every extracted component defines an exported `interface <Name>Props` wrapped in `Readonly<...>` at the call signature.
- Zero hardcoded hex colors; every surface, border, and text class maps to `apple-theme.css` CSS variables (`--color-*`, `--radius-*`).
- Zero breaking changes to `data-testid`, ARIA roles (`status`, `dialog`, `region`, `combobox`), i18n keys, or OpenAPI SDK usage.

## 2. Component Decomposition Map

- **Shared UI (`frontend/src/components/ui/`)**:
  - `StudioPageHeader`: Reusable sticky translucent `h-16` header with back-to-workspace `<Link>`, icon + title, and right-side action slot.
  - `StatusPill`: Reusable pill badge supporting `neutral | info | success | warning | danger` semantic token tones.
- **Editor (`frontend/src/features/canvas/`)**:
  - `SplitCompareOverlay`: Split-view version badge, original preset button, historical revision `GlassSelect`, and draggable divider handle.
  - `PostSelectionBar`: Contextual post-selection `GlassIsland` (`Erase Selection`, `Replace Selection`, `Clear Selection`).
  - `EditorToastBanner`: Auto-dismissing `<output>` notification banner above bottom dock.
- **Batch (`frontend/src/features/batch/`)**:
  - `BatchUploadSection`: Multi-file drag-and-drop uploader, count badge, clear-all button, and thumbnail grid.
  - `BatchProgressPanel`: Live SSE progress monitor, per-item cards, cancel / ZIP download actions, and recent batch jobs list.
- **Usage (`frontend/src/features/usage/`)**:
  - `UsageKpiGrid`: 4-column KPI summary cards.
  - `UsageDailyChart`: Interactive SVG daily spend/runs trend chart.
- **Workspace (`frontend/src/features/workspace/`)**:
  - `SessionCard`: Reusable session preview card with thumbnail/placeholder, title, timestamp, and delete action.
