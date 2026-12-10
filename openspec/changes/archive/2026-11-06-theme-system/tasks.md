## 1. Token foundation

- [x] 1.1 Extend `frontend/src/styles/apple-theme.css` with dark and light semantic tokens (`surface`, `surface-elevated`, `border`, `text-primary`, `text-secondary`, `text-on-accent`, `shadow-island`, `canvas-bg`, `artboard-bg`, `accent-blue`), keeping the existing dark values byte-identical; verify with `pnpm build` and inspect computed values on `:root[data-theme="light"]` vs `:root[data-theme="dark"]`
- [x] 1.2 Add the dependency-free pre-paint script to `frontend/index.html` that reads `studio.preferences`, resolves `system` with `matchMedia`, and sets `data-theme` plus `color-scheme` before the module bundle; verify with `pnpm dev` by setting `studio.preferences` to `{"state":{"theme":"light"},"version":0}`, hard-reloading, and confirming `<html>` is light before the first paint
- [x] 1.3 Add a `matchMedia` stub to the Vitest setup that defaults to dark and dispatches change events; verify `pnpm test` still passes with the existing suite

## 2. Preference state and controls

- [x] 2.1 Create `frontend/src/stores/usePreferencesStore.ts` with `theme: "system" | "light" | "dark"`, Zustand `persist`, and a resolved-theme selector; verify with a new unit test covering default `system`, explicit override, and persisted reload
- [x] 2.2 Create `frontend/src/components/ui/ThemeToggle.tsx` exposing `system`, `light`, and `dark` with accessible labels; verify with a Testing Library test that each option updates the store and the rendered `data-theme`
- [x] 2.3 Mount `ThemeToggle` in `frontend/src/features/layout/TopNav.tsx` and `frontend/src/pages/settings/SettingsPage.tsx`; verify switching from either surface updates every page without losing canvas state

## 3. Hardcoded color sweep

- [x] 3.1 Replace hardcoded colors in editor features (`layout/`, `inspector/`, `agent-bar/`, `canvas/` overlays) using the mapping in `design.md`; verify `grep -rnE "zinc-|white/[0-9]|black/[0-9]|#[0-9A-Fa-f]{3,6}" frontend/src/features --include="*.tsx"` returns no color utilities outside intentional status accents
- [x] 3.2 Replace hardcoded colors in `frontend/src/pages/**/*.tsx` (auth, workspace, editor, settings) using the same mapping; verify the same grep over `frontend/src/pages` returns no color utilities
- [x] 3.3 Normalize `GlassIsland` and shared UI components to consume only `--color-*` tokens; verify the same grep over `frontend/src/components` returns no color utilities

## 4. Canvas theming

- [x] 4.1 Add `frontend/src/features/canvas/useThemeColors.ts` returning resolved `artboard`, `selection`, `overlay`, and `grid` colors; verify with a unit test that light resolves `artboard` to `#E5E5EA` and dark to `#18181B`
- [x] 4.2 Wire `useThemeColors` into `frontend/src/features/canvas/CanvasStage.tsx` and its crop, eyedropper, and mask overlays; verify a theme switch redraws the artboard and overlays without reload

## 5. Verification

- [x] 5.1 Run `cd frontend && pnpm biome check --write . && pnpm tsc --noEmit && pnpm test` and confirm all checks pass
- [x] 5.2 Perform a visual audit of authentication, workspace, editor, and settings in `system`, `light`, and `dark`; verify legible text, visible borders, undistorted glass, and no startup flash
- [x] 5.3 Confirm the repository grep for hardcoded color utilities returns zero matches outside the token file and intentional status accents
