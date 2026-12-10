## Why

While AI Photo Studio is tuned for wide desktop screens (`>= 900px`), smaller laptop split-windows, tablets (`768px`), and mobile viewports (`390px`), as well as findings from `docs/testing/web-trial-report.md`, reveal three concrete polish gaps:
1. **Floating island collisions on narrow viewports (`< 900px` and `< 600px`)**:
   - `CompareFloatingIsland.tsx` (`fixed bottom-4 left-4`) collides horizontally with `BottomBar.tsx` (`fixed bottom-4 left-1/2 -translate-x-1/2`) below `~768px`.
   - `AgentBar.tsx` enforces `min-w-[480px]` in idle state, causing horizontal overflow below `520px` and crowding `Toolbox` (`left-4`) on `600px–899px` viewports.
   - `Inspector.tsx` below `900px` needs a collapsible slide-over glass drawer with a `TopNav` toggle button, backdrop dismissal, and `Escape` close so it never permanently occludes the canvas or collides with `StudioBottomDock`.
2. **Console & static asset noise**: `frontend/index.html` declares no `<link rel="icon">`, causing a guaranteed `/favicon.ico` 404 in browser devtools on every page load (recorded in `docs/testing/web-trial-report.md`).
3. **Outdated real-browser E2E walkthrough**: Since the 2026-11-19 trial report, major features (`⌘K` Command Palette, `ambiguity.py` deterministic clarification, Version Tree Branching, Brand Kit, Marketing Templates, Split Compare) have landed and need a fresh real-browser E2E walkthrough across desktop (`1440×900`), tablet (`768×1024`), and mobile (`390×844`) viewports.

## What Changes

- **Responsive Studio Layout Hardening (`< 900px` and `< 600px`)**:
  - Preserve every existing wide-viewport (`>= 900px` / `>= 600px`) guarantee in `studio-layout` (`Inspector` fixed 288px full-height with no toggle; `AgentBar` 480px–600px idle width; `Compare` bottom-left; `BottomBar` centered).
  - Below `900px`: collapse `Inspector` into an on-demand slide-over glass drawer (`role="dialog"`, `aria-modal="true"`, `z-50`) toggled from `TopNav`, dismissible via backdrop click or `Escape`, and mutually exclusive with `StudioCommandPalette` (and `ShortcutCheatsheetModal` if present). Compact `TopNav` secondary labels to icon-first controls below `768px`.
  - Below `768px` / `640px` / `600px`: compact `CompareFloatingIsland` to icon-only below `768px`, anchor `BottomBar` cleanly to bottom-right (`right-3`) below `640px` so it never collides with `Compare` (`left-3`), drop `AgentBar`'s `480px` minimum width floor below `600px` (`w-[calc(100vw-24px)] max-w-[600px]`), and compact `Toolbox` (`left-2`) without overlapping `TopNav` or `StudioBottomDock`.
- **Static Favicon & Asset Hygiene**:
  - Add `frontend/public/favicon.svg` and link it in `frontend/index.html` (`<link rel="icon" type="image/svg+xml" href="/favicon.svg" />`) to eliminate `/favicon.ico` 404 console errors.
- **Real-Browser E2E Walkthrough & Regression Report**:
  - Expand `docs/testing/web-trial-cases.md` to cover desktop (`1440×900`), tablet (`768×1024`), and mobile (`390×844`) responsive layout checks, `⌘K` Command Palette, live verification of existing `ambiguity.py` targetless-command clarification (`"帮我把它弄得好看一点"`), branch/split compare, and PNG/PSD export.
  - Execute the walkthrough against running local services and record verified evidence (`0` unexpected 404/5xx, `0` island overlaps) in `docs/testing/web-trial-report.md`.

## Capabilities

### Modified Capabilities
- `studio-layout`: Define collision-free responsive layout behavior below `900px`, `768px`, `640px`, and `600px` (collapsible Inspector overlay drawer, compact TopNav/Compare/BottomBar/Toolbox, fluid AgentBar) and static favicon hygiene while preserving all `>= 900px` / `>= 600px` guarantees.

## Impact

- **Pure frontend + E2E verification change**: Zero backend code or schema modifications (the existing `backend/app/agent/ambiguity.py` clarification path is verified live during E2E rather than re-implemented); zero new npm dependencies.
- **Files touched**: `frontend/index.html`, `frontend/public/favicon.svg`, `StudioEditorPage.tsx`, `TopNav.tsx`, `Inspector.tsx`, `AgentBar.tsx`, `BottomBar.tsx`, `CompareFloatingIsland.tsx`, `Toolbox.tsx`, `StudioBottomDock.tsx`, new `useMediaQuery.ts`, `en.json`, `zh-CN.json`, `docs/testing/web-trial-cases.md`, `docs/testing/web-trial-report.md`, plus frontend unit/component tests.
