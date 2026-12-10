## 1. History Preview Layer

- [x] 1.1 Add `previewDocument` state plus `updatePreview`, `commitPreview`, and `discardPreview` to `useDocumentHistory`, exposing `document = previewDocument ?? history[currentIndex]`; verify `pnpm tsc --noEmit` passes and existing callers are unchanged
- [x] 1.2 Make `pushDocument` update history and `currentIndex` in one transition so `maxHistory` truncation cannot desynchronize them, and have `undo`/`redo` discard an active preview; verify with a small vitest or a temporary `useDocumentHistory` test that undo after commit returns to the pre-gesture document
- [x] 1.3 Expose `previewColor(layerId, adjustments)` in `useDocumentHistory` that routes updates to `updatePreview` while leaving the existing `adjustColor` behavior intact; verify type check and that `StudioEditorPage` still compiles

## 2. Slider Synchronization and Commit Semantics

- [x] 2.1 Remove position-affecting transitions from the ScrubberSlider fill bar and thumb so both are driven only by `normalizedProgress`; verify in the browser that dragging rapidly keeps the fill edge and thumb center aligned on every frame
- [x] 2.2 Wire `Inspector` sliders to preview on `onChange` and commit on `onCommit` (including double-click reset); verify one drag produces exactly one undo step in the editor
- [x] 2.3 Verify pressing undo after a slider drag restores the value from before the drag and the Inspector number/thumb update together

## 3. Crop Tool

- [x] 3.1 Add a `CropOverlay` component inside `CanvasStage` that activates when `activeTool === "crop"`, draws a dimmed mask with a rectangular selection constrained to the artboard, supports redraw/resize, and supports Escape to cancel; verify visually by dragging on the canvas
- [x] 3.2 Extend `cropCanvas` in `useDocumentHistory` to apply the box as one history entry: set `canvas_width/height` and subtract `box.x/box.y` from every layer's `transform.x/y`; reject boxes smaller than 1×1 px or fully outside the artboard; verify undo restores the previous dimensions and offsets
- [x] 3.3 Add canvas-bounds clipping to the content layer in `LayerRenderer` and set content layers to non-listening while crop is active; verify cropped-away content is not drawn outside the artboard and layers cannot be selected during crop
- [x] 3.4 Wire crop confirmation/cancel from `CanvasStage` through `StudioEditorPage`, and verify an applied crop persists after the debounced save and a page refresh

## 4. Color Sampler Tool

- [x] 4.1 Implement click sampling in `CanvasStage` by converting the pointer position to document coordinates and reading the composited stage pixels; verify the sampled value matches the visible color of a known region
- [x] 4.2 Add a floating swatch (HEX + RGB) anchored near the sampled point, with click-to-copy via the Clipboard API and Escape/tool-switch dismissal; verify copying pastes the expected hex string
- [x] 4.3 Confirm sampling mutates neither the document nor the undo stack; verify undo/redo state and the Inspector values are unchanged after several samples

## 5. Verification

- [x] 5.1 Run `pnpm biome check src && pnpm tsc --noEmit` and confirm zero errors
- [x] 5.2 Run the editor in the browser and confirm all acceptance scenarios in `specs/canvas-and-webgl/spec.md` that apply to this change
- [x] 5.3 Confirm `cd backend && uv run pytest` still passes (no backend changes expected) and the saved document round-trips through the existing PATCH endpoint
