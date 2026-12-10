## Context

The system architecture specifies a hybrid execution engine: client-side `SYNC_DOCUMENT` operations (<20ms) execute without server roundtrips, while `ASYNC_WORKER` AI tasks run in background queues. Milestone 1 established the backend data contracts, PostgreSQL schemas, and auto-generated TypeScript SDK. Milestone 2 implements the frontend foundation: an Apple HIG-styled canvas studio with React Konva, offscreen WebGL2 shader color filtering, and instantaneous local history navigation.

## Goals / Non-Goals

**Goals:**
- Implement the 4 floating glass vibrancy islands (`TopNav`, `Toolbox`, `Inspector`, `BottomBar`) using Apple Dark Pro tokens (`#0F0F12`), `backdrop-blur-2xl`, and `motion` spring physics.
- Provide fluid Konva Stage viewport navigation: continuous zoom (10% to 3200%) centered on cursor, pan translation with middle drag or Spacebar, and Retina pixel calibration.
- Multi-layer rendering of `LayerDocument` raster and text nodes with active layer selection, bounding box transformer handles, opacity, and layer order.
- Develop an offscreen WebGL2 canvas pipeline executing a custom GLSL fragment shader for all 11 non-destructive color parameters at 60FPS, bridged directly into `<KonvaImage image={webglCanvas} />`.
- Build custom `ScrubberSlider` controls with center-zero snapping, Shift-key micro-stepping, double-click to reset, and live numeric feedback.
- Implement in-memory `SYNC_DOCUMENT` execution for the 12 non-AI tools, undo/redo (`⌘Z` / `⇧⌘Z`) history stack, and hold-to-compare original document state.
- Support progressive asset loading with immediate BlurHash canvas placeholder rendering.

**Non-Goals:**
- Cloud AI model inference (BiRefNet, FLUX.1, SAM-2, LaMa) — deferred to Milestone 3/4/5.
- ARQ worker execution, Redis Pub/Sub, and FastAPI SSE streaming — deferred to Milestone 3.
- LangGraph multi-step DAG planning dialog — deferred to Milestone 4.

## Decisions

### 1. Offscreen WebGL2 Canvas as Konva Texture Source
- **Decision**: Render raster layers with active color adjustments through an offscreen `HTMLCanvasElement` backed by a WebGL2 rendering context running a custom GLSL fragment shader. Pass this offscreen canvas directly as the `image` source to `<KonvaImage image={webglCanvas} />`.
- **Rationale**: Konva's built-in CPU filters operate on raw `ImageData` via JavaScript CPU loops, dropping to <15 FPS on 2K/4K images and causing main-thread stutter. WebGL2 processes pixel shaders on the GPU in <1ms. Konva natively accepts an `HTMLCanvasElement` as an image source. When uniforms change, updating the WebGL canvas and invoking `layer.batchDraw()` delivers locked 60FPS performance.
- **Alternatives considered**:
  - *Konva CPU Filters*: Rejected due to high CPU load and frame drop.
  - *Full WebGL Canvas Engine (PixiJS / Three.js)*: Rejected because Konva already provides mature 2D node hierarchies, transform handles, event delegation, and text rendering without re-inventing 2D scenegraph machinery.

### 2. Comprehensive 11-Parameter GLSL Fragment Shader Pipeline
- **Decision**: Formulate a single-pass GLSL 3.00 es fragment shader taking normalized uniforms for the 11 `ColorAdjustments` parameters:
  1. **Exposure**: `rgb * pow(2.0, u_exposure)`
  2. **Temperature & Tint**: Chromaticity shift adjusting red/blue balance and green/magenta balance.
  3. **Contrast**: `(rgb - 0.5) * (u_contrast + 1.0) + 0.5`
  4. **Highlights & Shadows**: Luminance-targeted smoothstep curve compression.
  5. **Saturation & Vibrance**: Standard luminance dot product for saturation, with non-linear saturation scaling protecting flesh tones for vibrance.
  6. **Clarity**: 5-tap cross convolution computing local high-frequency difference to boost midtone contrast.
  7. **Sharpen**: 3x3 Laplacian convolution high-pass filter weighted by `u_sharpen`.
  8. **Vignette**: Center distance quadratic falloff darkening corners smoothly.
- **Rationale**: Processing all 11 adjustments in a unified fragment shader minimizes GPU state switches and eliminates multi-pass framebuffer ping-ponging.

### 3. State Separation: Server State vs. Viewport State
- **Decision**:
  - **TanStack Query**: Owns server session data (`GET /api/sessions/{session_id}`).
  - **Zustand (`useViewportStore`)**: Owns transient client viewport state only (`zoom`, `panX`, `panY`, `activeTool`, `selectedLayerId`, `isComparing`, `activeScrubber`).
  - **Document History Store / Hook (`useDocumentHistory`)**: Holds the local tree of `LayerDocument` revisions, providing immutable updates for `SYNC_DOCUMENT` actions, instant `undo()` / `redo()`, and `canUndo` / `canRedo` flags.
- **Rationale**: Prevents bloating global Zustand stores with redundant server state while isolating high-frequency mouse drag and zoom updates from re-rendering the full document tree.

### 4. Apple HIG Floating Vibrancy Workspace Layout
- **Decision**: Organize the interface into four fixed-quadrant floating glass islands with `#0F0F12` canvas background:
  - **TopNav**: Session title, back to sessions, undo/redo triggers, export actions, and zoom indicator.
  - **Toolbox (Left)**: Vertical toolstrip with Select/Transform, Hand, Crop, Text, and Color Picker.
  - **Inspector (Right)**: Dual-tab panel:
    - *Adjustments Tab*: 11 `ScrubberSlider` controls grouped into Light (Exposure, Contrast, Highlights, Shadows), Color (Temp, Tint, Saturation, Vibrance), and Details (Sharpen, Clarity, Vignette), plus a "Reset Adjustments" button.
    - *Layers Tab*: Draggable layer list, visibility toggle, lock toggle, opacity slider, and layer deletion.
  - **BottomBar**: Preset zoom buttons (Fit, 50%, 100%, 200%), zoom slider, and hold-to-compare button.

## Risks / Trade-offs

- **[Risk] WebGL Context Limit**: Browsers restrict concurrent WebGL contexts to ~8-16 per page; creating a WebGL context per layer could trigger context exhaustion.
  - *Mitigation*: Use a singleton or pooled WebGL2 rendering pipeline that reuses a single offscreen canvas or shared context, rendering layer textures sequentially upon adjustment mutation.
- **[Risk] Trackpad / Mouse Wheel Zoom Jitter**: Rapid wheel events can cause erratic viewport scaling or NaN coordinates.
  - *Mitigation*: Clamp zoom levels strictly between `0.1` and `32.0`, and compute cursor-relative offset mathematically before applying scale changes.
- **[Risk] High-DPI Retina Screen Pixelation**: Default HTML5 Canvas can appear blurry on Apple Retina (2x/3x) displays.
  - *Mitigation*: Set Konva Stage `pixelRatio={window.devicePixelRatio || 1}` and align offscreen WebGL viewport dimensions to device pixel boundaries.
