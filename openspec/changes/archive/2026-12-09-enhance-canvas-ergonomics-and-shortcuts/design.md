## Context

`CanvasStage.tsx` owns viewport Spacebar pan and wheel zoom; `LayerRenderer.tsx`, `RasterLayerNode.tsx`, and `TextLayerNode.tsx` own Konva layer rendering and drag callbacks; `useStudioShortcuts.ts` owns studio keyboard shortcuts; and `StudioCommandPalette.tsx` / `useStudioCommands.tsx` own `⌘K` command discovery. All changes must preserve `CONSTITUTION.md` boundaries: Zustand for transient viewport state, zero new npm dependencies, Apple HIG semantic CSS tokens, and single-entry history commits on drag end.

## Decisions

### 1. Spacebar & Wheel Ergonomics (`CanvasStage.tsx`)
- **Shared editable/modal guard**: Reuse the same guard discipline as `useStudioShortcuts.ts` — ignore Spacebar `keydown` when `event.defaultPrevented`, `event.isComposing`, `event.keyCode === 229`, target is editable (`HTMLInputElement`, `HTMLTextAreaElement`, `HTMLSelectElement`, `isContentEditable`), or any modal dialog (`dialog[open]`, `[role="dialog"]`) is open.
- **Stuck-key prevention**: Attach `window` `blur` and `document` `visibilitychange` (when `document.hidden`) listeners to immediately call `setIsSpacePressed(false)`.
- **Smooth cursor-centered wheel/pinch zoom**:
  - Ignore wheel events if a modal dialog (`dialog[open][aria-modal="true"]`, `[role="dialog"][aria-modal="true"]`) is open or if `deltaY === 0`.
  - Compute smooth bounded scale factor: clamp `deltaY` to `[-120, 120]` and apply `Math.exp(-clampedDeltaY * (e.evt.ctrlKey ? 0.008 : 0.0022))` (preserving exact cursor-anchor pan projection and clamping to `[MIN_ZOOM, MAX_ZOOM]`).

### 2. Smart Guides Geometry & Konva Integration (`smartGuides.ts` + `LayerRenderer.tsx`)
- **Pure geometry module (`frontend/src/features/canvas/smartGuides.ts`)**:
  - Input: `draggedBounds: { x, y, width, height }`, `canvasWidth`, `canvasHeight`, `siblingBounds: Array<{ id, x, y, width, height }>`, `zoom`, `thresholdPx = 6`.
  - Collect X snap targets (left `0`, center `canvasWidth / 2`, right `canvasWidth`, plus each visible sibling's left, centerX, right) and Y snap targets (top `0`, center `canvasHeight / 2`, bottom `canvasHeight`, plus each sibling's top, centerY, bottom).
  - Effective threshold in canvas units = `thresholdPx / Math.max(zoom, 0.1)`.
  - Return `{ dx, dy, guides: SnapGuideLine[] }` (delta shifts to apply to `node.x()` / `node.y()`) so axis-aligned bounding boxes from `node.getClientRect({ relativeTo: node.getLayer() })` snap cleanly even on rotated or flipped layers without origin-offset jumps.
- **Node ref registry & drag lifecycle (`LayerRenderer.tsx`, `RasterLayerNode.tsx`, `TextLayerNode.tsx`)**:
  - Maintain a `nodeRefsMap = useRef<Map<string, Konva.Node>>(new Map())` in `LayerRenderer.tsx` populated via callback refs for every rendered layer node (cleaning up on unmount), so `onDragMove` can read visible sibling bounding boxes directly from Konva nodes without re-computing text metrics.
  - Add optional `onDragMove?: (e: Konva.KonvaEventObject<DragEvent>) => void` and `onDragEndCleanup?: () => void` props to `RasterLayerNode` and `TextLayerNode`.
  - During `onDragMove`, if `!e.evt.altKey` and `!isSpacePressed`, compute snap deltas, shift `node.x(node.x() + dx)` and `node.y(node.y() + dy)`, and update `activeGuides` state. If `e.evt.altKey` is held, skip snapping and clear `activeGuides`.
  - On `onDragEnd` (or when `interactive` becomes `false`), clear `activeGuides` and commit the final snapped `(x, y)` once through `onTransformChange` — preserving single-entry undo history.
- **Rendering (`SmartGuidesOverlay.tsx`)**:
  - Render Konva `<Line>` primitives inside `LayerRenderer` (`listening={false}`) with `strokeWidth={1 / zoom}`, `dash={[4 / zoom, 3 / zoom]}`, and `themeColors.selection` (from `useThemeColors.ts`, which provides `#0A84FF` in dark mode and `#0071E3` in light mode).

### 3. Keyboard Shortcuts Cheatsheet (`ShortcutCheatsheetModal.tsx`)
- **Single source of truth**: Define `STUDIO_SHORTCUT_GROUPS` in `frontend/src/features/command-palette/shortcutCatalog.ts` (categories: Tools, Viewport & Zoom, Canvas & Layers, History & Compare, AI & Commands) using i18n keys and `formatShortcut` / `isMacPlatform` from `commandTypes.ts`.
- **Trigger & mutual exclusion**:
  - `?` (`event.key === "?"` with `!event.metaKey && !event.ctrlKey && !event.altKey`, guarded by `isEditableTarget` and IME checks) toggles `isShortcutsModalOpen` in `StudioEditorPage.tsx`.
  - Opening the Shortcuts Cheatsheet closes `StudioCommandPalette` if open, and opening `⌘K` closes the Shortcuts Cheatsheet if open.
  - Add a `help-shortcuts` command in `useStudioCommands.tsx` (category `view`, shortcut `?`) and a compact `?` icon button in `BottomBar.tsx` (`hidden sm:inline-flex` so mobile `< 640px` BottomBar stays compact while still reachable via `⌘K`).
- **Accessibility**: `role="dialog"`, `aria-modal="true"`, `aria-labelledby`, `Escape` / `?` / backdrop dismissal, and focus restoration inside `rAF` with `isConnected` guard. `useDocumentHistory.ts` automatically blocks `⌘Z` while `[role="dialog"][aria-modal="true"]` is mounted.

## Risks / Trade-offs

- **Rotated/flipped layer drag math**: Computing `{ dx, dy }` against `node.getClientRect({ relativeTo: node.getLayer() })` and shifting `node.x()` / `node.y()` by `(dx, dy)` avoids origin-offset jumps on rotated or flipped nodes.
- **Non-interactive modes**: Smart Guides must be disabled when `interactive={false}` (Split Compare / Hold-to-Compare) and must skip hidden layers (`layer.visible === false`).
