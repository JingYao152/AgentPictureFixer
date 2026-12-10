## 1. Responsive Studio Layout (`< 900px` & `< 600px`)

- [x] 1.1 Create `frontend/src/hooks/useMediaQuery.ts` (with jsdom-safe `defaultMatches` fallback) and wire narrow-viewport (`< 900px`) collapsible Inspector overlay drawer state (`role="dialog"`, `aria-modal="true"`, `z-50`, backdrop click & `Escape` dismissal, mutual exclusion with `StudioCommandPalette`) across `StudioEditorPage.tsx`, `TopNav.tsx`, and `Inspector.tsx`, preserving unchanged fixed-288px Inspector at `>= 900px`.
- [x] 1.2 Make `CompareFloatingIsland.tsx`, `BottomBar.tsx`, `TopNav.tsx`, `Toolbox.tsx`, and `AgentBar.tsx` collision-free across `< 768px`, `< 640px`, and `< 600px` (icon-only Compare below `768px`, right-anchored BottomBar below `640px`, fluid `AgentBar` width below `600px` while keeping `480px–600px` at `>= 600px` and `>= 56px` vertical clearance).
- [x] 1.3 Add `en.json` and `zh-CN.json` keys for the narrow-viewport Inspector toggle button and drawer close label.
- [x] 1.4 Add frontend unit/component tests verifying `< 900px` Inspector drawer toggle/`Escape`/backdrop close, `>= 900px` fixed Inspector preservation, and `< 600px` fluid AgentBar & non-overlapping bottom controls.

## 2. Static Favicon & Asset Hygiene

- [x] 2.1 Create `frontend/public/favicon.svg` and register `<link rel="icon" type="image/svg+xml" href="/favicon.svg" />` in `frontend/index.html`.
- [x] 2.2 Verify Vite production build includes `dist/favicon.svg` and zero `/favicon.ico` 404 occurs in browser walkthrough.

## 3. Real-Browser E2E Walkthrough & Verification

- [x] 3.1 Update `docs/testing/web-trial-cases.md` with desktop (`1440×900`), tablet (`768×1024`), and mobile (`390×844`) responsive checks, `⌘K` Command Palette, live ambiguous-command clarification (`ambiguity.py`), Split Compare, and Export cases.
- [x] 3.2 Execute the real-browser walkthrough against running local services and update `docs/testing/web-trial-report.md` with verified results (confirming zero 5xx, zero `/favicon.ico` 404, zero floating island overlaps).
- [x] 3.3 Run full frontend & bundle verification (`cd frontend && npx @biomejs/biome check src && pnpm typecheck && npx vitest run --pool=vmThreads --maxWorkers=2 && npx vite build && pnpm check:bundle`).
