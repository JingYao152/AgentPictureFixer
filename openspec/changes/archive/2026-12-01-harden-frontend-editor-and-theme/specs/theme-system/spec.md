## MODIFIED Requirements

### Requirement: Complete Semantic Token Coverage Across Modals and Batch Controls
All editor, conflict modal, batch control, workspace, template gallery, and agent review components (`VersionConflictModal`, `BatchUploadSection`, `BatchPipelineConfigSection`, `PlanReviewCard`, `ReactTraceList`, `CandidateDrawer`, `MarketingTemplateModal`, `MarketingTemplatesSection`, `WorkspacePage`, and `StatusPill`) SHALL use semantic CSS custom properties (`--color-success-surface`, `--color-success-text`, `--color-backdrop`, `--color-border`, `--color-glass-popover`, `--color-danger-text`, `--color-text-on-accent`, `--color-*-border`) instead of hardcoded dark-only Tailwind palette utilities (`bg-emerald-500/20`, `bg-black/*`, `bg-white/*`, `bg-zinc-*`, `border-white/*`, `text-white`, `border-t-white`).

#### Scenario: Render VersionConflictModal in dark and light themes
- **WHEN** `VersionConflictModal` is displayed on top of the editor canvas
- **THEN** its backdrop MUST use `bg-[var(--color-backdrop)]` and its dialog panel MUST use `border-[var(--color-border)]` and `bg-[var(--color-glass-popover)]` with semantic text tokens

#### Scenario: Render Batch Studio overlay and active-state controls
- **WHEN** `BatchUploadSection` renders a thumbnail remove button or `BatchPipelineConfigSection` renders a selected aspect ratio button
- **THEN** the controls MUST use `var(--color-backdrop)` and `var(--color-text-on-accent)` instead of hardcoded `bg-black/60` or `text-white`

#### Scenario: Light and dark appearance parity across agent cards, modals, and template galleries
- **WHEN** the user toggles between Light and Dark appearance and opens `PlanReviewCard`, `CandidateDrawer`, `MarketingTemplateModal`, or `WorkspacePage`
- **THEN** all badges, overlays, action buttons, and spinners MUST resolve their colors through semantic theme tokens without hardcoded dark-only contrast regressions.
