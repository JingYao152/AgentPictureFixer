## Why

The AI Photo Studio requires an ultra-responsive, zero-latency desktop-class editing experience. Traditional web image editors suffer from frame drops and high memory overhead when processing multi-layer documents and color filters via CPU Canvas or backend roundtrips. Building an Apple HIG dark workspace with React Konva and an offscreen WebGL2 pipeline enables 60FPS real-time color adjustments, smooth viewport interactions (pan/zoom), and instantaneous undo/redo before introducing asynchronous AI models.

## What Changes

- **Apple HIG Floating Vibrancy Workspace**: Create the 4 floating glass islands (`TopNav`, `Toolbox`, `Inspector`, `BottomBar`) with Apple Dark Pro design tokens, blur backdrop (`backdrop-blur-2xl bg-zinc-900/75 border border-white/10`), and `motion` spring physics.
- **Konva Multi-Layer Viewport Engine**: Implement the `react-konva` Stage/Layer rendering system capable of displaying the `LayerDocument` tree, supporting infinite pan, zoom (10% to 3200% with cursor-centered scaling), layer selection, transform handles, and high-DPI Retina scaling.
- **Offscreen WebGL2 60FPS Color Pipeline**: Develop an offscreen WebGL2 canvas manager running a custom GLSL fragment shader that executes all 11 non-destructive color parameters (`exposure`, `contrast`, `highlights`, `shadows`, `temperature`, `tint`, `saturation`, `vibrance`, `sharpen`, `clarity`, `vignette`) in real-time, bridging the resulting canvas directly into `<KonvaImage image={webglCanvas} />`.
- **Haptic ScrubberSlider Controls**: Implement Apple HIG parameter sliders with central zero snapping, shift-key micro-stepping, double-click to reset, and real-time numeric scrub interaction.
- **Client Document Mutation & Undo/Redo Engine**: Implement the 12 `SYNC_DOCUMENT` tools in-memory with immutable state updates, wire them to keyboard shortcuts (`⌘Z` / `⇧⌘Z`), and provide a split/hold "Press to Compare" original view mode.
- **Session & Revision Bridge**: Integrate TanStack Query for session fetching and local Revision branching, rendering progressive BlurHash placeholders while high-resolution asset images load.

## Capabilities

### New Capabilities

- `canvas-and-webgl`: Defines the Apple HIG multi-layer canvas workspace (`react-konva`), the offscreen WebGL2 11-parameter color adjustment pipeline, client-side viewport navigation (zoom/pan), and non-destructive `SYNC_DOCUMENT` version history controls (`⌘Z` / `⇧⌘Z`).

### Modified Capabilities

*(None)*

## Impact

- **Frontend Core**: Introduces `features/canvas/` (Konva stage, WebGL pipeline, layer nodes), `features/inspector/` (layer tree & color adjustments), `components/ui/` (GlassIsland, ScrubberSlider), and `stores/` (Zustand transient viewport store).
- **Backend / API**: No breaking changes; frontend consumes existing `/api/sessions` and `/api/sessions/{session_id}` endpoints via `@hey-api/client-fetch`.
- **Performance**: Zero backend roundtrips for color and geometric transformations; keeps GPU utilization smooth with requestAnimationFrame and offscreen WebGL2 texture updates.
