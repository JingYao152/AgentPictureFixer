## ADDED Requirements

### Requirement: Brush Mask Lifecycle, Text Transform, and Editor A11y Hardening
The brush mask layer SHALL run marching-ants animation only when enabled with active strokes, compute tap thresholds in screen pixels without stale stroke closures, and clear uncommitted drafts when disabled; text replacement SHALL respect target layer transforms and opaque-alpha masks; editor modals, inspector tabs, standalone plan review cards, and agent turn aborts SHALL maintain accessible, leak-free behavior.

#### Scenario: Standalone PlanReviewCard revision provenance and AbortController cleanup
- **WHEN** a standalone `PlanReviewCard` renders QA provenance or an agent session unmounts/switches sessions
- **THEN** clicking a provenance revision triggers `onCompareRevision` (or renders a non-interactive `<span>` when omitted), and in-flight agent turns are aborted cleanly

#### Scenario: Inspector tabs and BrushMaskLayer lifecycle
- **WHEN** the user interacts with Inspector tabs or exits brush mode
- **THEN** tabs expose `role="tablist"`, `role="tab"`, `aria-selected`, and `title`, and `BrushMaskLayer` stops animation and clears uncommitted drafts when disabled
