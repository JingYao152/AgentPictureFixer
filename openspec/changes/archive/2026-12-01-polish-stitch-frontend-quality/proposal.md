# Proposal: Polish Stitch Frontend Quality (`polish-stitch-frontend-quality`)

## Why

Follow-up code review after `refactor-frontend-stitch-architecture` and `fix-stitch-review-findings` identified remaining polish opportunities across color tokens, modularity, layout decoupling, accessibility (a11y), i18n, documentation accuracy, and unit test coverage:

1. **Residual hardcoded colors & modal inline markup**: `StudioEditorPage.tsx` still renders the revision conflict modal inline with hardcoded dark-only Tailwind classes (`bg-black/50`, `border-white/10`, `bg-zinc-900/95`), `BatchUploadSection.tsx` uses `bg-black/60 text-white` on thumbnail remove buttons, and `BatchStudioPage.tsx` uses `text-white` on active aspect ratio buttons.
2. **Modularity, redundancy, layout coupling & doc drift**: `BatchStudioPage.tsx` retains a redundant `type UploadedItem = BatchUploadedItem` alias and ~150 lines of inline Pipeline Configuration markup; `BatchProgressPanel.tsx` hardcodes `lg:col-span-5` on its root container; `WorkspaceShowcaseSection.tsx` narrows callback payloads to `ShowcaseSampleItem`, forcing a secondary `.find()` lookup in `WorkspacePage.tsx`; `.stitch/DESIGN.md` lists `/workspace` and `/settings` under `StudioPageHeader`, whereas only `/batch` and `/usage` currently mount it.
3. **Accessibility, i18n & test gaps**: `SplitCompareOverlay.tsx` divider `<hr tabIndex={0}>` removes focus outline without a `focus-visible` indicator; `BatchUploadSection.tsx` remove button uses hardcoded English `aria-label` and hides at `opacity-0` without `focus-visible:opacity-100`; `EditorToastBanner.tsx` uses `<output>` even for `tone="error"` instead of `role="alert"` and has an undifferentiated `"info"` vs `"status"` branch; five Stitch-refactored components lack dedicated unit tests.

## What Changes

- **Theme Token Cleanup & Modal Extraction**:
  - Extract `VersionConflictModal` (`frontend/src/features/canvas/VersionConflictModal.tsx`) from `StudioEditorPage.tsx` using `Readonly<VersionConflictModalProps>` and Apple HIG semantic tokens (`--color-backdrop`, `--color-border`, `--color-glass-popover`, `--color-text-primary`, `--color-text-secondary`).
  - Replace `bg-black/60 text-white` in `BatchUploadSection.tsx` with `bg-[var(--color-backdrop)] text-[var(--color-text-on-accent)]`.
  - Replace `text-white` on active aspect ratio pills in `BatchPipelineConfigSection.tsx` (extracted from `BatchStudioPage.tsx`) with `text-[var(--color-text-on-accent)]`.
- **Modularity, Coupling & Documentation Alignment**:
  - Remove redundant `type UploadedItem = BatchUploadedItem` alias in `BatchStudioPage.tsx`.
  - Extract `BatchPipelineConfigSection` (`frontend/src/features/batch/BatchPipelineConfigSection.tsx`) from `BatchStudioPage.tsx`.
  - Remove hardcoded `lg:col-span-5` from `BatchProgressPanel.tsx` root and accept optional `className` controlled by `BatchStudioPage.tsx`.
  - Make `WorkspaceShowcaseSection` generic (`<T extends ShowcaseSampleItem>`) so `WorkspacePage.tsx` receives the full sample object without a secondary `SHOWCASE_SAMPLES.find(...)` lookup.
  - Align `.stitch/DESIGN.md` `StudioPageHeader` scope to `/batch` and `/usage`.
- **Accessibility, i18n & Unit Tests**:
  - Add semantic `focus-visible` ring styling to the draggable divider `<hr>` in `SplitCompareOverlay.tsx`.
  - Localize `BatchUploadSection.tsx` remove button `aria-label` via `batch.removeImage` in `en.json` and `zh-CN.json`, and add `focus-visible:opacity-100`.
  - Render `role="alert"` for `tone="error"` in `EditorToastBanner.tsx` (retaining `<output>` for non-error tones) and differentiate `"status"` vs `"info"` styling with a tone class map.
  - Add unit tests for `SplitCompareOverlay`, `EditorToastBanner`, `VersionConflictModal`, `BatchUploadSection`, and `WorkspaceShowcaseSection`.

## Capabilities

### New Capabilities

<!-- None -->

### Modified Capabilities

- `theme-system`: Eliminates remaining hardcoded dark-only color classes across `VersionConflictModal`, `BatchUploadSection`, and `BatchPipelineConfigSection`.
- `studio-layout`: Extracts `VersionConflictModal`, improves `SplitCompareOverlay` keyboard focus visibility, and adds semantic `role="alert"` error handling and distinct tone styling to `EditorToastBanner`.
- `batch-processing-pipeline`: Extracts `BatchPipelineConfigSection`, decouples `BatchProgressPanel` grid column placement, localizes and makes focus-visible thumbnail removal buttons, and removes redundant type aliases.
- `workspace-scaffold`: Makes `WorkspaceShowcaseSection` generic to eliminate secondary sample lookup and aligns `.stitch/DESIGN.md` `StudioPageHeader` documentation.

## Impact

- `frontend/src/features/canvas/VersionConflictModal.tsx` (new) & `frontend/src/pages/editor/StudioEditorPage.tsx`
- `frontend/src/features/canvas/SplitCompareOverlay.tsx` & `frontend/src/features/canvas/EditorToastBanner.tsx`
- `frontend/src/features/batch/BatchPipelineConfigSection.tsx` (new), `frontend/src/features/batch/BatchUploadSection.tsx`, `frontend/src/features/batch/BatchProgressPanel.tsx`, & `frontend/src/pages/batch/BatchStudioPage.tsx`
- `frontend/src/features/workspace/WorkspaceShowcaseSection.tsx` & `frontend/src/pages/workspace/WorkspacePage.tsx`
- `frontend/src/i18n/locales/en.json` & `frontend/src/i18n/locales/zh-CN.json`
- `.stitch/DESIGN.md`
- Five new Vitest component test files under `frontend/src/features/{canvas,batch,workspace}/__tests__/`
