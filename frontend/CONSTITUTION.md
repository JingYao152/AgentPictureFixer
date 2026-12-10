# AI Photo Studio — Frontend Engineering Constitution

## 1. Apple HIG & Design System
- Theme: Dark Mode `#0F0F12` full-bleed canvas with 4 floating vibrancy islands (`backdrop-blur-2xl bg-zinc-900/75 border border-white/10`).
- Animations: Unified `motion` spring physics `{ type: "spring", stiffness: 380, damping: 32, mass: 0.8 }`.
- Controls: No raw HTML `<input type="range">`. Use `ScrubberSlider` (center 0 point, double click to reset, Shift key for micro-tuning).

## 2. Architecture & State Boundaries
- **TanStack Query**: Owns all server state (`EditSession`, `Revision` history chain, `Asset` URLs, and `blurhash` placeholders).
- **Zustand**: Owns ONLY transient client viewport state (`zoom`, `pan`, `activeTool`, `brushSize`, `isComparing`, `liveSliderPreview`). NEVER duplicate server `LayerDocument` inside permanent Zustand store.
- **Contract-First OpenAPI Sync**: All API types in `src/api/generated/` are auto-generated via `openapi-ts`. NEVER hand-write TypeScript API types.
- **Canvas Rendering**: `react-konva` renders layout and transforms. The 11 color adjustment filters are rendered via an offscreen WebGL2 Canvas and bridged as a texture into `<KonvaImage image={webglCanvas} />`. NEVER run CPU filter algorithms on `ImageData` in Konva.

## 3. Toolchain & Quality Baseline
- React 19 + TypeScript + Tailwind CSS v4.
- Matching minor version of `react` and `react-konva`.
- Commands:
  - Format & Lint: `npx @biomejs/biome check --write src`
  - Type Check: `pnpm typecheck`
