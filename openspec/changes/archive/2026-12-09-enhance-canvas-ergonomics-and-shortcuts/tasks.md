## 1. Spacebar Pan & Smooth Wheel Zoom Hardening

- [x] 1.1 Update `CanvasStage.tsx` Spacebar listener to guard against `input`, `textarea`, `select`, `contentEditable`, IME (`isComposing` / `keyCode === 229`), and open modal dialogs (`dialog[open]`, `[role="dialog"]`), and reset `isSpacePressed` on `window` `blur` and `document` `visibilitychange`.
- [x] 1.2 Refine `CanvasStage.tsx` `handleWheel` to ignore wheel zoom when a modal dialog is open or `deltaY === 0`, and use clamped exponential zoom scaling (`Math.exp(-clampedDeltaY * factor)`) anchored at the cursor within `[MIN_ZOOM, MAX_ZOOM]`.
- [x] 1.3 Add unit tests in `frontend/src/features/canvas/__tests__/CanvasStage.test.tsx` covering Spacebar modal/editable guards, `window` `blur` reset, and smooth cursor-anchored wheel zoom clamping.

## 2. Smart Guides Alignment Snapping

- [x] 2.1 Create `frontend/src/features/canvas/smartGuides.ts` implementing pure snap-delta (`{ dx, dy, guides }`) computation against artboard bounds/center and visible sibling layers with zoom-compensated threshold (`6px / zoom`).
- [x] 2.2 Create `frontend/src/features/canvas/SmartGuidesOverlay.tsx` rendering non-interactive (`listening={false}`) 1px-screen-width Konva guide lines using `themeColors.selection` from `useThemeColors.ts`.
- [x] 2.3 Maintain a `nodeRefsMap` in `LayerRenderer.tsx`, add `onDragMove` / `onDragEndCleanup` support to `RasterLayerNode.tsx` and `TextLayerNode.tsx`, and wire live drag snapping (`Alt` bypass) and cleanup while preserving single-entry history commits.
- [x] 2.4 Add unit tests in `frontend/src/features/canvas/__tests__/smartGuides.test.ts` covering artboard center/edge snapping, sibling layer snapping, zoom-compensated threshold, `Alt` bypass, rotated bounds delta, and hidden-layer exclusion.

## 3. Keyboard Shortcuts Cheatsheet (`?`) & Discovery

- [x] 3.1 Create `frontend/src/features/command-palette/shortcutCatalog.ts` defining platform-aware shortcut groups and i18n keys.
- [x] 3.2 Create `frontend/src/features/command-palette/ShortcutCheatsheetModal.tsx` with Apple HIG glass styling (`GlassIsland`, `APPLE_SPRING`), `role="dialog"`, `aria-modal="true"`, `Escape`/`?`/backdrop dismissal, and `isConnected`-guarded focus restoration.
- [x] 3.3 Wire `?` shortcut in `useStudioShortcuts.ts`, mutual exclusion with `StudioCommandPalette` in `StudioEditorPage.tsx`, `help-shortcuts` command in `useStudioCommands.tsx`, and a responsive `?` trigger button (`hidden sm:inline-flex`) in `BottomBar.tsx`.
- [x] 3.4 Add `en.json` and `zh-CN.json` translations for all shortcut categories, descriptions, and modal labels.
- [x] 3.5 Add unit tests for `ShortcutCheatsheetModal` and `?` shortcut guarding (editable targets, IME, mutual exclusion with `⌘K`).

## 4. Verification

- [x] 4.1 Run `cd frontend && npx @biomejs/biome check src && pnpm typecheck && npx vitest run --pool=vmThreads --maxWorkers=2`.
- [x] 4.2 Run `cd frontend && npx vite build && pnpm check:bundle` and verify all bundle budgets pass.
