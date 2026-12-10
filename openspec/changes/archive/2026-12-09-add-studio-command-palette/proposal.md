# Change Proposal: Studio ⌘K Command Palette (`add-studio-command-palette`)

## Why

The AI Photo Studio editor now hosts a rich set of tools, viewport controls, inspector panels (Adjustments, Layers, AI Tools, History/Version Tree), style presets, export workflows, and Agent execution modes (`auto` / `react` / `plan`), yet `useStudioShortcuts.ts` only exposes basic single-key tool switches (`V/H/C/T/I/B`), zoom shortcuts (`⌘0/1/+/-`), and hold-to-compare (`\`). Power users must hunt across multiple floating islands and tabs to trigger common actions.

Adding a lightweight, Apple HIG-styled `⌘K / Ctrl+K` Command Palette provides a single keyboard-first command hub across the editor without adding external dependencies or altering backend contracts.

## What Changes

1. **Global `⌘K / Ctrl+K` Trigger, Toggle & Shortcut Guards (`studio-layout`)**
   - Extend `useStudioShortcuts.ts` with `onToggleCommandPalette` and a dedicated `commandPaletteDisabled` guard separate from canvas `disabled`:
     - Canvas shortcuts remain disabled during `isEditingPaused` (Split Compare) and while the Command Palette is open.
     - `⌘K / Ctrl+K` (`!altKey && !shiftKey && !isComposing`) remains available in Split Compare (`isEditingPaused === true`) so View & Preferences commands stay reachable, while still blocked during blocking modals (`ExportModal`, `VersionConflictModal`), active text-layer editing, or editable inputs.
     - When the palette is open, its own `onKeyDown` handler intercepts `⌘K / Ctrl+K` to toggle-close cleanly.
   - Harden `useDocumentHistory.ts` (`⌘Z / ⇧⌘Z / Ctrl+Y` listener) with `[role="dialog"], dialog, [contenteditable="true"]` and `event.isComposing` guards so undo/redo never leaks to the canvas while a modal dialog is open.
   - Add a compact, responsive `onOpenCommandPalette` trigger button in `TopNav.tsx` (icon-only on narrow viewports; icon + platform shortcut hint `⌘K` / `Ctrl+K` at `md:` and wider) without breaking the centered floating capsule layout.
2. **Apple HIG Command Palette Component (`frontend/src/features/command-palette/`)**
   - Build a zero-dependency, accessible `StudioCommandPalette` (`role="dialog"`, `aria-modal="true"`, `role="combobox"` input + `role="listbox"` / `role="option"` list) styled with existing Apple HIG glass surface tokens (`var(--color-glass-elevated)`, `var(--color-border)`, `var(--color-accent-blue)`) and `motion/react` `APPLE_SPRING` transitions (respecting `prefers-reduced-motion`).
   - Support instant bilingual (`zh-CN` / `en`) cross-language search (every command carries localized label plus bilingual keywords), full keyboard navigation (`ArrowDown` / `ArrowUp` with wrap-around, `Home` / `End`, `scrollIntoView({ block: "nearest" })`, `Tab` / `Shift+Tab` focus trap, `Enter` to execute, `Escape` / backdrop click / `⌘K` to cancel-close), and platform-aware shortcut badges (`⌘` on macOS, `Ctrl+` on Windows/Linux).
   - Group editor commands cleanly across:
     - **Tools**: Select (`V`), Hand (`H`), Crop (`C`), Text (`T`), Eyedropper (`I`), Brush (`B`).
     - **View & Compare**: Zoom to Fit (`⌘0`), Zoom 100% (`⌘1`), Zoom In (`⌘+`), Zoom Out (`⌘-`), Toggle Split Compare.
     - **Edit & Panels**: Undo (`⌘Z`), Redo (`⇧⌘Z`), Open Export Modal, Open Inspector tabs (Adjustments, Layers, AI Tools, Version History), Reset Active Layer Color Adjustments (disabled when the active raster layer has no non-default adjustments or is locked/unavailable).
     - **Style Presets**: Dynamically subscribe to the shared TanStack Query `useStylePresets()` hook (`["style-presets"]`) shared with `Inspector.tsx`, applying the selected preset as a single committed color edit (`onPreviewAdjustments` + `onCommitAdjustments`) when an unlocked raster layer is active.
     - **AI Agent**: Switch Agent execution mode (`Auto` / `ReAct` / `Plan`) and expand + focus the `AgentBar` conversation composer.
     - **Preferences**: Toggle Light/Dark theme and switch UI language (`中文` / `English`).
3. **Localization & Verification (`localization`, `ci-pipeline`)**
   - Add complete EN / ZH-CN translations in `frontend/src/i18n/locales/en.json` and `zh-CN.json` (passing `catalogues.test.ts`).
   - Add unit tests for command filtering, keyboard navigation, shortcut/dialog guards, and `StudioEditorPage` integration while staying well within `pnpm check:bundle` budgets.

## Contract Alignment

- **Viewport Tool Contract**: The 6 tool commands map 1-to-1 to `CanvasTool` (`"select" | "hand" | "crop" | "text" | "eyedropper" | "brush"`) in `useViewportStore.ts` and do not introduce new tool IDs or alter backend `ToolSpec` definitions.
- **LayerDocument & Style Preset Contract**:
  - Applying a style preset from the Command Palette uses the exact same `StylePresetCatalogResponse` payload (`["style-presets"]`) and mutation path (`onPreviewAdjustments({ ...preset.adjustments })` + `onCommitAdjustments()`) as `Inspector.tsx`, preserving unlisted `ColorAdjustments` fields and the layer's original `asset_id` as a single undoable history commit.
  - Resetting active layer color adjustments delegates to `onResetAdjustments()` (existing `history.resetColor`) and is disabled when the target layer is absent, locked, non-raster, or already at default zero adjustments, guaranteeing no spurious no-op revisions.
  - No backend Pydantic schemas, REST endpoints, or `LayerDocument` JSONB fields are modified.

## Capabilities

### Modified Capabilities
- `studio-layout`: Add `⌘K / Ctrl+K` Studio Command Palette overlay, split-guard shortcut wiring, `useDocumentHistory` dialog guard, `AgentBar` focus trigger, and responsive `TopNav` trigger.
- `style-presets` (alignment): Reuse shared `useStylePresets()` query and enforce existing disabled/no-revision eligibility rules in the Command Palette entry point.

## Impact

- **Backend / API Contract**: None (pure frontend feature).
- **Frontend**:
  - New: `frontend/src/features/command-palette/` (`commandTypes.ts`, `StudioCommandPalette.tsx`, `__tests__/`), `frontend/src/features/style-presets/useStylePresets.ts`, `frontend/src/pages/editor/hooks/useStudioCommands.ts`.
  - Modified: `frontend/src/pages/editor/useStudioShortcuts.ts`, `frontend/src/pages/editor/StudioEditorPage.tsx`, `frontend/src/pages/editor/hooks/useEditorSelection.ts`, `frontend/src/pages/editor/components/StudioBottomDock.tsx`, `frontend/src/features/agent-bar/AgentBar.tsx`, `frontend/src/features/canvas/useDocumentHistory.ts`, `frontend/src/features/inspector/Inspector.tsx`, `frontend/src/features/layout/TopNav.tsx`, `frontend/src/i18n/locales/{en,zh-CN}.json`.
