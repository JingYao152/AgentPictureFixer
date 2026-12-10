# Design: Polish Stitch Frontend Quality

## Context

Following the Stitch architecture refactor (`refactor-frontend-stitch-architecture`) and initial review fixes (`fix-stitch-review-findings`), several secondary quality improvements remain across the editor, batch studio, and workspace surfaces. All changes are strictly additive or internal refactors that preserve existing user-facing workflows, routes, and API contracts.

## Key Design Decisions

### 1. `VersionConflictModal` Extraction & Semantic Tokens
- Extract the inline revision conflict overlay from `StudioEditorPage.tsx` into `frontend/src/features/canvas/VersionConflictModal.tsx`.
- Props (`Readonly<VersionConflictModalProps>`):
  - `isOpen: boolean`
  - `onKeepChanges: () => void`
  - `onLoadLatest: () => void`
- Use `role="dialog"` with `aria-modal="true"` and `aria-labelledby` for accessibility.
- Replace hardcoded classes:
  - Backdrop: `bg-[var(--color-backdrop)]` (was `bg-black/50`)
  - Modal panel: `border-[var(--color-border)] bg-[var(--color-glass-popover)]` (was `border-white/10 bg-zinc-900/95`)
  - Text tokens: `--color-text-primary`, `--color-text-secondary`, `--color-text-on-accent`.

### 2. `BatchPipelineConfigSection` Extraction & `BatchProgressPanel` Decoupling
- Extract the Pipeline Configuration `<section>` and its shared step types (`BatchStepType`, `BatchAspectRatio`, `BatchEditableStep`, `MAX_PIPELINE_STEPS`, `AVAILABLE_STEP_TYPES`, `ASPECT_RATIOS`, `PRESET_OPTIONS`) into `frontend/src/features/batch/BatchPipelineConfigSection.tsx`.
- Keep state ownership in `BatchStudioPage.tsx`; pass typed callbacks (`onSelectTemplate`, `onJobTitleChange`, `onAddStep`, `onRemoveStep`, `onUpdateStep`, `onStartBatch`).
- Replace active aspect ratio button `text-white` with `text-[var(--color-text-on-accent)]`.
- Remove redundant `type UploadedItem = BatchUploadedItem` in `BatchStudioPage.tsx`.
- Remove `lg:col-span-5` from `BatchProgressPanel.tsx` root `<div>`; add optional `className?: string` so `BatchStudioPage.tsx` passes `className="lg:col-span-5"` to control grid placement from the parent layout.

### 3. Generic `WorkspaceShowcaseSection<T extends ShowcaseSampleItem>`
- Parameterize `WorkspaceShowcaseSectionProps<T extends ShowcaseSampleItem = ShowcaseSampleItem>` and `WorkspaceShowcaseSection<T extends ShowcaseSampleItem = ShowcaseSampleItem>`.
- `samples: readonly T[]` and `onLaunchSample: (sample: T) => void`.
- `WorkspacePage.tsx` directly calls `onLaunchSample={(sample) => void handleLaunchSample(sample)}` without `SHOWCASE_SAMPLES.find(...)`.

### 4. Accessibility & i18n Polish
- **`SplitCompareOverlay.tsx`**: Add `focus-visible:opacity-100 focus-visible:w-0.5 focus-visible:ring-2 focus-visible:ring-[var(--color-accent-blue)] focus-visible:ring-offset-1 focus-visible:ring-offset-transparent` on `<hr tabIndex={0}>` so keyboard users get a high-contrast Apple HIG focus indicator.
- **`BatchUploadSection.tsx`**:
  - Add `batch.removeImage` to `en.json` (`"Remove {{filename}}"`) and `zh-CN.json` (`"移除 {{filename}}"`).
  - Replace hardcoded `aria-label` with `t("batch.removeImage", { filename: item.filename })`.
  - Replace `bg-black/60 text-white` with `bg-[var(--color-backdrop)] text-[var(--color-text-on-accent)]`.
  - Add `focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-accent-blue)]` alongside `group-hover:opacity-100`.
- **`EditorToastBanner.tsx`**:
  - Maintain `tone: "status" | "info" | "error"` for backward compatibility.
  - Use a `TONE_STYLES` record so all three tones have explicit semantic styling (`error` uses danger surface/border/text, `info` uses elevated glass with `--color-accent-blue` border highlight, `status` uses elevated glass with standard `--color-border`).
  - Render `<div role="alert" ...>` when `tone === "error"`, and `<output ...>` (implicit `role="status"`) for `"status"` and `"info"`.

### 5. Documentation & Unit Tests
- Update `.stitch/DESIGN.md` `--color-canvas-bg-translucent` row to reference `StudioPageHeader` on `/batch`, `/usage` (and mention `BatchPipelineConfigSection` & `VersionConflictModal` in Section 5 if helpful, keeping it accurate).
- Add 5 focused Vitest + Testing Library test suites following existing `UsageDailyChart.test.tsx` conventions.
