# Tasks: Browser-Side SAM-2 ONNX Real-Time Hover Preview (`add-browser-sam2-onnx-preview`)

## 1. Backend Embedding Service & API
- [x] 1.1 Create `backend/app/services/sam_embedding_svc.py` implementing SAM embedding extraction, float16+gzip serialization, and Redis caching (`sam:embedding:{sha256}`, 900s TTL).
- [x] 1.2 Add `POST /api/sessions/{session_id}/segment-embedding` and `GET /api/sessions/segmentation/decoder-model` in `backend/app/api/segmentation.py`.
- [x] 1.3 Add backend unit tests in `backend/tests/test_sam_embedding.py` covering cache miss/hit, float16+gzip round-trip, ownership validation, and 503 degradation.

## 2. OpenAPI SDK & Frontend Browser ONNX Preview
- [x] 2.1 Regenerate `backend/openapi.json` and frontend TypeScript SDK via `npm run gen:api`.
- [x] 2.2 Create `frontend/src/features/canvas/samOnnxPreview.ts` (float16 decode, gzip unpack, coordinate transform, pluggable ONNX decoder client, and mask canvas renderer).
- [x] 2.3 Create `frontend/src/features/canvas/useSamHoverPreview.ts` and integrate non-intrusive hover contour overlay into `frontend/src/features/canvas/CanvasStage.tsx` / `BrushMaskLayer.tsx` / `StudioEditorPage.tsx`.
- [x] 2.4 Add frontend unit tests in `frontend/src/features/canvas/__tests__/samOnnxPreview.test.ts`.

## 3. Verification
- [x] 3.1 Run Ruff, Pyright, Pytest, Biome, TypeScript, Vitest, and `openspec validate`.
