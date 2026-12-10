## Context

See `proposal.md - Why`. Current constraints that shape the approach:

- `LayerDocument` already carries `Transform2D.crop` and `CropBox`, and the export compositor already applies `transform.x/y/scale` when building the final image. Canvas dimensions alone define the export bounds.
- The Konva `Stage` applies `zoom`/`pan`; document coordinates are the canvas plane at `(0,0)`–`(canvas_width, canvas_height)`.
- `useDocumentHistory` currently pushes one entry per mutation call. `ScrubberSlider` already exposes an `onCommit` callback that the Inspector never passes.
- `RasterLayerNode` renders the full asset and ignores `transform.crop`; `LayerRenderer` renders content without clipping to canvas bounds.
- The color sliders render with independent CSS transitions (`transition-all` on the fill, `transition-transform` on the thumb), which cause the observed drift.

## Goals / Non-Goals

**Goals:**

- Make Crop and Color Sampler real, discoverable tools with immediate visual feedback.
- Make every arrow/pointer-driven edit follow a preview → commit lifecycle so history matches user intent.
- Keep all three fixes client-side; no schema or API changes.

**Non-Goals:**

- Crop aspect-ratio presets, rotation during crop, or non-rectangular crops.
- Sampler history/palette management or setting sampled colors into layers.
- Reworking the WebGL shader or export pipeline.
- Rewriting the history stack into a command pattern or adding persistence of undo history across reloads.

## Decisions

### 1. Preview layer over the history stack

`useDocumentHistory` gains a `previewDocument: LayerDocument | null`. The exposed `document` becomes `previewDocument ?? history[currentIndex]`, so all existing consumers (canvas, Inspector, persistence) keep working unchanged.

- `updatePreview(updater)` — derives from the current display document, never touches `history`/`currentIndex`.
- `commitPreview()` — if a preview exists, push it once (truncating the redo branch) and clear it.
- `discardPreview()` — clears without recording (used by Escape/cancel).

Alternatives considered: debouncing `pushDocument` (still records intermediate values if the user pauses mid-drag) and snapshotting on `pointerdown` then replacing the tail (more state and easy to corrupt with multiple sliders). The preview layer is the smallest change that satisfies "one entry per gesture."

`pushDocument`, `history`, and `currentIndex` are updated in a single `setHistory`/index transition to avoid the existing off-by-one when `maxHistory` shifts the array. `undo`/`redo` discard any active preview first.

### 2. Slider drives preview, commits on release

`Inspector` passes `onChange` → preview update (already routed through `adjustColor`) and `onCommit` → commit. To keep `adjustColor` usable for discrete edits, the history hook exposes both `previewColor`/`commitPreview` and the existing `adjustColor`. `ScrubberSlider` keeps its current emit points: `onChange` on pointer move, `onCommit` on pointer up and on double-click reset.

### 3. Slider geometry from one progress value

Both the fill bar and the thumb are positioned from `normalizedProgress` with inline `left`/`width`. Remove the position-affecting CSS transitions (`transition-all`, `transition-transform` that applies to `left`); keep only the thumb's scale feedback. This makes both elements render at the same coordinate on every frame and removes the 75 ms catch-up lag.

### 4. Crop as a canvas-level operation with clipping

- A dedicated `CropOverlay` renders inside the Konva stage while `activeTool === "crop"`: a dimmed mask with a clear rectangle and corner handles, constrained to the artboard.
- Confirmation calls `cropCanvas(box)` which, in one history entry, sets `canvas_width/height` to the box size and subtracts `box.x/box.y` from every layer's `transform.x/y`. Layers keep their own content; the newly smaller canvas defines the visible region.
- `LayerRenderer` adds `clip={{ x: 0, y: 0, width: canvasWidth, height: canvasHeight }}` to the content layer so translated-out content is not drawn outside the artboard.
- The existing `transform.crop` field is intentionally left untouched: the export compositor already clips to canvas bounds and applies `x/y` offsets, so canvas resize + translation is sufficient and keeps frontend/backend consistent. Writing a per-layer crop box would also require export support that does not exist.
- Escape clears the pending rectangle without mutating the document; boxes smaller than 1×1 px or entirely outside the artboard are rejected.

### 5. Sampler reads the composited stage

The sampler uses `stage.toCanvas({ pixelRatio: 1 })` and `getImageData` at the pointer position after converting screen → stage → document coordinates. This samples exactly what the user sees, including WebGL color output, without duplicating pipeline logic. The result is displayed in a floating `GlassIsland` swatch (HEX + RGB) anchored to the click point; clicking the value writes it via `navigator.clipboard.writeText`. The sampler never mutates the document, so no history or persistence interaction exists.

### 6. Tool activation semantics

Crop and sampler set `activeTool` as today. While crop or sampler is active, content layers render with `listening={false}` so clicks do not select or drag layers; `LayerTransformer` already hides for non-select tools. Switching tools or pressing Escape clears any pending overlay state.

## Risks / Trade-offs

- **Preview divergence on concurrent gestures** (two sliders dragged simultaneously) → preview is keyed by document mutation, not by slider; commits are idempotent and only the final document matters.
- **Persisting mid-drag** → the existing 500 ms debounce may persist a preview value if the user pauses; this is a snapshot, not a history entry, and the next commit corrects it. Acceptable; no API change.
- **Konva `toCanvas` cost** on large stages → sampling happens only on click, not on pointer move; one full-stage raster copy per click is acceptable.
- **Crop with rotated layers** → translating `x/y` is correct in the parent coordinate system; rotation is applied about the layer origin, so the visual result stays consistent. Rotated content may extend beyond the new canvas and is clipped, matching export behavior.
- **Clip hides selection handles** → the transformer lives in the same content layer; clipping applies to the layer group, and handles near the edge may be clipped. Mitigation: place the transformer in a separate unclipped layer if this is observed during verification.
