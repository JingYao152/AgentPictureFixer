## MODIFIED Requirements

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
