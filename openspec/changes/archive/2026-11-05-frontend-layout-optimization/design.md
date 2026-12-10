## Context

See proposal.md → Why for motivation. The existing layout uses four floating GlassIsland panels positioned with `fixed` CSS and hard-coded pixel offsets in `apple-theme.css`. Each component manages its own position independently; there is no shared layout grid. The canvas safe-area is computed by `.studio-canvas` offsets in CSS, not programmatically.

Constraints:
- No new npm dependencies (project CLAUDE.md: shortest diff, no new libs for what a few lines can do)
- Tailwind CSS v4 + `@theme` token system is the styling authority
- `motion` (Motion for React) is already installed — spring animations may use it
- `react-konva` canvas must not be interrupted by layout changes

## Goals / Non-Goals

**Goals:**
- Increase canvas-visible area by narrowing Inspector from 320px to 288px
- Raise AI prompt bar's visual priority (wider, larger text)
- Reduce BottomBar cognitive load by collapsing zoom presets into a single `<select>`
- Decouple Compare affordance from zoom controls
- Make Inspector adjustment groups collapsible; layer list support drag-to-reorder

**Non-Goals:**
- Responsive overhaul below 600px (existing breakpoints preserved as-is)
- Drag-and-drop library integration (use HTML5 native drag API only)
- New tool additions to the Toolbox
- Backend API changes

## Decisions

### D1: Inspector width 288px vs keeping 320px
Rationale: 288px still fits 11 ScrubberSliders (label + track + value) at the existing `px-4` padding. It reclaims 32px for the canvas. The `.studio-canvas` right offset drops from `352px` to `304px` (288 + 16px gap).

Alternatives considered: 256px was too narrow for the layer name truncation; keeping 320px provided no canvas gain.

### D2: Zoom presets → native `<select>`
Rationale: Four `<button>` elements + current zoom `<span>` require ~90px of horizontal space. A single `<select>` with the same options fits in ~80px and also reflects non-preset values. No JS needed beyond the existing `zoomTo` calls. Browser-native `<select>` is accessible by default.

Alternatives considered: A custom popover dropdown — rejected because it adds ~40 lines of state management for no UX gain over native.

### D3: Collapsible adjustment groups via `<details>`/`<summary>`
Rationale: `<details>` is a zero-JS, accessible HTML5 primitive. No animation needed for the initial pass. Avoids adding a React state array for 3 group-open states.

Trade-off: `<details>` does not animate the open/close transition. Acceptable for now — a CSS `max-height` transition can be layered later without changing spec requirements. `ponytail: <details> no open/close animation, add motion.div wrapper when transition is requested`

### D4: Layer drag-to-reorder via HTML5 drag API
Rationale: The existing `onReorderLayer(layerId, "up" | "down")` interface uses directional moves. Drag-to-reorder needs index-based targeting. We call `onReorderLayer` N times to move a layer from source index to dest index (simulating a sequence of "up"/"down") or we extend the callback signature. 

Decision: Extend `onReorderLayer` to also accept `(layerId: string, targetIndex: number)` — the existing `useDocumentHistory` hook's implementation handles both. This keeps the HTML5 drag handler simple.

Alternatives considered: Keep the "up/down" API and compute number of moves — fragile and O(n). Rejected.

### D5: Compare button as independent `studio-compare-btn` island
Rationale: Compare and zoom are unrelated operations. Separating them reduces visual coupling in the BottomBar. The Compare island is anchored `fixed bottom-4 left-4`, mirroring the Toolbox's left-edge anchoring principle.

## Risks / Trade-offs

- [Risk] `onReorderLayer` signature extension may break callers in `App.tsx` → Mitigation: add an overload type union; existing callers passing `"up"|"down"` still typecheck; no backend changes needed.
- [Risk] `<details>` collapse hides sliders mid-drag on ScrubberSlider → Mitigation: `pointer-events-none` on `<summary>` during active scrub; already guarded by `onPointerDown` stopPropagation in Inspector.
- [Risk] HTML5 drag API has known quirks on touch devices → Mitigation: touch drag falls back to the existing ChevronUp/ChevronDown buttons; spec does not require touch drag.

## Migration Plan

1. Update `apple-theme.css` token and `.studio-canvas` offset first (visual-only, no logic change).
2. Update `BottomBar.tsx` — replace button presets with `<select>`, extract Compare to new island.
3. Update `AgentBar.tsx` — widen idle state, two-row running state.
4. Update `Inspector.tsx` — remove `expanded` toggle on wide viewport, wrap adjustment groups in `<details>`, add drag-to-reorder to layer list.
5. Update `TopNav.tsx` — compact layout adjustments.
6. Run `pnpm biome check --write . && pnpm tsc --noEmit` to verify.

Rollback: All changes are confined to 5 frontend files + 1 CSS file. Git revert of those files restores prior state with no data migration needed.

## Open Questions

None — all decisions are resolved above.
