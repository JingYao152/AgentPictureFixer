# Design: Browser-Side SAM-2 ONNX Real-Time Hover Preview (`add-browser-sam2-onnx-preview`)

## Context

`backend/app/providers/local_cv_adapter.py` already runs the quantized `rembg` SAM ONNX encoder (`_encode_embedding`) returning `image_embedding` (`[1, 256, 64, 64]` float32), `original_size`, `input_size` (`(684, 1024)`), and `transform_matrix` (`3×3`). Transferring raw float32 (`~4.2 MB`) on every click is unnecessary when quantized to `float16` + gzip (`~1.2 MB`) and cached in Redis per image SHA-256.

## Decisions

1. **Compact Wire Format (`float16` + gzip + base64)**:
   - Convert `image_embedding` to IEEE-754 `float16` little-endian bytes and gzip-compress it before storing in Redis (`sam:embedding:{sha256}`, TTL 900s) and returning in JSON (`embedding_b64`).
   - Browser unpacks via native `DecompressionStream("gzip")` (with raw fallback) and a pure-TS `float16ToFloat32` decoder—zero extra npm dependencies required.
2. **Pluggable Browser ONNX Runtime (`OnnxRuntimeBackend`)**:
   - Define a clean TypeScript interface matching `onnxruntime-web` (`InferenceSession.create` + `Tensor` + `session.run`), auto-binding to `globalThis.ort` when loaded via script or bundler.
   - If the runtime or `/api/segmentation/decoder-model` is unavailable, `useSamHoverPreview` transitions cleanly to `fallback` mode so existing server-side `segment-point` clicking works uninterrupted.
3. **Throttled Konva Hover Overlay**:
   - In `CanvasStage.tsx`, when `activeTool === "smart-select"` (or SAM point tool), pass hover canvas coordinates to `useSamHoverPreview`, which throttles inference to `~60ms` and outputs an `HTMLCanvasElement` rendered as a non-listening `<KonvaImage opacity={0.45} listening={false} />` overlay.
