# Proposal: Browser-Side SAM-2 ONNX Real-Time Hover Preview (`add-browser-sam2-onnx-preview`)

## Why

Today, interactive object segmentation in `StudioEditorPage` sends every click to `POST /api/sessions/{session_id}/segment-point` and waits for a full server round-trip with no real-time hover outline preview. The architecture blueprint (`ARCHITECTURE.md`, Milestone 5) calls for computing and caching the image embedding once in Redis on the backend and running a lightweight ONNX decoder in the browser for millisecond-level hover contour highlighting—while gracefully falling back to the existing server-side `segment-point` flow whenever local SAM encoding or a browser ONNX runtime/model is unavailable.

## What Changes

- **Backend Embedding Extraction & Redis Cache**:
  - Add `backend/app/services/sam_embedding_svc.py` to extract SAM image embeddings via the local ONNX encoder, quantize to `float16` + gzip compression, and cache in Redis under `sam:embedding:{sha256}` (15-minute TTL).
  - Add `POST /api/sessions/{session_id}/segment-embedding` in `backend/app/api/segmentation.py` returning the compressed embedding, tensor shape, `original_width`/`original_height`, `input_width`/`input_height`, `transform_matrix`, `cached` flag, and `decoder_model_url`.
  - Add `GET /api/sessions/segmentation/decoder-model` (or `/api/segmentation/decoder-model`) to serve a local quantized SAM decoder `.onnx` when present on disk, returning `404` cleanly otherwise.
- **Frontend Browser ONNX Decoder & Hover Preview**:
  - Sync OpenAPI schema and frontend TypeScript SDK.
  - Add `frontend/src/features/canvas/samOnnxPreview.ts` implementing zero-dependency gzip + IEEE-754 float16→float32 decoding, SAM coordinate transform (`transform_matrix`), a pluggable ONNX Runtime Web decoder backend (`globalThis.ort` / WebGPU→WASM), and 256×256 mask-to-overlay-canvas rendering.
  - Add `frontend/src/features/canvas/useSamHoverPreview.ts` and integrate throttled `pointermove` contour preview into `CanvasStage.tsx` when the smart-select tool is active, with automatic silent fallback to server `segment-point` on click or when the browser decoder is unavailable.
- **Tests**: Add backend unit tests (`backend/tests/test_sam_embedding.py`) and frontend Vitest tests (`frontend/src/features/canvas/__tests__/samOnnxPreview.test.ts`).

## Impact

- **Backend**: New `sam_embedding_svc.py`, new endpoints in `segmentation.py`, and unit tests. No database migration required.
- **Frontend**: New `samOnnxPreview.ts`, `useSamHoverPreview.ts`, lightweight overlay integration in `CanvasStage.tsx`, and unit tests. No mandatory third-party npm packages required at build time.
