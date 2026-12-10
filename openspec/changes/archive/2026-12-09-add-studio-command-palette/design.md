# Design: Studio ⌘K Command Palette (`add-studio-command-palette`)

## Architecture & State Boundaries

Following `CONSTITUTION.md`:
- **Server State (TanStack Query)**: Extract a shared `useStylePresets()` hook (`frontend/src/features/style-presets/useStylePresets.ts`) encapsulating `queryKey: ["style-presets"]`, `listStylePresetsApiStylePresetsGet`, `retry: 1`, and `staleTime: 300_000`. Both `Inspector.tsx` and `useStudioCommands.ts` call `useStylePresets()` so preset lists stay reactive even when `Inspector` is unmounted (e.g. during Split Compare) and never drift in query config.
- **Transient Viewport State (Zustand)**: Palette open/closed state stays local to `StudioEditor` (`useState<boolean>`), while tool/zoom/split actions mutate `useViewportStore` and theme/language actions mutate `usePreferencesStore`.
- **Zero New Dependencies**: Implement the palette using existing React 19, TypeScript, Tailwind v4, `lucide-react`, `motion/react` (`AnimatePresence`, `motion`, `useReducedMotion`, and `APPLE_SPRING` from `GlassIsland.tsx`), and semantic CSS variables (`--color-glass-elevated`, `--color-surface-subtle`, `--color-border`, `--color-accent-blue`, `--color-text-primary`, `--color-text-secondary`). Preserves `pnpm check:bundle` initial JS budget (≤ 250 KB gzip entry / ≤ 420 KB total).

## Component & Module Layout

1. **`frontend/src/features/style-presets/useStylePresets.ts`**
   - Shared TanStack Query hook returning `UseQueryResult<StylePresetCatalogResponse>`.
   - Reused by `Inspector.tsx` (replacing its inline `useQuery`) and `useStudioCommands.ts`.

2. **`frontend/src/features/command-palette/commandTypes.ts`**
   - Pure types (`CommandGroupId`, `StudioCommandItem`), platform shortcut helper `formatShortcut(shortcut, isMac)` (mapping `⌘` / `⇧` to `Ctrl+` / `Shift+` on non-macOS platforms), and pure search/filter utility `filterCommands(items, query)` supporting case-insensitive multi-token matching across `label`, `description`, `keywords` (bilingual EN + ZH), and `groupLabel`.

3. **`frontend/src/features/command-palette/StudioCommandPalette.tsx`**
   - Renders inside `<AnimatePresence>` when `isOpen` is `true` (`z-50`, backdrop blur overlay centered at `pt-[14vh]`, `APPLE_SPRING` transition or instant fade when `useReducedMotion()` is true).
   - Auto-focuses the search `<input>` on open; resets query and active index on open/close.
   - **Focus Restoration Policy**:
     - Capture `document.activeElement` before opening.
     - Restore focus to `previousActiveElement` **only on explicit cancel-close** (`Escape`, backdrop click, or `⌘K / Ctrl+K` toggle-close inside the dialog).
     - Do **not** restore focus on **command-execution close** (`Enter` or option click) or **parent-controlled auto-close** (`isExportModalOpen`, `revisionConflict`, `editingLayerId`) so target modals/inputs keep focus uninterrupted.
   - **Keyboard & Focus Handling inside Dialog**:
     - `event.isComposing`: guard `Enter`, `Escape`, and `⌘K / Ctrl+K` so CJK IME composition never executes or closes prematurely.
     - `(metaKey || ctrlKey) && !altKey && !shiftKey && key.toLowerCase() === "k"`: `event.preventDefault()`, `event.stopPropagation()`, cancel-close palette.
     - `ArrowDown` / `ArrowUp`: move highlighted option across visible enabled items with wrap-around, calling `scrollIntoView({ block: "nearest" })`.
     - `Home` / `End`: jump to first / last enabled visible item.
     - `Tab` / `Shift+Tab`: trap focus inside the `aria-modal="true"` dialog (keep focus on search input / interactive controls within the dialog).
     - `Enter`: execute highlighted enabled command and close palette (without stealing focus back).
     - `Escape`: cancel-close palette and restore prior focus.
     - Empty search results: render empty-state message and set `aria-activedescendant={undefined}`.

4. **`frontend/src/pages/editor/hooks/useStudioCommands.ts`**
   - Builds the memoized `StudioCommandItem[]` list from `StudioEditor` callbacks, `activeLayer`, `history`, `splitCompare`, `agentSession`, `usePreferencesStore`, `useViewportStore`, and `useStylePresets()`.
   - Every command attaches bilingual `keywords` (both EN and ZH-CN terms) so searching `"export"` or `"导出"` works regardless of active UI language.
   - **Strict Availability / Disabled Rules**:
     - When `isEditingPaused === true` (Split Compare view), **only** `View & Compare` (zoom controls, exit Split Compare) and `Preferences` (theme, language) commands remain enabled. All `Tools`, `Edit & Panels`, `Style Presets`, and `AI Agent` commands are disabled because `<Toolbox />`, `<Inspector />`, and `<AgentBar />` are unmounted.
     - Undo / Redo: enabled only when `!isEditingPaused && history.canUndo` / `!isEditingPaused && history.canRedo`.
     - Split Compare: enabled when `isSplitView || splitCompare.canOpenSplit` (always allowing exit when already in Split View).
     - Style Presets: enabled only when `!isEditingPaused && Boolean(activeLayer?.id) && activeLayer?.kind === "raster" && activeLayer?.locked !== true`; execution callback repeats this guard defensively before calling `onPreviewAdjustments({ ...preset.adjustments })` + `onCommitAdjustments()` (verified safe in `useDocumentHistory.ts` via synchronous `previewRef.current`). Omit the Style Presets group header when `presets` is empty or loading.
     - Reset Active Layer Color Adjustments: enabled only when `!isEditingPaused && Boolean(activeLayer?.id) && activeLayer?.kind === "raster" && activeLayer?.locked !== true` AND `hasNonDefaultAdjustments(activeLayer.adjustments)` (shared helper comparing against default zero values) is `true`, avoiding no-op history commits.

5. **Inspector Tab & `AgentBar` Focus Helpers**
   - Expose `requestInspectorTab(tab: InspectorTab)` from `useEditorSelection.ts` (reusing its existing `inspectorTabRequest` + `handoffSeqRef` state).
   - Add an optional `focusRequestSeq?: number` prop to `AgentBar.tsx` (plumbed through `StudioBottomDock.tsx` from `StudioEditorPage.tsx`): in `AgentBar.tsx`, guard `if (focusRequestSeq > 0)` inside `useEffect` and call `requestAnimationFrame(() => promptInputRef.current?.focus())` after `agentSession.handleDrawerExpandedChange(true)` expands the drawer.

6. **Shortcut Wiring & Dialog Guards**
   - **`useStudioShortcuts.ts`**:
     - Split `disabled` (canvas tool/transform/delete/zoom/compare shortcuts: `isEditingPaused || isCommandPaletteOpen || Boolean(textEditing.editingLayerId) || docActions.isExportModalOpen || history.revisionConflict !== null`) from `commandPaletteDisabled` (`isCommandPaletteOpen || Boolean(textEditing.editingLayerId) || docActions.isExportModalOpen || history.revisionConflict !== null`).
     - Register a dedicated `keydown` listener (guarded by `commandPaletteDisabled`, `!event.defaultPrevented`, `!event.isComposing`, and `!isTextInputTarget(event.target)` where non-text inputs like `range`/`checkbox`/`radio`/`button`/`color` are allowed) for `(metaKey || ctrlKey) && !altKey && !shiftKey && key.toLowerCase() === "k"` calling `onToggleCommandPalette?.()`.
     - Because `isCommandPaletteOpen` disables the global listener and `StudioCommandPalette` calls `stopPropagation()` on `⌘K`, closed→open is handled globally and open→closed is handled exclusively inside the dialog with zero double-toggle race.
   - **`StudioEditorPage.tsx`**:
     - Auto-close the Command Palette in a `useEffect` whenever `docActions.isExportModalOpen || history.revisionConflict !== null || Boolean(textEditing.editingLayerId)` becomes `true`, preventing stacked modal collisions.
   - **`useDocumentHistory.ts`**:
     - Guard the `⌘Z / ⇧⌘Z / Ctrl+Y` `keydown` listener with `event.isComposing`, `target instanceof Element` check, `(target instanceof HTMLElement && target.isContentEditable)`, and `target.closest('[contenteditable="true"], [role="dialog"], dialog')` so undo/redo never leaks through open modals or non-Element event targets.
   - **`TopNav.tsx`**:
     - Add an optional `onOpenCommandPalette?: () => void` prop. Render a compact `type="button"` icon button (`Search` icon + `<kbd className="hidden md:inline">...</kbd>` using shared `isMacPlatform()` / `formatShortcut` from `commandTypes.ts`) with localized `aria-label` and `title`, degrading to icon-only on narrow viewports to prevent `whitespace-nowrap` capsule overflow.

## Accessibility Summary

- Dialog: `role="dialog"`, `aria-modal="true"`, `aria-label`.
- Search input: `role="combobox"`, `aria-expanded="true"`, `aria-controls`, `aria-autocomplete="list"`, `aria-activedescendant` (omitted/`undefined` when no enabled match exists).
- Command list: `role="listbox"`, grouped sections with `role="group"` and `aria-labelledby`; each row `role="option"`, `aria-selected`, `aria-disabled`.
