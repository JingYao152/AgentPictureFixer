## MODIFIED Requirements

### Requirement: Brush Mask Lifecycle, Text Transform, and Editor A11y Hardening
`BrushMaskLayer.tsx` SHALL run its marching-ants animation only when enabled with at least one `"brush"` stroke present, scale tap detection by stage zoom without stale stroke closures, clear uncommitted drafts on disable, finalize active strokes when pointer release occurs outside the Konva stage; text replacement SHALL respect target layer transforms and opaque-alpha masks; `Inspector.tsx` SHALL expose WAI-ARIA `tablist`/`tab`/`aria-selected` semantics with valid `py-0.5` padding; `PlanReviewCard` SHALL render a non-interactive `<span>` when `onSelectRevision` is omitted; and `useEditorAgentSession.ts` SHALL abort prior `AbortController` instances on new turns, unmount, or `sessionId` changes.

#### Scenario: Standalone PlanReviewCard revision provenance and AbortController cleanup
- **WHEN** a standalone `PlanReviewCard` renders QA provenance or an agent session unmounts/switches sessions
- **THEN** clicking a provenance revision triggers `onCompareRevision` (or renders a non-interactive `<span>` when omitted), and in-flight agent turns are aborted cleanly

#### Scenario: Inspector tabs and BrushMaskLayer lifecycle
- **WHEN** the user interacts with Inspector tabs or exits brush mode
- **THEN** tabs expose `role="tablist"`, `role="tab"`, `aria-selected`, and `title`, and `BrushMaskLayer` stops animation and clears uncommitted drafts when disabled

#### Scenario: Eraser-only strokes do not spin idle animation and outside-stage mouseup ends drawing
- **WHEN** `BrushMaskLayer` contains only `"eraser"` strokes, or a user starts painting on the canvas and releases the mouse button outside the Konva stage
- **THEN** `Konva.Animation` MUST remain stopped for eraser-only strokes, and the `window` pointer-up listener MUST end drawing and reset `isDrawing.current` cleanly.

#### Scenario: Hardened brush, agent abort, and PlanReviewCard behaviors are verified by unit tests
- **WHEN** the frontend Vitest suite runs
- **THEN** dedicated tests MUST assert `BrushMaskLayer` animation gating / zoom tap threshold / draft reset, `useEditorAgentSession` `AbortController` cancellation, and `PlanReviewCard` non-interactive `<span>` fallback.
