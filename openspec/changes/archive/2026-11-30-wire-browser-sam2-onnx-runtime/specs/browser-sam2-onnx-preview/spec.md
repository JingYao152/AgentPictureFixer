# Delta Specification: `browser-sam2-onnx-preview`

## MODIFIED Requirements

### Requirement: Browser-Side Float16 Decoding and Hover Contour Preview

The frontend SHALL provide a browser SAM ONNX preview pipeline (`samOnnxPreview.ts` and `useSamHoverPreview.ts`) that lazily loads `onnxruntime-web` when selection/brush mode is active (preferring `globalThis.ort` if injected), decodes the gzip-compressed `float16` embedding into `Float32Array`, transforms pointer coordinates using `transform_matrix`, attempts `InferenceSession.create` with `webgpu` and falls back to `wasm` if WebGPU initialization fails, renders a translucent hover mask overlay on the Konva canvas during pointer movement, and surfaces the active preview state (`loading`, `ready`, or `fallback`) in `SelectionToolbar`.

#### Scenario: Decode float16 embedding and transform hover coordinates
- **WHEN** the client receives a valid gzip-compressed float16 embedding and a hover point `(x, y)` inside the layer bounds
- **THEN** the decoder MUST unpack exact `Float32Array` values, project `(x, y)` through `transform_matrix`, and render a non-empty preview overlay when logits exceed threshold

#### Scenario: Graceful fallback when browser ONNX runtime is absent
- **WHEN** no browser ONNX runtime or decoder model is loaded
- **THEN** the hover preview hook MUST report `status="fallback"` without throwing errors, and clicking MUST continue to commit selections via the existing server `segment-point` flow

#### Scenario: Lazy runtime load and WebGPU-to-WASM fallback
- **WHEN** `globalThis.ort` is not pre-injected and the user activates the brush/smart-select tool
- **THEN** `useSamHoverPreview` MUST lazily load `onnxruntime-web` without blocking initial page load, and if `webgpu` session creation rejects, `SamOnnxDecoderClient.create` MUST fall back to `wasm` before reporting `status="fallback"`

#### Scenario: SelectionToolbar displays SAM preview status
- **WHEN** the selection toolbar is active while `samPreviewStatus` is `"loading"`, `"ready"`, or `"fallback"`
- **THEN** `SelectionToolbar` MUST render a compact localized status indicator reflecting whether real-time browser contour preview is loading, ready, or fallen back to server point-click
