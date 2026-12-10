## Why

The studio is dark-only. Although `apple-theme.css` defines a small set of CSS variables, the UI still contains roughly 154 hardcoded color utilities (`zinc-*`, `white/10`, `black/…`), so surfaces, text, and controls cannot follow a light appearance. macOS and iOS users expect an app to respect the system appearance, and the current coupling makes every new component a potential theme regression.

## What Changes

- Introduce a semantic design-token layer with dark and light values for window background, canvas artboard, glass surfaces, borders, text hierarchy, shadows, and accents.
- Add a tri-state appearance preference (`system` | `light` | `dark`), persisted locally alongside future UI preferences.
- Apply the resolved appearance before first paint from an inline script in `index.html`, preventing a dark flash on light systems.
- Replace hardcoded color utilities across editor, auth, workspace, and settings pages with semantic tokens.
- Make Konva canvas artboard and interaction overlays theme-aware; the artboard uses Apple light gray `#E5E5EA` in light mode.
- Add an appearance switcher in the editor top navigation and the settings page.
- Keep the existing dark appearance pixel-identical when `dark` resolves.

## Capabilities

### New Capabilities

- `theme-system`: Runtime appearance selection (system/light/dark), semantic color tokens, local persistence, flash-free startup, and theme-aware canvas and pages.

### Modified Capabilities

<!-- No existing requirement is changing; the appearance system is new behavior. -->

## Impact

- Frontend only; no backend API, schema, or database changes.
- New files: `frontend/src/stores/usePreferencesStore.ts`, `frontend/src/components/ui/ThemeToggle.tsx`, token additions in `frontend/src/styles/apple-theme.css`.
- Modified: `frontend/index.html`, `frontend/src/features/layout/*`, `frontend/src/features/canvas/CanvasStage.tsx`, `frontend/src/pages/**/*.tsx`, `frontend/src/components/ui/GlassIsland.tsx`.
- No new npm dependencies; the preference store uses the existing `zustand` package.
- Tests: add a preference-store test and a theme-toggle test; stub `matchMedia` in the Vitest setup so existing tests keep the current dark defaults.
