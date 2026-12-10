# Tasks: Polish Stitch Frontend Quality

## 1. Theme Tokens & High-Cohesion Module Extraction
- [x] 1.1 Extract `VersionConflictModal` (`frontend/src/features/canvas/VersionConflictModal.tsx`) from `StudioEditorPage.tsx` with `Readonly<VersionConflictModalProps>` and Apple HIG semantic tokens (`--color-backdrop`, `--color-border`, `--color-glass-popover`, `--color-text-primary`, `--color-text-secondary`, `--color-text-on-accent`)
- [x] 1.2 Replace hardcoded `bg-black/60 text-white` in `BatchUploadSection.tsx` with `bg-[var(--color-backdrop)] text-[var(--color-text-on-accent)]`
- [x] 1.3 Replace hardcoded `text-white` on selected aspect ratio buttons in Batch Pipeline Configuration with `text-[var(--color-text-on-accent)]`

## 2. Modularity, Redundancy Cleanup, Layout Decoupling & Doc Alignment
- [x] 2.1 Remove redundant `type UploadedItem = BatchUploadedItem` alias in `BatchStudioPage.tsx` and use `BatchUploadedItem` directly
- [x] 2.2 Extract `BatchPipelineConfigSection` (`frontend/src/features/batch/BatchPipelineConfigSection.tsx`) with `Readonly<BatchPipelineConfigSectionProps>` from `BatchStudioPage.tsx`
- [x] 2.3 Remove hardcoded `lg:col-span-5` from `BatchProgressPanel.tsx` root and accept optional `className` controlled by `BatchStudioPage.tsx`
- [x] 2.4 Refactor `WorkspaceShowcaseSection.tsx` to generic `<T extends ShowcaseSampleItem>` and remove secondary `SHOWCASE_SAMPLES.find(...)` lookup in `WorkspacePage.tsx`
- [x] 2.5 Update `.stitch/DESIGN.md` `StudioPageHeader` scope to accurately reflect `/batch` and `/usage`

## 3. Accessibility, Internationalization & Component Unit Tests
- [x] 3.1 Add `focus-visible` semantic ring styling to `<hr tabIndex={0}>` in `SplitCompareOverlay.tsx`
- [x] 3.2 Add `batch.removeImage` translation key to `en.json` and `zh-CN.json`, wire it into `BatchUploadSection.tsx` remove button `aria-label`, and add `focus-visible:opacity-100`
- [x] 3.3 Update `EditorToastBanner.tsx` to render `role="alert"` for `tone="error"`, `<output>` for non-error tones, and distinct semantic styling for `"status"`, `"info"`, and `"error"`
- [x] 3.4 Add unit test `frontend/src/features/canvas/__tests__/SplitCompareOverlay.test.tsx`
- [x] 3.5 Add unit test `frontend/src/features/canvas/__tests__/EditorToastBanner.test.tsx`
- [x] 3.6 Add unit test `frontend/src/features/canvas/__tests__/VersionConflictModal.test.tsx`
- [x] 3.7 Add unit test `frontend/src/features/batch/__tests__/BatchUploadSection.test.tsx`
- [x] 3.8 Add unit test `frontend/src/features/workspace/__tests__/WorkspaceShowcaseSection.test.tsx`

## 4. Verification & Archive
- [x] 4.1 Run `npx biome check src`, `npx tsc -b`, `npx vitest run`, and `npm run build` in `frontend/` with 0 errors
- [x] 4.2 Run `openspec validate polish-stitch-frontend-quality` and archive change
