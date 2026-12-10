# theme-system Specification

## Purpose

Lets every surface of the studio follow a light, dark, or system-driven appearance while preserving the Apple-grade visual hierarchy, so users can work comfortably in either environment without per-page inconsistencies.

## Requirements

### Requirement: Appearance preference resolution

The system SHALL support three appearance preferences: `system`, `light`, and `dark`. The default preference SHALL be `system`. When `system` is active, the resolved appearance SHALL follow the operating system color scheme and SHALL update live when the operating system preference changes.

#### Scenario: Follow the operating system by default

- **WHEN** a user opens the studio for the first time on a light-mode operating system
- **THEN** the studio MUST render in the light appearance
- **WHEN** the same user opens the studio on a dark-mode operating system
- **THEN** the studio MUST render in the dark appearance

#### Scenario: Live system appearance change

- **WHEN** the preference is `system` and the operating system switches from dark to light
- **THEN** the studio MUST update to the light appearance without a page reload

### Requirement: Explicit appearance selection persists

The system SHALL allow the user to override the system appearance with an explicit `light` or `dark` choice. An explicit choice SHALL persist across reloads and navigation between editor, workspace, authentication, and settings pages.

#### Scenario: Explicit choice survives reload

- **WHEN** the user selects `light` while the operating system is dark
- **THEN** the studio MUST render in light appearance
- **WHEN** the user reloads the page
- **THEN** the studio MUST still render in light appearance

#### Scenario: Return to system appearance

- **WHEN** the user selects `system` after an explicit override
- **THEN** the resolved appearance MUST immediately follow the operating system again

### Requirement: Flash-free initial render

The resolved appearance SHALL be applied before the first paint of the application. A user whose resolved appearance is light MUST NOT observe a dark frame during startup.

#### Scenario: No dark flash on a light system

- **WHEN** a light-mode user loads the editor with the default `system` preference
- **THEN** the first painted frame MUST already use the light appearance

### Requirement: Semantic theme tokens

All surfaces, text hierarchy, borders, shadows, warning feedback, elevated popovers, and accent colors SHALL derive from semantic theme tokens. The system SHALL provide a dark palette and a light palette, and the dark palette SHALL preserve the current dark appearance. In light appearance, warning text tokens MUST provide dark-amber contrast legible against light glass surfaces, and floating drawer/popover glass tokens MUST provide sufficient opacity (≥ 0.88) so underlying dark artwork does not wash out foreground text. Hardcoded per-component color values SHALL NOT be required to achieve either appearance.

#### Scenario: Both appearances render every page

- **WHEN** the user switches between light and dark
- **THEN** the authentication, workspace, editor, and settings pages MUST all render with legible text, visible borders, and correctly layered glass surfaces

#### Scenario: Dark appearance preserves current design

- **WHEN** the resolved appearance is dark
- **THEN** the rendered surfaces, text, borders, shadows, and accents MUST match the pre-change dark design

#### Scenario: Light appearance warning and floating drawer legibility

- **WHEN** the resolved appearance is light and a warning notice or expanded AgentBar/plan popover renders over a dark photograph
- **THEN** warning copy MUST use the high-contrast semantic warning token instead of raw bright yellow
- **AND** the popover surface MUST use the elevated opaque glass token so foreground text remains clearly legible

### Requirement: Theme-aware canvas artboard

The Konva canvas artboard and interaction overlays SHALL follow the resolved appearance. The light artboard SHALL use Apple light gray `#E5E5EA`. Selection, crop, eyedropper, and mask overlays SHALL remain legible in both appearances.

#### Scenario: Artboard color follows appearance

- **WHEN** the resolved appearance is light
- **THEN** the canvas artboard MUST render with `#E5E5EA`
- **WHEN** the resolved appearance is dark
- **THEN** the canvas artboard MUST render with the current dark artboard color

#### Scenario: Overlay legibility

- **WHEN** the user draws a crop region or mask overlay in either appearance
- **THEN** the overlay MUST remain distinguishable from the artboard and its controls

### Requirement: Appearance controls

The editor top navigation and the settings page SHALL expose an appearance control offering `system`, `light`, and `dark`. Changing the control SHALL apply the new appearance immediately and persist the choice.

#### Scenario: Switch from the editor

- **WHEN** the user chooses `light` from the editor top navigation
- **THEN** the editor MUST switch to light appearance immediately without losing canvas state

#### Scenario: Switch from settings

- **WHEN** the user chooses `dark` from the settings page
- **THEN** the settings page and subsequent editor pages MUST render in dark appearance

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
