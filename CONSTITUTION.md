# AI Photo Studio — Engineering Constitution & Development Guidelines

## 1. Project Overview & Architecture Philosophy
- **Goal**: An Apple-grade (Pixelmator Pro style) AI Photo Editing Agent & Multi-Layer Canvas Studio.
- **Hybrid Execution Engine**:
  1. `SYNC_DOCUMENT` (`queued=False`): Crop, flip, rotate, scale, move, layer opacity/z-index, and all 11 color adjustments mutate `LayerDocument` JSONB in-process (<20ms). Raster layer renders 11-parameter GLSL shader on an offscreen WebGL2 Canvas (`HTMLCanvasElement`) and passes it into `<KonvaImage image={webglCanvas} />`.
  2. `ASYNC_WORKER` (`queued=True`): Text-to-image, background removal (BiRefNet MIT default), SAM-2 layer decomposition, inpainting (`LaMa` / `FLUX.1 Fill [dev]`), relighting (`IC-Light`), outpainting, and upscaling run via ARQ workers through `BaseVisionProvider`.

## 2. Hard Anti-Tech-Debt Guardrails
1. **Contract-First OpenAPI Sync**: Backend Pydantic v2 schemas in `backend/app/schemas/` are the Single Source of Truth. Run `pnpm gen:api` after updating schemas.
2. **Google Python Style Guide & Strict Typing**: Python 3.13 modern syntax. Do not move runtime-evaluated types into `if TYPE_CHECKING:` blocks. Absolute imports only.
3. **Frontend State Separation**: TanStack Query owns server state; Zustand owns transient viewport state (`zoom`, `pan`, `activeTool`). Pin matching minor versions of `react` and `react-konva`.
4. **Apple HIG Design System**: Full-bleed dark canvas (`#0F0F12`), 4 floating vibrancy islands, `motion` spring physics.

## 3. Verification Commands
- Backend Lint & Format: `cd backend && uv run ruff check --fix . && uv run ruff format .`
- Backend Strict Type Check: `cd backend && uv run pyright`
- Backend Unit Tests: `cd backend && uv run pytest`
- Frontend Type & Lint Check: `cd frontend && npx @biomejs/biome check --write src && pnpm typecheck`
