# browser-sam2-onnx-preview Specification

## Purpose
Defines browser-side SAM-2 ONNX hover segmentation preview, lazy WASM/ONNX runtime loading, embedding caching, and graceful click-mode fallback.

## Requirements

### Requirement: Cached SAM Image Embedding Endpoint

The system SHALL expose an authenticated `POST /api/sessions/{session_id}/segment-embedding` endpoint accepting `layer_id` that validates session, revision, layer, and asset ownership, computes or retrieves a Redis-cached gzip-compressed `float16` SAM image embedding (`sam:embedding:v2:{sha256}` / `sam:embedding:{sha256}` with TTL), and returns the embedding payload alongside `embedding_shape`, `dtype`, `original_width`, `original_height`, `input_width`, `input_height`, `transform_matrix`, and `cached`. When `SAM_REMOTE_URL` is configured, the service SHALL delegate uncached embedding computation over HTTP (`POST {SAM_REMOTE_URL}/v1/sam/embedding` with optional `Authorization: Bearer {SAM_REMOTE_API_KEY}`) without requiring local `onnxruntime` or `rembg` packages in the API process. When neither remote nor local SAM encoding is available, the endpoint MUST return `503` with `segment.provider_unavailable`.

#### Scenario: Second embedding request hits Redis cache
- **WHEN** an authenticated owner calls `POST /api/sessions/{session_id}/segment-embedding` twice for the same raster layer asset
- **THEN** the first response MUST return `cached=false` and store the compressed payload in Redis, and the second response MUST return `cached=true` without re-running the encoder

#### Scenario: Missing local CV runtime degrades cleanly
- **WHEN** neither `SAM_REMOTE_URL` nor local SAM dependencies are available and a client requests `/segment-embedding`
- **THEN** the API MUST return `503` with error code `segment.provider_unavailable`

#### Scenario: Remote SAM service computes uncached embedding without local CV dependencies
- **WHEN** `SAM_REMOTE_URL` is configured and local `onnxruntime`/`rembg` packages are unavailable in the API process
- **THEN** `POST /api/sessions/{session_id}/segment-embedding` MUST fetch the compressed `float16` embedding payload from `{SAM_REMOTE_URL}/v1/sam/embedding`, cache it in Redis, and return `200` with `cached=false` on the first request and `cached=true` on subsequent requests

#### Scenario: Remote SAM service failure degrades cleanly to 503
- **WHEN** `SAM_REMOTE_URL` is configured and the upstream remote SAM service returns an HTTP error or times out
- **THEN** `POST /api/sessions/{session_id}/segment-embedding` MUST return `503` with error code `segment.provider_unavailable` so the browser editor falls back cleanly to click-mode segmentation

### Requirement: Browser-Side Float16 Decoding and Hover Contour Preview

The frontend SHALL provide a browser SAM ONNX preview pipeline (`samOnnxPreview.ts` and `useSamHoverPreview.ts`) that lazily loads `onnxruntime-web` when selection/brush mode is active (preferring `globalThis.ort` if injected), decodes the gzip-compressed `float16` embedding into `Float32Array`, transforms pointer coordinates using `transform_matrix`, attempts `InferenceSession.create` with `webgpu` and falls back to `wasm` if WebGPU initialization fails, renders a translucent hover mask overlay on the Konva canvas during pointer movement, and surfaces the active preview state (`loading`, `ready`, or `fallback`) in `SelectionToolbar`. `SamOnnxDecoderClient` SHALL reuse constant input tensors (`maskInput`, `hasMaskInput`, `origImSize`, `pointLabels`), copy output logits into an owned `Float32Array` while calling `dispose()` on per-call input and all output tensors inside `try...finally`, and release `embeddingTensor`, constant tensors, and `session` in `dispose()`. `renderMaskLogitsToCanvas` SHALL accept an optional reusable `HTMLCanvasElement` and render in place, and both `useSamHoverPreview` (`segment-embedding`) and `useEditorSelection` (`segment-point`) SHALL attach an `AbortController` signal to abort superseded or unmounted requests while silently ignoring `AbortError`.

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

#### Scenario: Hover inference disposes transient input and output tensors even on error
- **WHEN** `decodeHoverPoint` runs during pointer hover and `session.run` succeeds or throws
- **THEN** `pointCoords.dispose()` and `dispose()` on all returned output tensors MUST be invoked inside `finally`
- **AND** the returned `logits` MUST be an independent `Float32Array` copy unaffected by output tensor disposal

#### Scenario: Client disposal releases embedding and reusable constant tensors
- **WHEN** `SamOnnxDecoderClient.dispose()` is called on layer switch or unmount
- **THEN** `embeddingTensor.dispose()`, `maskInput.dispose()`, `hasMaskInput.dispose()`, `origImSize.dispose()`, `pointLabels.dispose()`, and `session.release()` MUST all be invoked

#### Scenario: Hover rendering reuses offscreen canvas across frames
- **WHEN** `useSamHoverPreview` renders consecutive hover mask frames for the active layer
- **THEN** `renderMaskLogitsToCanvas` MUST reuse the same offscreen `HTMLCanvasElement` instance across frames instead of creating a new element per hover event

#### Scenario: Rapid SAM point clicks abort previous in-flight segment-point request
- **WHEN** the user clicks a second SAM segmentation point while the first `segment-point` request is pending
- **THEN** the previous request's `AbortController` MUST be aborted immediately and the resulting `AbortError` MUST NOT display an error toast

#### Scenario: Layer switch or unmount aborts pending segment-embedding request
- **WHEN** the user switches active layers or unmounts the editor while a `segment-embedding` request is pending
- **THEN** `useSamHoverPreview` MUST abort the pending request's `AbortController` immediately and ignore the resulting `AbortError`
