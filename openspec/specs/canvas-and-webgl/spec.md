# canvas-and-webgl Specification

## Purpose

Defines the client-side multi-layer canvas workspace with high-performance viewport navigation, non-destructive layer rendering, and an offscreen WebGL2 60FPS color adjustment pipeline.

## Requirements

### Requirement: Apple HIG Floating Vibrancy Workspace Layout
The interface SHALL render a full-bleed dark canvas background (`#0F0F12`) overlaid with four floating glass vibrancy islands (`TopNav`, `Toolbox`, `Inspector`, `BottomBar`). Each island MUST feature translucent frosted glass styling (`backdrop-blur-2xl bg-zinc-900/75 border border-white/10`) and transition smoothly using Apple physics springs (`{ type: "spring", stiffness: 380, damping: 32, mass: 0.8 }`).

#### Scenario: Viewport glass islands display
- **WHEN** the editor workspace loads with an active edit session
- **THEN** all four floating islands MUST appear in their docked quadrants without occluding the primary canvas area, maintaining translucent glass aesthetics.

#### Scenario: Interactive tool switching
- **WHEN** the user selects a tool from the floating Toolbox (such as Select, Hand, or Zoom)
- **THEN** the workspace MUST update the active tool indicator and adjust the cursor style accordingly.

### Requirement: Konva Multi-Layer Canvas Viewport and Transformation
The system SHALL render the `LayerDocument` tree using a Konva Stage and Layer hierarchy, supporting continuous zooming from 10% to 3200% centered on the cursor position, pan translation via mouse drag or Spacebar hold, active layer selection, bounding box transform controls (scale, rotation, drag), and high-DPI Retina resolution calibration (`pixelRatio = window.devicePixelRatio`).

#### Scenario: Smooth cursor-centered zoom
- **WHEN** the user scrolls the mouse wheel or pinches the trackpad over the canvas
- **THEN** the canvas MUST scale smoothly between 0.1x and 32.0x, anchoring the zoom point directly under the user's cursor.

#### Scenario: Panning and spacebar hand tool
- **WHEN** the user holds the Spacebar key and drags with the mouse, or drags with middle mouse button
- **THEN** the viewport MUST translate smoothly across the workspace without triggering layer element drag operations.

#### Scenario: Layer node transform and selection
- **WHEN** the user clicks an unlocked layer in the viewport or layer list
- **THEN** the system MUST mark the layer as `active_layer_id`, display bounding box transform handles, and reflect live position/scale/rotation changes in the document state.

### Requirement: Offscreen WebGL2 Real-Time Color Adjustment Pipeline
The system SHALL process raster layers through an offscreen WebGL2 canvas using a custom GLSL fragment shader that adjusts all 11 non-destructive color parameters (`exposure`, `contrast`, `highlights`, `shadows`, `temperature`, `tint`, `saturation`, `vibrance`, `sharpen`, `clarity`, `vignette`). The shader execution MUST achieve 60FPS render latency and bridge the rendered WebGL canvas directly as a texture into the `<KonvaImage image={webglCanvas} />` node.

#### Scenario: Real-time 11-parameter shader color rendering
- **WHEN** the user modifies any of the 11 color adjustment parameters
- **THEN** the offscreen WebGL2 pipeline MUST execute the GLSL shader with the updated uniforms, render the modified pixels in real-time, and notify Konva to redraw the layer texture.

#### Scenario: Shader parameter reset and clamping
- **WHEN** a user triggers `reset_color` or sets a parameter
- **THEN** all 11 parameters MUST reset to 0.0 or stay clamped within their allowed bounds without inducing shader compilation errors or texture tearing.

### Requirement: Precision ScrubberSlider Controls
The adjustment inspector SHALL provide custom ScrubberSlider components featuring a central zero resting mark, double-click to reset, Shift-key micro-stepping (0.01 precision), and drag scrubbing without using raw browser `<input type="range">` elements. The visual fill bar and the draggable thumb MUST be positioned from the same normalized progress value and MUST remain pixel-aligned at every pointer position while dragging; neither element may animate independently toward the value.

#### Scenario: Micro-stepping and center snapping
- **WHEN** the user drags a slider near the zero point
- **THEN** the slider MUST subtly snap to 0.0, and holding the Shift key MUST reduce the scrub rate for fine-grained tuning.

#### Scenario: Double click reset
- **WHEN** the user double-clicks any ScrubberSlider track or label
- **THEN** the associated color parameter MUST instantly reset to its default value (0.0) with spring animation.

#### Scenario: Fill and thumb stay aligned during drag
- **WHEN** the user drags a slider thumb rapidly left and right
- **THEN** the fill bar edge and the thumb center MUST remain horizontally coincident on every rendered frame, with no visible lag or drift between them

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

### Requirement: Crop Tool Interaction and Application
The Crop tool SHALL let the user define a rectangular crop region directly on the canvas and apply it as a single document-mutating operation. While the Crop tool is active, pointer dragging MUST draw a visible crop rectangle bounded by the current canvas; the pending rectangle MUST be resizable or redrawable before confirmation. Confirming SHALL shrink the document canvas to the crop rectangle, translate every layer into the new origin, and clip every raster layer so no content outside the new canvas bounds is rendered. Cancelling MUST leave the document unchanged. An applied crop MUST be undoable as one history entry and MUST persist through the existing document save path.

#### Scenario: Draw and apply a crop
- **WHEN** the user selects the Crop tool, drags a rectangle on the canvas, and confirms
- **THEN** the canvas dimensions MUST equal the rectangle dimensions, all layers MUST be offset so the cropped region occupies the new canvas, and the crop MUST appear as exactly one undoable operation

#### Scenario: Cancel a pending crop
- **WHEN** the user draws a crop rectangle and presses Escape or selects cancel
- **THEN** the document MUST remain unchanged and the crop overlay MUST disappear

#### Scenario: Undo restores the pre-crop document
- **WHEN** the user presses undo after applying a crop
- **THEN** the canvas dimensions and every layer position MUST return exactly to the values before the crop

#### Scenario: Degenerate crop is rejected
- **WHEN** the user confirms a crop rectangle smaller than 1×1 pixel or entirely outside the canvas
- **THEN** the system MUST ignore the operation and keep the current document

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

### Requirement: Progressive Asset Rendering with BlurHash

When loading raster assets for layers, the canvas SHALL render the decoded low-resolution BlurHash placeholder image immediately while the full-resolution asset image is being fetched asynchronously. `getBlurHashCanvas` (`BlurHashCanvas.ts`) SHALL enforce a `100`-entry LRU cache and zero evicted Canvas dimensions to `0×0`.

#### Scenario: BlurHash progressive transition
- **WHEN** a session or layer containing an asset with a `blurhash` string is rendered
- **THEN** the canvas MUST decode and display the BlurHash image placeholder instantly, and cross-fade to the full asset once loaded

#### Scenario: BlurHash cache evicts oldest entries beyond 100 and zeroes canvases
- **WHEN** `getBlurHashCanvas` decodes 120 distinct BlurHash keys
- **THEN** the cache size MUST NOT exceed `100` and the 20 evicted canvases MUST be cleared to `0×0`

### Requirement: Efficient responsive workspace
The workspace SHALL make effective use of available canvas space while keeping its existing floating tools, inspector, navigation and generation controls accessible.

#### Scenario: Fit canvas around controls
- **WHEN** the workspace opens or its dimensions change
- **THEN** the canvas fit operation MUST use the available unobscured workspace, keeping the document and essential controls visible.

#### Scenario: Smaller viewport
- **WHEN** the editor is displayed in a smaller viewport
- **THEN** essential controls MUST remain reachable without overlapping the prompt or making the canvas unusable.

### Requirement: Brush Selection Tool and Overlay
The workspace SHALL provide a Brush tool in the floating Toolbox that paints a selection overlay directly on the canvas. The overlay SHALL render a semi-transparent fill and an animated marching-ants contour, and SHALL support paint, erase, clear, invert, and radius adjustment without mutating the layer document until the selection is applied.

#### Scenario: Activate brush tool
- **WHEN** the user selects the Brush tool from the Toolbox
- **THEN** the canvas MUST show the selection overlay and the cursor MUST reflect the current brush size.

#### Scenario: Paint and erase
- **WHEN** the user drags with the Brush tool and then drags with the Eraser mode
- **THEN** the overlay MUST add and remove mask area respectively in real time.

#### Scenario: Selection does not mutate the document
- **WHEN** the user paints, clears, or inverts a selection
- **THEN** no layer transform, color adjustment, or document history entry MUST change.

### Requirement: Selection History
The workspace SHALL maintain a selection-specific undo and redo stack independent of the document history stack, so that selection edits can be undone without reverting layer or color changes.

#### Scenario: Undo a selection stroke
- **WHEN** the user presses undo while a selection is active
- **THEN** the most recent selection edit MUST be reverted and the layer document MUST remain unchanged.

#### Scenario: Redo a selection stroke
- **WHEN** the user presses redo after undoing a selection edit
- **THEN** the reverted selection edit MUST be restored.

### Requirement: Text layer creation and inline editing
The workspace SHALL let the user create and edit text layers directly on the canvas. With the Text tool active, clicking the canvas SHALL create a text layer at the clicked canvas position with default text, font, size, and color, select it, and enter inline editing. Double-clicking an existing text layer with the Select tool SHALL enter inline editing for that layer. Inline editing SHALL commit on Enter or focus loss, insert a newline on Shift+Enter, and cancel on Escape. While editing, the overlay SHALL match the layer's on-screen position, scale, rotation, flip, font metrics, and color, and the underlying canvas text SHALL be hidden to avoid double rendering. Committing SHALL return the workspace to the Select tool with the layer selected. A committed edit SHALL produce exactly one history entry; cancelling SHALL leave the document unchanged. A newly created layer committed with empty text SHALL be removed and MUST NOT produce a history entry. Editing an existing layer to empty text SHALL remove the layer as one history entry. Committed text changes SHALL persist through the existing document save path and SHALL be undoable and redoable. Visible text layers SHALL render with their configured content, font family, font size, font color, opacity, and transform.

#### Scenario: Create a text layer
- **WHEN** the user selects the Text tool and clicks a point on the canvas
- **THEN** a text layer MUST be created at that canvas position, selected, and opened for inline editing.

#### Scenario: Edit an existing text layer
- **WHEN** the user double-clicks a text layer with the Select tool and types new content
- **THEN** committing MUST update the layer content and record exactly one history entry.

#### Scenario: Cancel an inline edit
- **WHEN** the user presses Escape while editing text
- **THEN** the document MUST remain at its prior state and no history entry MUST be added.

#### Scenario: Undo a text edit
- **WHEN** the user presses undo after committing a text edit
- **THEN** the prior text content MUST be restored.

#### Scenario: Empty text layer removal
- **WHEN** a newly created text layer is committed with empty content
- **THEN** the layer MUST be removed and no history entry MUST remain.

#### Scenario: Persistence
- **WHEN** a text edit is committed in an active session
- **THEN** the updated document MUST persist through the existing debounced session save path.

#### Scenario: Text layer rendering
- **WHEN** a visible text layer exists in the document
- **THEN** the canvas MUST render its text with the configured font family, size, color, opacity, and transform.

#### Scenario: Overlay matches the layer transform
- **WHEN** a text layer with non-default scale, rotation, or flip enters inline editing
- **THEN** the editing overlay MUST align with the rendered text on screen.

#### Scenario: Commit returns to Select
- **WHEN** an inline text edit commits
- **THEN** the workspace MUST return to the Select tool with the edited layer still selected.

### Requirement: Immediate text layer interactivity after tool switch

When the workspace returns to the Select tool after inline text editing, or when the user switches from the Text tool to Select, every visible, unlocked text layer SHALL be immediately hit-testable. The first click on such a layer MUST select it, and a double-click MUST reopen inline editing. This availability MUST NOT depend on a later canvas redraw, a debounced save, or a revision refresh.

#### Scenario: First double-click after commit reopens the editor

- **WHEN** the user commits an inline text edit and double-clicks the rendered text before any further canvas update
- **THEN** the inline editor MUST reopen with the committed content on that first double-click

#### Scenario: First click after tool switch selects the text layer

- **WHEN** the user switches from the Text tool to Select and clicks a visible unlocked text layer
- **THEN** the layer MUST become the active layer on that first click

### Requirement: External revision reconciliation
When the active session's `current_revision_id` changes because of a worker completion, a plan step, or another client, the workspace SHALL adopt the new document without requiring a page reload. When there are no unsaved local edits, the workspace MUST replace its document with the server document. When unsaved local edits exist, the workspace MUST NOT silently discard either side: it MUST either rebase the local edits onto the new base or surface a conflict requiring an explicit user choice, and MUST NOT overwrite either side until that choice is made. After reconciliation, every layer whose asset was created by the worker or plan MUST render successfully.

#### Scenario: Worker completion appears on the canvas
- **WHEN** a worker completes and the session advances to a revision containing a new layer
- **THEN** the canvas MUST display the new layer without a page reload and the layer's asset MUST load

#### Scenario: Reload shows worker-created layers
- **WHEN** the user reloads the editor after a worker-created revision
- **THEN** the restored document MUST include the new layer and all referenced assets MUST be readable

#### Scenario: Local edits are not silently overwritten
- **WHEN** a remote revision arrives while the user has unsaved local edits
- **THEN** the workspace MUST preserve the local edits, present an explicit conflict-resolution choice, and MUST NOT overwrite either side until the user chooses

#### Scenario: No local edits adopts server state
- **WHEN** a remote revision arrives and the local document has no unsaved changes
- **THEN** the workspace MUST render the server document and reset its local history to that revision

### Requirement: Transform gestures commit to the document

When the user finishes dragging, scaling, or rotating a layer with the bounding-box transformer, the workspace SHALL write the resulting position, scale, and rotation back into the `LayerDocument`. The committed transform MUST appear as exactly one undoable history entry, and an undo after the gesture MUST restore the transform from before the gesture. A refresh after the commit MUST preserve the transform.

#### Scenario: Finishing a scale gesture persists scale

- **WHEN** the user drags a corner handle and releases
- **THEN** the layer's `scale_x` and `scale_y` MUST be written to the document and one history entry MUST be recorded

#### Scenario: Finishing a rotation gesture persists rotation

- **WHEN** the user rotates a layer with the transformer and releases
- **THEN** the layer's `rotation` MUST be written to the document and one history entry MUST be recorded

#### Scenario: Undo restores the pre-gesture transform

- **WHEN** the user presses undo after a transform gesture
- **THEN** position, scale, and rotation MUST return to the values before the gesture

#### Scenario: Refresh preserves the transform

- **WHEN** the document is saved after a transform gesture and the page is reloaded
- **THEN** the layer MUST render with the committed transform

### Requirement: Compare restores the original document

Holding the Compare control SHALL temporarily render the document as it existed at Revision 0, including layer set, geometry, text, crop, and color adjustments. Releasing it MUST restore the current document immediately. Compare MUST NOT mutate the document or add history entries.

#### Scenario: Compare restores all layers and geometry

- **WHEN** the user holds Compare after adding, moving, scaling, or deleting layers
- **THEN** the viewport MUST show the Revision 0 layer set, geometry, and colors

#### Scenario: Compare restores text layers

- **WHEN** the current document contains text layers that did not exist at Revision 0
- **THEN** Compare MUST hide them and show the original text layers

#### Scenario: Release restores current state

- **WHEN** the user releases Compare
- **THEN** the current document MUST be rendered again with no history change

### Requirement: Crop offers aspect-ratio presets

The Crop tool SHALL offer aspect-ratio presets 1:1, 4:5, 9:16, and 16:9 in addition to freeform selection. While a preset is active, dragging or resizing the crop rectangle MUST preserve the selected ratio within whole-pixel rounding. Applying the crop MUST use the rectangle actually shown.

#### Scenario: Apply a square crop preset

- **WHEN** the user selects 1:1 and draws a crop rectangle
- **THEN** the rectangle MUST remain square while being drawn and the applied canvas MUST be square within rounding

#### Scenario: Preset switch keeps the rectangle valid

- **WHEN** the user switches from freeform to a preset with an existing rectangle
- **THEN** the rectangle MUST be adjusted to the preset ratio and remain inside the canvas

#### Scenario: Freeform remains available

- **WHEN** the user selects freeform
- **THEN** the crop rectangle MUST be resizable without a fixed ratio

### Requirement: Asset blurhash reaches the canvas

The session payload used by the editor SHALL include each referenced layer asset's identifier and blurhash when available. While the full asset loads, the canvas SHALL render the decoded blurhash placeholder and then cross-fade to the full image.

#### Scenario: Placeholder appears before the full asset

- **WHEN** a layer references an asset with a blurhash
- **THEN** the canvas MUST render the placeholder immediately and replace it when the full image arrives

#### Scenario: Missing blurhash degrades gracefully

- **WHEN** an asset has no blurhash
- **THEN** the canvas MUST render the layer once the full image loads without error

### Requirement: Blend Mode and Layer Mask Rendering Parity

The Konva canvas renderer SHALL apply each layer's `blend_mode` (`normal`, `multiply`, `screen`, `overlay`, `soft_light`) and modulate layer alpha using `mask_asset_id` (inverted when `mask_inverted` is true) after WebGL2 color adjustments without mutating the source image asset.

#### Scenario: Masked raster layer renders with WebGL2 adjustments

- **WHEN** a raster layer has both non-zero `ColorAdjustments` and a `mask_asset_id`
- **THEN** the canvas MUST render the WebGL2-adjusted pixels clipped by the mask alpha channel at interactive frame rates.

### Requirement: Inspector Layer Compositing Controls

The Inspector Layers tab SHALL expose a blend mode selector for the selected layer and controls to bind the active selection as a layer mask, invert the mask, or clear an existing mask, committing each change as a single undoable history entry.

#### Scenario: Change blend mode and toggle mask inversion

- **WHEN** the user selects `screen` in the layer blend mode selector and toggles mask inversion
- **THEN** the canvas MUST update immediately, record undoable history entries, and persist via debounced `PATCH /api/sessions/{session_id}`.

### Requirement: In-Editor Image Layer Import Action

The editor SHALL provide an action in the Layers tab or Toolbox to upload a local image (`image/jpeg`, `image/png`, `image/webp` up to 20MB) and insert it as a new active raster layer centered on the current canvas.

#### Scenario: Upload image into an existing multi-layer session

- **WHEN** the user clicks "Import Image Layer" in an open session and selects a PNG file
- **THEN** the editor MUST upload the asset, append a new raster layer above existing layers, select it, and persist the new revision.

### Requirement: Document Persistence Feedback and Leave Guard

The editor SHALL expose the persistence state of the current document as one of saving, saved, or failed. A failed save SHALL offer an in-place retry and MUST NOT be presented as saved. When the document has unsaved changes, leaving or closing the editor SHALL require explicit confirmation. All save feedback SHALL use localized copy.

#### Scenario: Successful save is acknowledged

- **WHEN** a document save request succeeds
- **THEN** the editor MUST show the saved state without a modal or page refresh.

#### Scenario: Failed save offers retry

- **WHEN** a document save request fails
- **THEN** the editor MUST show the failed state, MUST retain the local document, and MUST offer a retry action.

#### Scenario: Unsaved changes block an accidental close

- **WHEN** the user navigates away or closes the tab with unsaved document changes
- **THEN** the editor MUST ask for confirmation before discarding them.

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

### Requirement: Studio Canvas Keyboard Shortcuts
When focus is not inside a text input, textarea, contenteditable element, or active inline text editor, the editor SHALL bind single-key and modifier shortcuts for core tools (`V` select, `H` hand, `C` crop, `T` text, `I` eyedropper, `B` brush), brush size (`[` decrease, `]` increase), viewport zoom (`⌘/Ctrl+0` fit, `⌘/Ctrl+1` 100%, `⌘/Ctrl+=` zoom in, `⌘/Ctrl+-` zoom out), hold `\` to preview Revision 0, `Delete`/`Backspace` to remove the active unlocked layer, and `Arrow`/`Shift+Arrow` to nudge the active unlocked layer by 1px/10px as one undoable history entry. Tooltips for bound controls SHALL reflect their active shortcut keys.

#### Scenario: Tool switching and brush sizing via keyboard
- **WHEN** canvas focus is outside text inputs and the user presses `B` followed by `]`
- **THEN** the active tool MUST switch to `brush` and `brushSize` MUST increase, and `Toolbox` tooltips MUST display the bound key hints.

#### Scenario: Hold backslash to compare Revision 0
- **WHEN** the user holds `\` outside text inputs and then releases it
- **THEN** the canvas MUST temporarily render Revision 0 while held and restore the current document upon release without altering history.

#### Scenario: Nudge and delete unlocked active layer
- **WHEN** an unlocked layer is selected in `select` mode and the user presses `Shift+ArrowRight`
- **THEN** the layer's `x` transform MUST increase by 10px as a single undoable history step
- **AND** pressing `Delete` on a locked layer MUST NOT remove it.

### Requirement: Zoom-Scaled Brush Cursor and Point Segmentation Feedback

When the `brush` tool is active, the canvas stage SHALL render a non-interactive circular cursor ring whose screen diameter tracks `brushSize * zoom` (plus eraser mode distinction), updating pointer position via a DOM `ref` and `transform: translate3d(...)` without React re-renders. Triggering point-click SAM segmentation on a tap SHALL display a localized pending indicator at the tapped position until the mask settles.

#### Scenario: Brush cursor tracks brush size and zoom
- **WHEN** `brush` tool is active with `brushSize = 40` and `zoom = 1.5`
- **THEN** moving the pointer over the stage MUST position a `60px` circular cursor indicator at the pointer coordinates without intercepting canvas pointer events

#### Scenario: Brush cursor moves via DOM ref translate3d without React re-renders
- **WHEN** the user moves the pointer while the Brush tool is active
- **THEN** the brush cursor element's `style.transform` MUST update via `translate3d(...)` directly on its ref without triggering a React re-render

### Requirement: Post-Selection Quick Actions and Server Clear Endpoint
When a committed selection mask exists outside active brush painting, the editor SHALL expose a compact contextual bar allowing one-click handoff to `Erase Selection`, `Replace Selection`, or `Clear Selection`. Clearing the selection SHALL invoke `DELETE /api/sessions/{session_id}/selection`, resetting the active mask for the current revision cleanly to `null` without stepping backward through prior mask versions.

#### Scenario: Clearing an active committed selection
- **WHEN** a session revision has one or more committed selection masks and the user triggers `Clear Selection`
- **THEN** `DELETE /api/sessions/{session_id}/selection` MUST clear `mask_asset_id` to `null` on the active revision and hide the selection overlay immediately.

### Requirement: Canvas Drag-and-Drop and Clipboard Image Import
Dragging a supported image file (`image/jpeg`, `image/png`, `image/webp` up to 20MB) onto the editor canvas or pasting an image from the clipboard via `⌘/Ctrl+V` outside text inputs SHALL upload the asset and insert it as a centered active raster layer in the current session.

#### Scenario: Dropping or pasting an image onto the canvas
- **WHEN** the user drops a valid PNG file onto the canvas stage (or pastes an image via `⌘/Ctrl+V` outside text inputs)
- **THEN** the image MUST upload via the asset endpoint and append as a new active raster layer without navigating away from the session.

### Requirement: Brush Mask Lifecycle, Text Transform, and Editor A11y Hardening
`BrushMaskLayer.tsx` SHALL run its marching-ants animation only when enabled with at least one `"brush"` stroke present, scale tap detection by stage zoom without stale stroke closures, clear uncommitted drafts on disable, finalize active strokes when pointer release occurs outside the Konva stage; text replacement SHALL respect target layer transforms and opaque-alpha masks; `Inspector.tsx` SHALL expose WAI-ARIA `tablist`/`tab`/`aria-selected` semantics with valid `py-0.5` padding; `PlanReviewCard` SHALL render a non-interactive `<span>` when `onSelectRevision` is omitted; and `useEditorAgentSession.ts` SHALL abort prior `AbortController` instances on new turns, unmount, or `sessionId` changes.

#### Scenario: Standalone PlanReviewCard revision provenance and AbortController cleanup
- **WHEN** a standalone `PlanReviewCard` renders QA provenance or an agent session unmounts/switches sessions
- **THEN** clicking a provenance revision triggers `onCompareRevision` (or renders a non-interactive `<span>` when omitted), and in-flight agent turns are aborted cleanly

#### Scenario: Inspector tabs and BrushMaskLayer lifecycle
- **WHEN** the user interacts with Inspector tabs or exits brush mode
- **THEN** tabs expose `role="tablist"`, `role="tab"`, `aria-selected`, and `title`, and `BrushMaskLayer` stops animation and clears uncommitted drafts when disabled

#### Scenario: Eraser-only strokes do not spin idle animation and outside-stage mouseup ends drawing
- **WHEN** `BrushMaskLayer` contains only `"eraser"` strokes, or a user starts painting on the canvas and releases the mouse button outside the Konva stage
- **THEN** `Konva.Animation` MUST remain stopped for eraser-only strokes, and the `window` pointer-up listener MUST end drawing and reset `isDrawing.current` cleanly.

#### Scenario: Hardened brush, agent abort, and PlanReviewCard behaviors are verified by unit tests
- **WHEN** the frontend Vitest suite runs
- **THEN** dedicated tests MUST assert `BrushMaskLayer` animation gating / zoom tap threshold / draft reset, `useEditorAgentSession` `AbortController` cancellation, and `PlanReviewCard` non-interactive `<span>` fallback.

### Requirement: Spacebar Pan Guards and Window Blur Recovery
The canvas Spacebar hand-pan shortcut SHALL NOT activate inside editable elements, during IME composition, or while any modal dialog is open. The viewport MUST release `isSpacePressed` immediately on `window` `blur` or `document` `visibilitychange` (hidden).

#### Scenario: Spacebar ignored while Command Palette or text input is active
- **WHEN** the user presses Spacebar while a modal dialog is open or while typing in an input, textarea, select, or `contentEditable` element
- **THEN** `isSpacePressed` MUST remain `false` and the Spacebar keypress MUST NOT be hijacked for canvas panning

#### Scenario: Window blur clears stuck Spacebar state
- **WHEN** the user holds Spacebar over the canvas and switches to another OS window (`window` `blur` fires)
- **THEN** `isSpacePressed` MUST immediately reset to `false` so the canvas does not remain stuck in Hand pan mode

### Requirement: Smart Guides Alignment Snapping During Layer Drag
While dragging an unlocked layer in `Select` mode on an interactive canvas, the editor SHALL snap the dragged bounding box to artboard bounds/center and visible sibling layers within `6px / zoom` and render 1px-visual-width guide lines until drag end. Snapping MUST NOT create intermediate history entries.

#### Scenario: Layer snaps to artboard center with visible guide lines
- **WHEN** the user drags a raster or text layer within 6 screen pixels of the artboard's horizontal or vertical center
- **THEN** the layer MUST snap cleanly to the center axis and render a non-interactive guide line until drag end
- **AND** releasing the pointer MUST commit exactly one undoable transform entry at the snapped position

#### Scenario: Holding Alt bypasses Smart Guides snapping
- **WHEN** the user drags a layer near a snap target while holding `Alt` (or `Option`)
- **THEN** the layer MUST move freely without snapping and no Smart Guide lines MUST be displayed

#### Scenario: Hidden layers do not produce snap targets
- **WHEN** a sibling layer has `visible: false`
- **THEN** dragging another layer MUST NOT snap to or draw guide lines against that hidden layer

### Requirement: Non-Blocking Canvas AI Processing HUD
While an asynchronous AI tool run is `queued` or `running`, `CanvasStage` SHALL render both the artboard-bounded shimmer (`canvas-ai-shimmer`) and a viewport-clamped, non-interactive glass HUD pill (`canvas-ai-status-hud`, `role="status"`). It MUST show the localized tool name, progress/queued state, and target scope, honor `prefers-reduced-motion`, and never block canvas navigation or composer input.

#### Scenario: Running async tool shows artboard HUD without blocking navigation
- **WHEN** `activeTask.status` is `"running"` for `remove_background` at `45%` progress
- **THEN** `canvas-ai-status-hud` MUST be visible inside the canvas viewport displaying the localized tool name and `45%`
- **AND** the user MUST still be able to pan/zoom the canvas and type in the AgentBar composer

#### Scenario: HUD disappears immediately when task reaches terminal state
- **WHEN** `activeTask.status` transitions to `"succeeded"`, `"failed"`, or `"cancelled"`
- **THEN** both `canvas-ai-shimmer` and `canvas-ai-status-hud` MUST immediately unmount

### Requirement: Transient Revision Hold-to-Compare Preview
The canvas SHALL temporarily preview a specific `beforeRevisionId` while the user holds a turn-level Compare control without mutating `useDocumentHistory` or triggering `PATCH /document`. Releasing the control or losing window focus (`blur`) MUST immediately restore the active document view.

#### Scenario: Hold and release previews pre-turn state without history mutation
- **WHEN** the user presses and holds "Hold to Compare" for a completed AI turn whose pre-turn baseline is `rev-3`
- **THEN** the canvas MUST temporarily render `rev-3` without changing undo/redo stack depth or triggering `PATCH /document`
- **WHEN** the user releases the pointer or the window blurs
- **THEN** the canvas MUST immediately restore the current revision

#### Scenario: Hold-to-Compare disabled while Split Compare is active
- **WHEN** `isSplitView` is `true`
- **THEN** turn-level Hold-to-Compare MUST be disabled so the two comparison modes do not conflict

### Requirement: Deduplicated Revision Asset Prefetching

`StudioEditorPage` `prefetchRevision` SHALL deduplicate asset preloading with a `Set<string>` so repeated hover or inspection of revisions sharing an asset URL does not trigger redundant image decoding.

#### Scenario: Revision prefetch deduplicates repeated asset URLs
- **WHEN** `prefetchRevision` is triggered multiple times for revisions sharing the same asset URL
- **THEN** `new Image()` decoding MUST execute only once per unique asset URL
