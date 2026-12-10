## 1. Cloud Vision Provider Integration

- [x] 1.1 Implement `CloudAPIProvider` in `backend/app/providers/cloud_provider.py` with OpenAI-compatible endpoint integration (supporting `gpt-image-2` via Codex Magpie) and fallback to `MockVisionProvider`, and verify via `cd backend && uv run pyright app/providers/cloud_provider.py`
- [x] 1.2 Write cloud provider unit tests in `backend/tests/test_cloud_provider.py`, and verify via `cd backend && uv run pytest tests/test_cloud_provider.py`

## 2. Interactive SAM-2 Segmentation & Brush Mask Layer

- [x] 2.1 Implement point-click object segmentation endpoint in `backend/app/api/segmentation.py`, and verify via `cd backend && uv run pyright app/api/segmentation.py`
- [x] 2.2 Implement Konva `BrushMaskLayer.tsx` in `frontend/src/features/canvas/` supporting freehand brush mask painting and point selection, and verify via `cd frontend && pnpm tsc --noEmit && npx @biomejs/biome check src/features/canvas`
- [x] 2.3 Write segmentation API tests in `backend/tests/test_segmentation.py`, and verify via `cd backend && uv run pytest tests/test_segmentation.py`

## 3. Multi-Format Single Export & Batch ZIP Export

- [x] 3.1 Implement server-side multi-format composite export and streaming batch ZIP export in `backend/app/api/export.py`, and verify via `cd backend && uv run pyright app/api/export.py`
- [x] 3.2 Write export API integration tests in `backend/tests/test_export.py`, and verify via `cd backend && uv run pytest tests/test_export.py`

## 4. Full App Assembly, Export Modal & End-to-End Verification

- [x] 4.1 Update OpenAPI specification and re-generate frontend TypeScript SDK, and verify via `just gen-api && cd frontend && pnpm tsc --noEmit`
- [x] 4.2 Implement `ExportModal.tsx` and candidate asset drawer in `frontend/src/features/` with format/scale selections and batch ZIP download, and verify via `cd frontend && pnpm tsc --noEmit && npx @biomejs/biome check src`
- [x] 4.3 Run full project verification across backend and frontend, and verify via `just check`
