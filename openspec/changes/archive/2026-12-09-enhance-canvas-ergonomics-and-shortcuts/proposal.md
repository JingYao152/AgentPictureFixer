## Why

The Studio editor already supports basic Spacebar panning, mouse-wheel zooming, keyboard tool switching, and the `⌘K / Ctrl+K` Command Palette, but three high-frequency ergonomic gaps still separate manual canvas manipulation from Apple Pro (Pixelmator Pro / Figma) feel:
1. **Unreliable Spacebar & wheel edge cases**: `CanvasStage.tsx` currently guards Spacebar only against `HTMLInputElement` / `HTMLTextAreaElement`, missing `contentEditable`, `<select>`, and open modal dialogs (such as Command Palette or Export Modal), and does not clear `isSpacePressed` on `window` `blur` / `visibilitychange`, which can leave the viewport stuck in Hand mode after switching apps. Meanwhile, wheel scaling uses fixed step jumps (`1.05` / `1.15`) that feel abrupt on macOS trackpad pinch gestures and lack `deltaY` clamping.
2. **No Smart Guides during layer drag**: `LayerRenderer.tsx` / `RasterLayerNode.tsx` / `TextLayerNode.tsx` allow free dragging of layers without snapping to the artboard center, artboard edges, or sibling layer edges/centers, making centered titles, logos, and multi-layer layouts tedious to align precisely.
3. **No discoverable Keyboard Shortcuts Cheatsheet**: Studio shortcuts (`V`, `H`, `C`, `T`, `I`, `B`, `[` / `]`, `⌘0`/`⌘1`/`⌘+`/`⌘-`, `\`, `⌘Z`/`⇧⌘Z`, `⌘K`, Arrow nudging, Spacebar pan) live only in code (`useStudioShortcuts.ts`, `useDocumentHistory.ts`, `CanvasStage.tsx`), with no `?` overlay to let users discover them on demand.

## What Changes

- **Harden Spacebar pan & smooth cursor-centered wheel/pinch zoom** in `CanvasStage.tsx`:
  - Guard Spacebar against all editable targets (`input`, `textarea`, `select`, `contentEditable`) and open modal dialogs (`dialog[open]`, `[role="dialog"]`), and always reset `isSpacePressed` on `window` `blur` and `document` `visibilitychange` (hidden).
  - Smooth cursor-centered zoom with bounded exponential scaling for trackpad pinch (`ctrlKey` + `deltaY`) and mouse wheel while preserving exact cursor-anchor math (`[MIN_ZOOM, MAX_ZOOM]`) and ignoring wheel events when a modal dialog is open.
- **Add Smart Guides (alignment snapping + visual guide lines)** in `frontend/src/features/canvas/`:
  - Introduce a pure geometry helper (`smartGuides.ts`) that computes horizontal and vertical snap targets against artboard bounds/center and visible sibling layers within a zoom-compensated screen threshold (`6px / zoom`), returning snapped `(x, y)` coordinates and guide line segments.
  - Integrate live snapping during Konva layer drag (`onDragMove` / `onDragEnd`) with `Alt` / `Option` hold to temporarily bypass snapping, rendering crisp 1px-screen-width accent guide lines (`SmartGuidesOverlay`) while dragging and clearing them immediately on drag end or cancel.
  - Keep snapping strictly transient during drag so `useDocumentHistory` still records exactly one history entry on drag end (zero history churn).
- **Add `?` Keyboard Shortcuts Cheatsheet Modal** (`ShortcutCheatsheetModal.tsx`):
  - Open/close with `?` (outside text inputs/modals and respecting IME `isComposing` / `keyCode === 229`), via a new `help-shortcuts` command in `useStudioCommands.tsx` (`⌘K` Command Palette), and via a subtle keyboard-shortcuts trigger in `BottomBar` (or `TopNav`).
  - Render categorized, platform-aware (`⌘` on macOS vs `Ctrl` on Windows/Linux) shortcuts in Apple HIG frosted glass styling (`GlassIsland` / semantic tokens + `APPLE_SPRING`), with full `en` and `zh-CN` i18n coverage, `Escape` / backdrop dismissal, and focus restoration.

## Capabilities

### Modified Capabilities
- `canvas-and-webgl`: Harden Spacebar pan input/blur guards, smooth cursor-centered zoom scaling, and add Smart Guides alignment snapping with `Alt` bypass during layer drag.
- `studio-layout`: Add the `?` Keyboard Shortcuts Cheatsheet modal and integrate it with `⌘K` Command Palette and BottomBar/TopNav discovery.

## Impact

- **Pure frontend change**: Zero backend API, schema, or database modifications; zero new npm dependencies.
- **Bundle budget**: Lightweight pure TS geometry + small React modal; stays well within `pnpm check:bundle` limits (Entry JS ≤ 250 KB gzip, Total Initial JS ≤ 420 KB gzip, Entry CSS ≤ 25 KB gzip).
- **Files touched**: `CanvasStage.tsx`, `LayerRenderer.tsx`, `RasterLayerNode.tsx`, `TextLayerNode.tsx`, new `smartGuides.ts` & `SmartGuidesOverlay.tsx`, new `ShortcutCheatsheetModal.tsx`, `useStudioShortcuts.ts`, `useStudioCommands.tsx`, `StudioEditorPage.tsx`, `BottomBar.tsx`, `en.json`, `zh-CN.json`, plus unit/component tests.
