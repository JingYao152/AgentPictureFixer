## Context

The studio platform possesses a complete full-stack infrastructure: PostgreSQL 17 models, 60FPS WebGL2 canvas viewport, ARQ job queue, race-free SSE progress streaming, and a LangGraph multi-step DAG planner with 21 registered tools. Milestone 5 finalizes the commercial pipeline: integrating live cloud vision model APIs (Codex Magpie GPT-Image / `gpt-image-2`), interactive SAM-2 point-click and freehand brush selection masking, and high-resolution multi-format and batch ZIP export delivery.

## Goals / Non-Goals

**Goals:**
- Implement `CloudAPIProvider` supporting OpenAI-compatible and Codex Magpie image generation endpoints (`https://chatgpt.com/backend-api/codex`, model `gpt-image-2`), with automatic fallback to `MockVisionProvider`.
- Build point-click segmentation endpoint `POST /api/sessions/{session_id}/segment-point` and the Konva `BrushMaskLayer.tsx` supporting freehand brush mask painting and point selection.
- Implement server-side high-resolution composite export (`POST /api/sessions/{session_id}/export`) supporting PNG, JPEG, and WebP at 1x, 2x, and 4x scale.
- Implement in-memory batch ZIP archive packaging and streaming (`POST /api/sessions/{session_id}/export-batch`) bundling up to 20 assets.
- Build frontend `ExportModal.tsx` dialog and candidate asset drawer.

**Non-Goals:**
- Hosting on-premise multi-GPU cluster hardware — cloud endpoints and local pyvips handle all generation and transformation efficiently.

## Decisions

### 1. CloudAPIProvider with Resilient Fallback Architecture
- **Decision**: Implement `CloudAPIProvider(BaseVisionProvider)` using `httpx.AsyncClient`. For `generate_image`, it formats a standard `/v1/images/generations` request to the configured `settings.openai_base_url` using `settings.openai_api_key`. If the endpoint returns an error, times out, or credentials are unconfigured, it logs a warning and falls back to `MockVisionProvider`.
- **Rationale**: Ensures the platform operates flawlessly in both live cloud environments and offline air-gapped demo environments without unhandled 500 exceptions.

### 2. In-Memory Streaming ZIP Archive Packaging
- **Decision**: For `POST /api/sessions/{session_id}/export-batch`, construct a compressed ZIP archive in memory using `zipfile.ZipFile` over `io.BytesIO`, read raw asset bytes via `StorageService.read_file_bytes`, write entries with `zipfile.ZIP_DEFLATED`, and stream the output as `StreamingResponse(media_type="application/zip")`.
- **Rationale**: Avoids writing temporary archive files to disk, eliminating leftover file litter and permissions issues, while enforcing a strict limit of 20 items per request to keep memory consumption under 100MB.

### 3. Server-Side pyvips Composite Rendering
- **Decision**: In `POST /api/sessions/{session_id}/export`, composite visible layers from the current `LayerDocument` snapshot using `pyvips`:
  1. Base canvas initialized with background color.
  2. For each visible layer, load asset binary, apply crop/scale/rotation via `affine` and color adjustments (exposure, contrast, saturation), and composite with `composite2(..., pyvips.enums.BlendMode.OVER)`.
  3. Rescale to requested scale (1x, 2x, 4x) using `resize(scale, kernel=LANCZOS3)`.
  4. Encode to requested format (PNG, JPEG, WebP) and return downloadable binary bytes.
- **Rationale**: Generates publication-grade, uncompressed, high-resolution master files rather than low-resolution canvas viewport screenshots.

### 4. Interactive Mask Layer with Marching Ants Contour
- **Decision**: Implement `BrushMaskLayer.tsx` on Konva using an internal `HTMLCanvasElement` texture:
  - Users drag to paint or erase mask strokes with customizable radius (1px~100px).
  - Renders a translucent blue mask tint (`rgba(10, 132, 255, 0.45)`).
  - Encodes mask canvas to binary PNG data URL for transmission to inpaint and extraction tools.

## Risks / Trade-offs

- **[Risk] Cloud API Quota / Proxy Rate Limits**: External proxies may experience latency spikes or temporary outages.
  - *Mitigation*: Configure `httpx` timeout (60s) with retries, and automatic fallback to `MockVisionProvider` to prevent user-facing failure.
- **[Risk] High-Resolution 4x Composite OOM**: Compositing a 4K image at 4x scale yields 16K pixels (~250MP).
  - *Mitigation*: Use `pyvips` streaming pipeline which streams tile-by-tile in memory rather than allocating a monolithic uncompressed pixel buffer.
