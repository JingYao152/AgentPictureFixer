## Context

Existing `openspec/specs/studio-layout/spec.md` mandates:
- At `>= 900px`: Inspector is fixed `288px` wide, full-height, with no toggle button.
- At `>= 600px`: Idle AgentBar width is `480px–600px` with `14px` (`text-sm`) input text.
- Vertical separation between AgentBar bottom edge and BottomBar is `>= 56px`.
- Compare button (`studio-compare-btn`) is an independent floating island at bottom-left (`>= 12px` from viewport edges).

Meanwhile, backend targetless-aesthetic clarification is already implemented in `backend/app/agent/ambiguity.py` (`detect_ambiguous_aesthetic`) and `backend/app/agent/mode_router.py`. Therefore this change keeps code edits purely in the frontend and verifies the full stack (including live ambiguity clarification) in the real-browser E2E walkthrough.

## Decisions

### 1. Breakpoint Detection (`useMediaQuery.ts`)
- Add `frontend/src/hooks/useMediaQuery.ts` wrapping `window.matchMedia(query)` with a jsdom/SSR-safe default (`defaultMatches = true` for `"(min-width: 900px)"` when `window.matchMedia` is unavailable) so all existing wide-viewport unit tests remain 100% deterministic without requiring `matchMedia` mocks.

### 2. Responsive Island Geometry & Layering
- **Desktop (`>= 900px`)**: Completely unchanged.
- **Tablet / Narrow Desktop (`600px–899px`)**:
  - `Inspector` is collapsed by default (`isInspectorDrawerOpen = false`) and opens as a right-aligned frosted-glass overlay drawer (`w-[min(320px,calc(100vw-24px))]`, `z-50`, `role="dialog"`, `aria-modal="true"`) with backdrop (`bg-[var(--color-backdrop)]`) when toggled from `TopNav`.
  - `TopNav` receives `isNarrowViewport`, `isInspectorOpen`, and `onToggleInspector`, showing an Inspector toggle button (`aria-expanded={isInspectorOpen}`, `aria-label`) only when `isNarrowViewport` is true, and collapsing secondary button text labels below `768px`.
  - Opening the narrow-viewport Inspector drawer closes `StudioCommandPalette` (and `ShortcutCheatsheetModal` if present), and pressing `Escape` or clicking the backdrop closes the drawer and restores focus to the `TopNav` toggle button.
  - `CompareFloatingIsland` collapses text labels (`hidden md:inline`) to icon-only pills below `768px` (retaining `aria-label` + `title`) so it never collides with `BottomBar`.
  - `StudioBottomDock` keeps `min-[900px]:pr-[288px]` and uses symmetric `px-3` below `900px`.
- **Mobile (`< 600px` / `< 640px`)**:
  - `AgentBar` applies `min-[600px]:min-w-[480px]` instead of unconditional `min-w-[480px]`, sizing fluidly to `w-[calc(100vw-24px)] max-w-[600px]` below `600px` while keeping `text-sm` (`14px`) input text and `>= 56px` clearance above the bottom controls.
  - `BottomBar` shifts from `left-1/2 -translate-x-1/2` to `right-3 left-auto translate-x-0` below `640px` while `CompareFloatingIsland` anchors at `left-3` (icon-only), guaranteeing non-overlapping horizontal separation even at `360px–390px`.
  - `Toolbox` compacts to `left-2 p-1 gap-1` below `600px` (`z-40`, below Inspector drawer `z-50`).

### 3. Static Favicon Asset Hygiene
- Create `frontend/public/favicon.svg` (< 1 KB crisp vector aperture/sparkle icon) and add `<link rel="icon" type="image/svg+xml" href="/favicon.svg" />` to `frontend/index.html`.

### 4. Real-Browser E2E Walkthrough Protocol
- Update `docs/testing/web-trial-cases.md` with structured viewport + feature cases:
  - Desktop (`1440×900`): Upload → `⌘K` Command Palette → Adjust/Undo → Ambiguous Clarification (`"帮我把它弄得好看一点"`, verifying `ambiguity.py` live) → Multi-step Plan Confirm/Cancel → Split Compare → Export PNG/PSD.
  - Tablet (`768×1024`) & Mobile (`390×844`): Inspector drawer toggle/`Escape`/backdrop close, non-overlapping Compare & BottomBar, fluid AgentBar with zero horizontal overflow.
- Execute against local dev servers and record pass/fail outcomes, console error audit (`0` unexpected 404/5xx), and any fixes in `docs/testing/web-trial-report.md`.

## Risks / Trade-offs

- **Cross-Spec coordination with Spec 1 (`BottomBar.tsx`)**: If Spec 1's `?` cheatsheet button is already merged into `BottomBar.tsx`, it uses `hidden sm:inline-flex` so `< 640px` mobile `BottomBar` remains compact and collision-free.
- **No backend regressions**: Leaving `backend/app/agent/ambiguity.py` untouched avoids unnecessary backend churn while still verifying its live behavior during E2E.
