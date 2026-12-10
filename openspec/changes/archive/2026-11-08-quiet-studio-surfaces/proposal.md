## Why

The studio's surfaces currently read like a landing page: slogans, descriptive paragraphs, and secondary metadata compensate for weak layout hierarchy. This dilutes the single next action on every screen, inflates the translation surface, and hides real defects — seven referenced i18n keys are missing (so raw keys render), and the toolbox advertises shortcuts that do not exist. Removing the copy first is the cheapest way to make the remaining layout problems visible.

## What Changes

- Remove slogans, aspirational adjectives, and explanatory descriptions from the authentication, workspace, and settings surfaces (for example the auth tagline and every settings group description).
- Reduce visible copy to decisions and state: control labels, placeholders, progress, errors/recovery, destructive confirmations, and limits.
- Remove secondary metadata from normal operation: project counts, layer counts, candidate counts in titles, plan execution-mode badges, internal tool identifiers, and layer role badges.
- Remove shortcut hints for behavior that is not implemented (the toolbox's `V/H/C/T/I` hints), keeping only the tool name.
- Move the remaining user-facing literals (brand, empty states, placeholders, default titles) into the `en` / `zh-CN` catalogues.
- Add typed i18n resources so a missing catalogue key fails `pnpm tsc --noEmit`, and fix the seven keys currently missing:
  `inspector.hideLayer`, `inspector.showLayer`, `inspector.lockLayer`, `inspector.unlockLayer`,
  `exportModal.scale.web`, `exportModal.scale.print`, `exportModal.scale.ultraHd`.
- Update frontend tests that assert literal English copy to query by role or catalogue key instead.
- Out of scope: layout restructuring (workspace single-entry composer, single bottom command surface) and backend contract changes (plan execution mode, SSE descriptions).

## Capabilities

### New Capabilities

- `surface-copy`: Defines what text may appear on each studio surface, which secondary metadata stays out of the default view, and the guarantee that every visible string resolves from the catalogue at build time.

### Modified Capabilities

<!-- None. The new capability covers the copy policy and catalogue-completeness guarantee; existing capability behavior is unchanged. -->

## Impact

- **Frontend surfaces**: `src/pages/auth`, `src/pages/workspace`, `src/pages/settings`, `src/features/layout`, `src/features/agent-bar`, `src/features/canvas`, `src/features/export`, `src/features/inspector`.
- **Localization**: `src/i18n/locales/en.json`, `src/i18n/locales/zh-CN.json`, new type augmentation for `react-i18next`, and `src/i18n/__tests__/catalogues.test.ts`.
- **Tests**: `src/pages/editor/__tests__/StudioEditorPage.test.tsx`, `src/components/ui/__tests__/{ThemeToggle,LanguageToggle}.test.tsx`.
- **Unchanged**: backend, OpenAPI contracts, database, runtime dependencies.
