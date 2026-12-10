# Delta Specification: `usage-cost-dashboard`

## ADDED Requirements

### Requirement: Usage Daily Chart Boundary Labels and Bar Tokens

The `UsageDailyChart` component SHALL render non-duplicate x-axis date labels adapted to series length (1 label for 1 day, 2 labels for 2 days, and 3 start/mid/end labels for 3 or more days) and SHALL fill non-zero bars with `var(--color-accent-blue)` and zero-value bars with `var(--color-surface-hover)` across both `cost` and `runs` metrics without redundant SVG `<g>` wrappers.

#### Scenario: Short series avoids duplicate axis dates
- **WHEN** `UsageDailyChart` renders a `series` containing 1 or 2 daily points
- **THEN** the axis MUST render exactly 1 or 2 distinct date labels respectively without repeating dates

#### Scenario: Bar fills use theme tokens for both metrics
- **WHEN** `UsageDailyChart` renders points with positive and zero values in either `cost` or `runs` metric mode
- **THEN** positive bars MUST use `fill="var(--color-accent-blue)"` and zero bars MUST use `fill="var(--color-surface-hover)"` directly on `<rect>` elements
