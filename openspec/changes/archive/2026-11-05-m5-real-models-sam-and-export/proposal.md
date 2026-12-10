## Why

Transitioning the AI Photo Studio from offline architecture simulation into a production-grade commercial product requires connecting live generative vision model APIs (Codex Magpie GPT-Image / `gpt-image-2`), providing interactive object segmentation through SAM-2 point-click and freehand brush masking, and delivering high-resolution multi-format and batch ZIP export pipelines for commercial workflows.

## What Changes

- **Live CloudAPIProvider Integration**: Implement `CloudAPIProvider` inheriting from `BaseVisionProvider` connecting to Codex Magpie / OpenAI-compatible endpoints (`https://chatgpt.com/backend-api/codex`, key `{{SECRET_uvde7m48}}`, model `gpt-image-2`) for real text-to-image synthesis, with automatic fallback to `MockVisionProvider` when unconfigured or offline.
- **Interactive Segmentation & Brush Mask Layer**:
  - Backend: `POST /api/sessions/{session_id}/segment-point` taking click coordinates `(x, y)` and layer reference to generate a binary mask asset for localized editing.
  - Frontend: `BrushMaskLayer.tsx` on the Konva canvas supporting freehand brush mask painting (adjustable brush radius, eraser mode, marching ants contour preview) and click-to-segment.
- **Multi-Format & Batch ZIP Export Pipeline**:
  - Single composite export: `POST /api/sessions/{session_id}/export` supporting PNG, JPEG, and WebP at 1x, 2x, and 4x scale.
  - Batch packaging: `POST /api/sessions/{session_id}/export-batch` bundling up to 20 assets or revision history states into a downloadable ZIP archive streamed with `StreamingResponse`.
- **Frontend Export Modal & Candidate Asset Drawer**: Interactive Apple HIG modal in `frontend/src/features/export/ExportModal.tsx` and candidate asset selection drawer in `frontend/src/features/canvas/CandidateDrawer.tsx`.

## Capabilities

### New Capabilities

- `cloud-models-sam-and-export`: Defines live cloud vision provider integration (Codex Magpie GPT-Image), interactive SAM-2 point-click and brush selection masking, and multi-format single/batch ZIP export delivery.

### Modified Capabilities

*(None)*

## Impact

- **Backend Architecture**: Introduces `backend/app/providers/cloud_provider.py`, `backend/app/api/export.py`, and `backend/app/api/segmentation.py`.
- **Dependencies**: Leverages existing `httpx`, `pyvips`, and standard library `zipfile`.
- **Frontend UI**: Adds `features/export/ExportModal.tsx`, `features/canvas/BrushMaskLayer.tsx`, and candidate asset selector.
