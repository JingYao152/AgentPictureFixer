## Context

See `proposal.md` for motivation and `specs/theme-system/spec.md` for required behavior.

Current state that shapes the approach:

- `frontend/src/styles/apple-theme.css` already defines CSS custom properties through Tailwind v4 `@theme`, but only for the dark palette.
- Roughly 154 color utilities are hardcoded across `features/` and `pages/`; about two thirds live in the authentication, workspace, and settings pages rather than the editor.
- `GlassIsland` already consumes tokens, but several call sites mix tokenized and hardcoded values in the same element.
- The Konva stage draws its artboard and overlays imperatively, so it does not inherit CSS variables automatically.
- The frontend owns only transient viewport state in Zustand; TanStack Query owns server state. Appearance is neither, so it needs a separate client-preference owner.
- There is no backend preference field and no i18n dependency yet; this change must not add either.

## Goals / Non-Goals

**Goals:**

- One semantic token vocabulary shared by every page and by the Konva stage.
- A single resolved appearance value (`light` | `dark`) that drives the DOM and the canvas.
- Zero flash on startup and zero change to the existing dark rendering.
- A preference store that can later also hold locale without restructuring.

**Non-Goals:**

- Account-synchronized preferences or backend schema changes.
- Automatic per-image or per-layer theme adaptation.
- Reworking component layout, motion, or typography.
- Introducing a UI component library or a CSS-in-JS runtime.

## Decisions

### 1. Semantic tokens with `[data-theme]` overrides

Keep the existing token names and extend them with a small semantic set: `surface`, `surface-elevated`, `border`, `text-primary`, `text-secondary`, `text-on-accent`, `shadow-island`, `canvas-bg`, `artboard-bg`, `accent-blue`.

Dark values live on `:root, :root[data-theme="dark"]`; light values on `:root[data-theme="light"]`. Every component uses `var(--color-…)` or a Tailwind utility backed by the token.

Alternatives considered:

- **Two parallel class sets** (`dark:` variants everywhere). Rejected: doubles every className and makes missed states likely.
- **A second stylesheet swapped at runtime**. Rejected: two sources of truth and a flash between swaps.

### 2. Tri-state preference in a dedicated Zustand store

Add `usePreferencesStore` with `{ theme: "system" | "light" | "dark", locale?: string }`, persisted under a single localStorage key (`studio.preferences`) via Zustand's `persist` middleware. A selector resolves `system` through `window.matchMedia("(prefers-color-scheme: dark)")` and subscribes to its `change` event.

Alternatives considered:

- **React context only**. Rejected: persistence and cross-page availability would be reimplemented.
- **Backend user setting**. Rejected for this change: no requirement to sync, and it would add schema and API churn.

### 3. Pre-paint resolution in `index.html`

An inline script reads the persisted preference, resolves `system` with `matchMedia`, and sets both `data-theme` and `color-scheme` on `<html>` before the module bundle loads. React then hydrates the same value, so the first painted frame is already correct.

Alternatives considered:

- **CSS-only `prefers-color-scheme`**. Rejected: cannot honor an explicit override.
- **Resolve after React mounts**. Rejected: visible dark flash on light systems.

### 4. Sweep hardcoded utilities with a fixed mapping

The replacement map is deliberately small and mechanical:

| Existing | Replacement |
|---|---|
| `bg-[#0F0F12]`, `bg-zinc-950` | `bg-[var(--color-canvas-bg)]` |
| `bg-zinc-900/…`, `bg-white/5` | `bg-[var(--color-surface)]` |
| `border-white/10` | `border-[var(--color-border)]` |
| `text-white`, `hover:text-white` | `text-[var(--color-text-primary)]` |
| `text-zinc-400`, `text-zinc-500` | `text-[var(--color-text-secondary)]` |
| `#0071E3` | `text-[var(--color-accent-blue)]` / `bg-[var(--color-accent-blue)]` |

Accent and semantic status colors (green/amber/red) stay unchanged in both appearances. The acceptance check is a repository grep returning zero hardcoded color utilities outside the token file.

### 5. Konva reads resolved colors through one hook

Add `useThemeColors()` that returns the currently resolved token values the canvas needs (`artboard`, `selection`, `overlay`, `grid`). `CanvasStage` and its overlays take these values as props. The hook re-renders when the resolved appearance changes, which forces Konva to redraw with the new colors.

Alternatives considered:

- **Read CSS variables inside Konva event handlers**. Rejected: values would be stale after a theme switch and hard to test.
- **Hardcode a light/dark pair in the canvas module**. Rejected: duplicates the palette.

### 6. Test strategy

- Stub `window.matchMedia` in the Vitest setup and default it to dark so existing tests keep today's rendering.
- Unit-test preference resolution (default, explicit, system change) and the toggle control.
- Add the hardcoded-color grep as a manual acceptance check rather than a brittle test.

## Risks / Trade-offs

- **[Missed hardcoded color]** → Run the grep check per page group and review screenshots in both appearances; the mapping table keeps the sweep mechanical.
- **[Light glass looks washed out]** → Tune light surface opacity and border contrast as a token-only change, with no component edits.
- **[Light shadows look dirty]** → Use a separate, softer light shadow token rather than reducing opacity per component.
- **[Theme flash in production only]** → Keep the pre-paint script dependency-free and synchronous; test with a cold load, not an HMR reload.
- **[Konva does not redraw on CSS changes]** → Drive canvas colors from resolved state, not from CSS variables read at draw time.
- **[Tailwind v4 specificity surprises]** → Override tokens on `:root[data-theme="…"]` and verify computed values, not just the stylesheet.
- **[Existing tests assume dark]** → Stub `matchMedia` to dark and keep dark tokens byte-identical to the current values.

## Migration Plan

1. Add light/dark token sets and the pre-paint script.
2. Add the preference store and `useThemeColors`, then wire the switchers.
3. Sweep pages and features with the mapping table.
4. Verify both appearances across all four page groups and the canvas.
5. Roll back by reverting the frontend change; no persisted data or backend state is involved. A stored explicit preference that no longer has a matching theme resolves to `system`.
