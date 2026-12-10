## MODIFIED Requirements

### Requirement: Bounded WebGL Rendering Resources

The editor SHALL keep the number of live WebGL2 contexts independent of the raster layer count and MUST NOT exceed 8 live contexts. Rendering a layer whose source image has not changed MUST NOT re-upload the source texture; adjustment changes SHALL update shader uniforms against the existing texture. `WebGLColorPipeline` SHALL replace its `WeakMap` cache with a bounded LRU `Map` capped at `256MB` (`width * height * 4`) and `16` textures, calling `gl.deleteTexture()` on eviction and in `evictTexture(source)`. `initGL()` MUST call `gl.deleteShader()` after `gl.linkProgram()`, and `destroy()` MUST delete all cached textures, `vao`, `vbo`, and `program`. `WebGLColorPipeline` SHALL expose `onRestored(listener: () => void): () => void` invoked after `webglcontextrestored` re-initializes GL; `RasterLayerNode` SHALL subscribe to `onRestored` to re-render after context recovery, and on unmount MUST zero `layerCanvasRef.current` (`width = 0; height = 0`) and call `pipeline.evictTexture()`. The composited mask result for a layer SHALL be reusable until either the mask or the layer's adjustments change, and `applyMaskedCompositeCached` (`layerCompositing.ts`) SHALL reuse its cached destination `HTMLCanvasElement` in place when inputs change instead of allocating a new Canvas.

#### Scenario: Many raster layers still render
- **WHEN** a document contains 20 or more visible raster layers
- **THEN** every layer MUST remain renderable while the editor keeps at most 8 live WebGL2 contexts

#### Scenario: Slider drag reuses the uploaded texture
- **WHEN** the user drags a color adjustment slider on a loaded raster layer from first render through release
- **THEN** the source texture MUST be uploaded once and subsequent frames MUST change only uniforms

#### Scenario: Mask compositing is reused
- **WHEN** a layer has a bound mask and only unrelated layers change
- **THEN** the masked composite MUST NOT be rebuilt for that layer

#### Scenario: Exceeding texture count or VRAM budget evicts LRU textures and calls gl.deleteTexture
- **WHEN** more than 16 distinct raster textures (or textures totaling more than 256MB) are uploaded through `WebGLColorPipeline`
- **THEN** the least-recently-used texture entries MUST be evicted and `gl.deleteTexture` MUST be called for every evicted texture

#### Scenario: Shaders are deleted immediately after program linking
- **WHEN** `WebGLColorPipeline` links its shader program
- **THEN** `gl.deleteShader` MUST be called for both compiled shaders immediately after linking

#### Scenario: Pipeline destroy releases all cached textures and GPU handles
- **WHEN** `pipeline.destroy()` is called
- **THEN** `gl.deleteTexture` (for all cached textures), `gl.deleteVertexArray`, `gl.deleteBuffer`, and `gl.deleteProgram` MUST all be invoked

#### Scenario: Context restoration automatically re-renders mounted raster layers
- **WHEN** the shared WebGL2 canvas emits `webglcontextlost` followed by `webglcontextrestored`
- **THEN** `WebGLColorPipeline` MUST re-initialize GL state and invoke all `onRestored` listeners, causing mounted `RasterLayerNode` instances to redraw without staying blank

#### Scenario: Unmounting RasterLayerNode releases 2D canvas backing store and GPU texture
- **WHEN** a `RasterLayerNode` unmounts
- **THEN** its `layerCanvasRef.current` MUST have `width = 0` and `height = 0` assigned, its `onRestored` subscription MUST be removed, and `pipeline.evictTexture` MUST be called for its source image

#### Scenario: Masked composite reuses destination canvas in place
- **WHEN** `applyMaskedCompositeCached` is called repeatedly with incrementing `revision` values for the same source canvas
- **THEN** it MUST redraw into and return the same destination `HTMLCanvasElement` instance

### Requirement: Progressive Asset Rendering with BlurHash

When loading raster assets for layers, the canvas SHALL render the decoded low-resolution BlurHash placeholder image immediately while the full-resolution asset image is being fetched asynchronously. `getBlurHashCanvas` (`BlurHashCanvas.ts`) SHALL enforce a `100`-entry LRU cache and zero evicted Canvas dimensions to `0×0`.

#### Scenario: BlurHash progressive transition
- **WHEN** a session or layer containing an asset with a `blurhash` string is rendered
- **THEN** the canvas MUST decode and display the BlurHash image placeholder instantly, and cross-fade to the full asset once loaded

#### Scenario: BlurHash cache evicts oldest entries beyond 100 and zeroes canvases
- **WHEN** `getBlurHashCanvas` decodes 120 distinct BlurHash keys
- **THEN** the cache size MUST NOT exceed `100` and the 20 evicted canvases MUST be cleared to `0×0`

### Requirement: Color Sampler Tool

The Color Sampler (eyedropper) tool SHALL read the rendered color at the clicked canvas position by rasterizing only a `1×1` local region around the pointer (`{ x: Math.floor(x), y: Math.floor(y), width: 1, height: 1, pixelRatio: 1 }`) and present it as a HEX value with the equivalent RGB components. Activating the sampler and clicking MUST show the sampled color in a floating swatch; clicking the displayed value MUST copy it to the clipboard; pressing Escape or switching tools MUST dismiss the swatch. Sampling MUST NOT mutate the layer document or history.

#### Scenario: Sample a color from the canvas
- **WHEN** the user activates the Color Sampler and clicks a point on a rendered layer
- **THEN** a swatch MUST appear showing the HEX value and RGB components of the pixel under the pointer

#### Scenario: Copy the sampled value
- **WHEN** the user clicks the displayed hex value in the sampler swatch
- **THEN** the value MUST be written to the clipboard and visible confirmation MUST be shown

#### Scenario: Sampler leaves the document untouched
- **WHEN** the user samples one or more colors
- **THEN** no layer, adjustment, canvas dimension, or history entry MUST change

#### Scenario: Eyedropper samples a 1x1 local region around the pointer
- **WHEN** the user clicks with the Color Sampler tool at `(x, y)`
- **THEN** `stage.toCanvas` MUST be invoked with `{ x: Math.floor(x), y: Math.floor(y), width: 1, height: 1, pixelRatio: 1 }`

### Requirement: Zoom-Scaled Brush Cursor and Point Segmentation Feedback

When the `brush` tool is active, the canvas stage SHALL render a non-interactive circular cursor ring whose screen diameter tracks `brushSize * zoom` (plus eraser mode distinction), updating pointer position via a DOM `ref` and `transform: translate3d(...)` without React re-renders. Triggering point-click SAM segmentation on a tap SHALL display a localized pending indicator at the tapped position until the mask settles.

#### Scenario: Brush cursor tracks brush size and zoom
- **WHEN** `brush` tool is active with `brushSize = 40` and `zoom = 1.5`
- **THEN** moving the pointer over the stage MUST position a `60px` circular cursor indicator at the pointer coordinates without intercepting canvas pointer events

#### Scenario: Brush cursor moves via DOM ref translate3d without React re-renders
- **WHEN** the user moves the pointer while the Brush tool is active
- **THEN** the brush cursor element's `style.transform` MUST update via `translate3d(...)` directly on its ref without triggering a React re-render

### Requirement: Client-Side Document Mutation and History Stack

The workspace SHALL execute all 12 `SYNC_DOCUMENT` operations (crop, flip, rotate, scale, move, color adjustments, opacity, visibility, reordering, deletion) in-memory in less than 20ms, maintain a branchable revision history enabling instantaneous `⌘Z` (undo) and `⇧⌘Z` (redo), and support hold-to-compare original document state. History entries MUST represent completed user operations: continuous gestures (slider dragging, layer dragging, crop-box drawing, and continuous layer opacity or rotation edits in `useEditorDocumentActions`) MUST update a transient preview while in progress and commit exactly one history entry when the gesture ends. Undo after a gesture MUST return to the document state before that gesture began, not to an intermediate value.

#### Scenario: Instantaneous undo and redo
- **WHEN** the user presses `⌘Z` (or clicks Undo) after making adjustments
- **THEN** the document state MUST immediately revert to the prior revision snapshot, and pressing `⇧⌘Z` (or clicking Redo) MUST restore the undone state

#### Scenario: One history entry per slider gesture
- **WHEN** the user drags a color slider from 0.0 to 0.62 over many pointer movements and releases
- **THEN** exactly one history entry MUST be recorded for the gesture, and one undo MUST return the parameter to 0.0

#### Scenario: Preview while dragging without history churn
- **WHEN** the user is mid-drag on a slider
- **THEN** the canvas MUST render the live value, and the undo stack depth MUST remain unchanged until the pointer is released

#### Scenario: Hold-to-compare original view
- **WHEN** the user presses and holds the Compare key (or button)
- **THEN** the viewport MUST temporarily render Revision 0 (the original unedited state), and releasing the key MUST immediately restore current adjustments

#### Scenario: Continuous opacity and rotation edits use preview-commit
- **WHEN** the user drags a layer's opacity or rotation control and then releases
- **THEN** intermediate values MUST update only transient preview state and release MUST commit exactly one history entry

## ADDED Requirements

### Requirement: Deduplicated Revision Asset Prefetching

`StudioEditorPage` `prefetchRevision` SHALL deduplicate asset preloading with a `Set<string>` so repeated hover or inspection of revisions sharing an asset URL does not trigger redundant image decoding.

#### Scenario: Revision prefetch deduplicates repeated asset URLs
- **WHEN** `prefetchRevision` is triggered multiple times for revisions sharing the same asset URL
- **THEN** `new Image()` decoding MUST execute only once per unique asset URL
