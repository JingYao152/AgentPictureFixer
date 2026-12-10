# Design: Fix Stitch Architecture Review Findings

## 1. `StatusPill` Integration in `BatchStudioPage`

- Add optional `icon?: ReactNode` to `StatusPillProps` while preserving `Readonly<StatusPillProps>`, `tone`, `children`, `className`, and `"data-testid"`.
- Map `BatchStudioPage.tsx` `renderStatusBadge(status)` directly onto `StatusPill`:
  - `succeeded` / `completed` → `tone="success"`, `icon={<CheckCircle2 className="h-3 w-3" />}`
  - `failed` / `partial_failed` → `tone="danger"`, `icon={<AlertCircle className="h-3 w-3" />}`
  - `running` → `tone="info"`, `icon={<Loader2 className="h-3 w-3 animate-spin" />}`
  - `cancelled` → `tone="neutral"`, `icon={<XCircle className="h-3 w-3" />}`
  - fallback → `tone="neutral"` (no icon)
- Pass `className="text-[11px]"` to match existing badge sizing while delegating all background/text colors strictly to Apple HIG CSS tokens.

## 2. `UsageDailyChart` Boundary & Token Fixes

- **SVG Structure & Color Tokens** (matching `08871f4`):
  - Remove the unattributed `<g key={point.date}>` wrapper and put `key={point.date}` directly on `<rect>`.
  - Set `fill={value > 0 ? "var(--color-accent-blue)" : "var(--color-surface-hover)"}` for both `"cost"` and `"runs"` metrics, keeping `opacity={value > 0 ? 0.9 : 0.45}`.
- **Axis Date Label Deduplication**:
  - `series.length === 0`: render no date row.
  - `series.length === 1`: render `[series[0].date]`.
  - `series.length === 2`: render `[series[0].date, series[1].date]`.
  - `series.length >= 3`: render `[series[0].date, series[Math.floor(series.length / 2)].date, series[series.length - 1].date]`.

## 3. Stitch Skills Deduplication & Hygiene

- `.agents/skills/stitch-*` serves as the single canonical directory for all 10 Stitch skills.
- Strip upstream test suites (`test/`, `tests/`) and Node package metadata (`package.json`, `package-lock.json`) that are unused by skill execution.
- Replace `.claude/skills/stitch-*` with relative symlinks (`../../.agents/skills/stitch-<name>`) so Claude and generic agent tooling share one source of truth with zero duplicated files.
