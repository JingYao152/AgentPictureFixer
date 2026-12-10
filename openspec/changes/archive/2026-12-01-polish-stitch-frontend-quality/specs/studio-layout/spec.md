# Delta Specification: `studio-layout`

## ADDED Requirements

### Requirement: Modular Revision Conflict Modal

The editor revision conflict prompt SHALL be encapsulated in a dedicated `VersionConflictModal` component under `frontend/src/features/canvas/` with `Readonly` props rather than rendered inline inside `StudioEditorPage`.

#### Scenario: Trigger revision conflict resolution actions
- **WHEN** `VersionConflictModal` is open and the user clicks keep-changes or load-latest
- **THEN** the corresponding callback (`onKeepChanges` or `onLoadLatest`) MUST be invoked

### Requirement: Accessible Split Compare Divider and Toast Live Regions

The split comparison divider SHALL display a visible semantic focus ring when focused via keyboard (`focus-visible`), and `EditorToastBanner` SHALL announce errors via `role="alert"` while using `<output>` for non-error tones with distinct semantic styling across `"status"`, `"info"`, and `"error"`.

#### Scenario: Focus split compare divider via keyboard
- **WHEN** a keyboard user tabs to the vertical `<hr>` divider in `SplitCompareOverlay`
- **THEN** the divider MUST expose `focus-visible` ring styling using `var(--color-accent-blue)`

#### Scenario: Announce error vs status/info editor toasts
- **WHEN** `EditorToastBanner` renders with `tone="error"`
- **THEN** its root container MUST expose `role="alert"` with danger tokens
- **WHEN** `EditorToastBanner` renders with `tone="status"` or `tone="info"`
- **THEN** its root container MUST render an `<output>` element with distinct visual styling for `"info"` vs `"status"`
