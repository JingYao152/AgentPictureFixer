# browser-sam2-onnx-preview Specification

## ADDED Requirements

### Requirement: Cached SAM Image Embedding Endpoint

The system SHALL expose an authenticated `POST /api/sessions/{session_id}/segment-embedding` endpoint accepting `layer_id` that validates session, revision, layer, and asset ownership, computes or retrieves a Redis-cached gzip-compressed `float16` SAM image embedding (`sam:embedding:{sha256}` with TTL), and returns the embedding payload alongside `embedding_shape`, `dtype`, `original_width`, `original_height`, `input_width`, `input_height`, `transform_matrix`, and `cached`. When local SAM encoding is unavailable, the endpoint MUST return `503` with `segment.provider_unavailable`.

#### Scenario: Second embedding request hits Redis cache
- **WHEN** an authenticated owner calls `POST /api/sessions/{session_id}/segment-embedding` twice for the same raster layer asset
- **THEN** the first response MUST return `cached=false` and store the compressed payload in Redis, and the second response MUST return `cached=true` without re-running the encoder

#### Scenario: Missing local CV runtime degrades cleanly
- **WHEN** local SAM dependencies are not installed and a client requests `/segment-embedding`
- **THEN** the API MUST return `503` with error code `segment.provider_unavailable`

### Requirement: Browser-Side Float16 Decoding and Hover Contour Preview

The frontend SHALL provide a browser SAM ONNX preview pipeline (`samOnnxPreview.ts` and `useSamHoverPreview.ts`) that decodes the gzip-compressed `float16` embedding into `Float32Array`, transforms pointer coordinates using `transform_matrix`, executes the ONNX decoder when an ONNX runtime and decoder model are available, and renders a translucent hover mask overlay on the Konva canvas during smart-select pointer movement.

#### Scenario: Decode float16 embedding and transform hover coordinates
- **WHEN** the client receives a valid gzip-compressed float16 embedding and a hover point `(x, y)` inside the layer bounds
- **THEN** the decoder MUST unpack exact `Float32Array` values, project `(x, y)` through `transform_matrix`, and render a non-empty preview overlay when logits exceed threshold

#### Scenario: Graceful fallback when browser ONNX runtime is absent
- **WHEN** no browser ONNX runtime or decoder model is loaded
- **THEN** the hover preview hook MUST report `status="fallback"` without throwing errors, and clicking MUST continue to commit selections via the existing server `segment-point` flow
