# Delta Specification: `batch-processing-pipeline`

## ADDED Requirements

### Requirement: Theme-Tokenized Batch Status Badges

The Batch Studio UI SHALL render batch job and item status indicators using the shared `StatusPill` component mapped to Apple HIG CSS tokens rather than hardcoded dark-mode Tailwind palette classes, preserving semantic icons, loading spin animations, and localized status labels.

#### Scenario: Render status badges across batch states
- **WHEN** `BatchStudioPage` displays jobs or items in `succeeded`, `failed`, `running`, `cancelled`, or `pending` states
- **THEN** each badge MUST render through `StatusPill` using semantic CSS token tones (`success`, `danger`, `info`, `neutral`) with its corresponding icon and localized label
