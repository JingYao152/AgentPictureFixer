## 1. Apple UI Foundation & Viewport State

- [x] 1.1 Implement Apple HIG UI components (`GlassIsland.tsx`, `ScrubberSlider.tsx`) with center-zero snap, Shift micro-stepping, and spring physics in `frontend/src/components/ui/`, and verify via `cd frontend && pnpm tsc --noEmit && npx @biomejs/biome check src/components/ui`
- [x] 1.2 Implement transient viewport store (`useViewportStore.ts`) in `frontend/src/stores/` tracking zoom (0.1 to 32.0), pan, active tool, selection, and compare toggles, and verify via `cd frontend && pnpm tsc --noEmit`
- [x] 1.3 Implement the 4 floating glass vibrancy islands (`TopNav.tsx`, `Toolbox.tsx`, `Inspector.tsx`, `BottomBar.tsx`) in `frontend/src/features/` docking onto the full-bleed canvas, and verify via `cd frontend && pnpm tsc --noEmit`

## 2. Offscreen WebGL2 60FPS Color Pipeline

- [x] 2.1 Implement WebGL2 shader pipeline (`WebGLColorPipeline.ts`) in `frontend/src/features/canvas/` executing GLSL 3.00 es shader for 11 color adjustment parameters, and verify via `cd frontend && pnpm tsc --noEmit`
- [x] 2.2 Implement unit verification for the WebGL2 pipeline and uniform bindings in `frontend/src/features/canvas/__tests__/webgl-pipeline.test.ts`, and verify via `cd frontend && pnpm tsc --noEmit`

## 3. Konva Multi-Layer Canvas & BlurHash Progressive Loading

- [x] 3.1 Implement Konva Stage viewport with cursor-centered zoom, middle/spacebar panning, and Retina pixel ratio calibration in `frontend/src/features/canvas/CanvasStage.tsx`, and verify via `cd frontend && pnpm tsc --noEmit`
- [x] 3.2 Implement Konva layer renderer (`LayerRenderer.tsx`, `RasterLayerNode.tsx`, `TextLayerNode.tsx`) bridging offscreen WebGL2 canvas textures into `<KonvaImage />` and decoding BlurHash placeholders, and verify via `cd frontend && pnpm tsc --noEmit`
- [x] 3.3 Implement interactive Transformer bounding box handles and layer selection in `frontend/src/features/canvas/LayerTransformer.tsx`, and verify via `cd frontend && pnpm tsc --noEmit`

## 4. Client SYNC_DOCUMENT Mutation, Undo/Redo & App Integration

- [x] 4.1 Implement in-memory `SYNC_DOCUMENT` operations (geometric transforms, 11 color adjustments, layer visibility/opacity/order/delete) and revision history hook (`useDocumentHistory.ts`) with `⌘Z`/`⇧⌘Z` shortcuts, and verify via `cd frontend && pnpm tsc --noEmit`
- [x] 4.2 Assemble the complete editor workspace in `frontend/src/App.tsx` connecting TanStack Query session state, Konva stage, 4 floating islands, and hold-to-compare original preview, and verify via `cd frontend && pnpm tsc --noEmit && npx @biomejs/biome check src`
- [x] 4.3 Run full project verification across backend and frontend, and verify via `just check`
