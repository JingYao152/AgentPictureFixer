# Tasks: Studio ⌘K Command Palette (`add-studio-command-palette`)

- [x] **Task 1: Extract shared `useStylePresets` hook and build `StudioCommandPalette` module**
  - Create `frontend/src/features/style-presets/useStylePresets.ts` and refactor `Inspector.tsx` to use it.
  - Create `frontend/src/features/command-palette/commandTypes.ts` (types, platform shortcut formatter, bilingual multi-token `filterCommands`) and `StudioCommandPalette.tsx` (Apple HIG glass dialog, `APPLE_SPRING` + `useReducedMotion`, ARIA combobox/listbox, `ArrowUp`/`ArrowDown`/`Home`/`End`/`Tab` focus trap/`⌘K` toggle-close/`Escape` cancel-close focus restoration, IME guard, empty state).
  - Add `frontend/src/features/command-palette/__tests__/StudioCommandPalette.test.tsx`.
  - Verify: `cd frontend && pnpm typecheck && pnpm test src/features/command-palette/`

- [x] **Task 2: Add `useStudioCommands` hook, Inspector tab jump, and `AgentBar` focus trigger**
  - Expose `requestInspectorTab(tab)` in `frontend/src/pages/editor/hooks/useEditorSelection.ts`.
  - Add optional `focusRequestSeq` prop to `frontend/src/features/agent-bar/AgentBar.tsx` and plumb through `StudioBottomDock.tsx`.
  - Create `frontend/src/pages/editor/hooks/useStudioCommands.tsx` with all 6 command groups, bilingual keywords, strict `isEditingPaused` allowlist (View & Preferences only), style preset eligibility guard, and non-default adjustment check for Reset Color.
  - Verify: `cd frontend && pnpm typecheck`

- [x] **Task 3: Wire split-guard `⌘K / Ctrl+K` shortcuts, `useDocumentHistory` dialog guard, `TopNav` trigger, and EN/ZH-CN i18n**
  - Update `frontend/src/pages/editor/useStudioShortcuts.ts` (`commandPaletteDisabled` + `onToggleCommandPalette`), `frontend/src/features/canvas/useDocumentHistory.ts` (dialog/contenteditable/IME guard on `⌘Z`/`⇧⌘Z`), `frontend/src/pages/editor/StudioEditorPage.tsx` (palette state, auto-close on conflict/export/text-edit), and `frontend/src/features/layout/TopNav.tsx` (responsive `⌘K` button).
  - Add complete EN / ZH-CN translations to `frontend/src/i18n/locales/en.json` and `frontend/src/i18n/locales/zh-CN.json`.
  - Add unit tests for `⌘K` open/toggle/split-view behavior and `useDocumentHistory` dialog guard.
  - Verify: `cd frontend && pnpm typecheck && pnpm test src/i18n/__tests__/catalogues.test.ts src/pages/editor/ src/features/canvas/ src/features/layout/ src/features/inspector/`

- [x] **Task 4: Run full project verification gate and bundle budget check**
  - Run `just verify` and `cd frontend && pnpm build && pnpm check:bundle` inside the worktree and capture full real output.
  - Verify: `just verify && cd frontend && pnpm build && pnpm check:bundle`
