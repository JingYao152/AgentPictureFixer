## Why

The editor's core interaction loop is broken in three places: the Crop and Color Sampler tools are dead buttons with no canvas behavior, the Inspector sliders render a fill bar and thumb that visibly drift apart during dragging, and the undo stack records one entry per 0.01 slider step, so `⌘Z` walks back through dozens of micro-values instead of the user's actual edits.

## What Changes

- **Crop tool becomes functional**: with the Crop tool active, dragging on the canvas draws a crop rectangle. Confirming applies a real crop — the canvas dimensions shrink to the box, every layer is translated into the new origin and clipped to the new bounds — recorded as a single undoable operation. Escape/cancel discards the pending box.
- **Color Sampler becomes functional**: clicking the canvas samples the rendered pixel color, shows a floating swatch with HEX/RGB values, and clicking the value copies it to the clipboard. The sampler does not mutate the document.
- **Slider visuals stay in sync**: the ScrubberSlider fill bar and thumb are driven from the same normalized progress with no divergent CSS transitions, so they remain pixel-aligned at every pointer position during drag.
- **History records complete operations, not micro-steps**: dragging a slider updates a transient preview only; releasing the pointer (or double-click reset) commits exactly one history entry for the final value. Undo/redo returns to the state before the gesture. The same preview/commit split applies to drag-driven document mutations.

## Capabilities

### New Capabilities

<!-- None: all three changes refine existing canvas behavior. -->

### Modified Capabilities

- `canvas-and-webgl`: Crop and Color Sampler tool behavior; ScrubberSlider visual synchronization; revision history granularity for continuous gestures.

## Impact

- `frontend/src/components/ui/ScrubberSlider.tsx` — aligned fill/thumb geometry and commit semantics
- `frontend/src/features/inspector/Inspector.tsx` — preview on change, commit once on release
- `frontend/src/features/canvas/useDocumentHistory.ts` — transient preview layer over the history stack
- `frontend/src/features/canvas/CanvasStage.tsx` — crop overlay and sampler pointer handling
- `frontend/src/features/canvas/RasterLayerNode.tsx` — apply `transform.crop` and canvas clipping
- `frontend/src/pages/editor/StudioEditorPage.tsx` — wire crop/sampler state and commit callbacks
- No backend schema changes: `CropBox` and `Transform2D.crop` already exist in `LayerDocument`.
