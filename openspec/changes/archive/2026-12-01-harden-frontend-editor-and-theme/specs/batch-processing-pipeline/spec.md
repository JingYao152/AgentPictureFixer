## ADDED Requirements

### Requirement: Accessible Pipeline Step Removal Controls
Every icon-only step removal button inside `BatchPipelineConfigSection.tsx` SHALL carry a localized `aria-label` so screen readers and keyboard users can identify the action unambiguously.

#### Scenario: Screen reader inspects batch pipeline step removal button
- **WHEN** `BatchPipelineConfigSection` renders one or more pipeline steps
- **THEN** each step's delete button MUST have a non-empty localized `aria-label`.
