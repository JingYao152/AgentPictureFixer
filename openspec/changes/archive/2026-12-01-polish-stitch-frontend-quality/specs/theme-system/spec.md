# Delta Specification: `theme-system`

## ADDED Requirements

### Requirement: Complete Semantic Token Coverage Across Modals and Batch Controls

Editor conflict modals and Batch Studio interactive controls SHALL use semantic CSS variables from `apple-theme.css` (`--color-backdrop`, `--color-border`, `--color-glass-popover`, `--color-text-on-accent`) rather than hardcoded Tailwind dark-only color classes (`bg-black/*`, `bg-zinc-*`, `border-white/*`, `text-white`).

#### Scenario: Render VersionConflictModal in dark and light themes
- **WHEN** `VersionConflictModal` is displayed on top of the editor canvas
- **THEN** its backdrop MUST use `bg-[var(--color-backdrop)]` and its dialog panel MUST use `border-[var(--color-border)]` and `bg-[var(--color-glass-popover)]` with semantic text tokens

#### Scenario: Render Batch Studio overlay and active-state controls
- **WHEN** `BatchUploadSection` renders a thumbnail remove button or `BatchPipelineConfigSection` renders a selected aspect ratio button
- **THEN** the controls MUST use `var(--color-backdrop)` and `var(--color-text-on-accent)` instead of hardcoded `bg-black/60` or `text-white`
