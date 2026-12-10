# vlm-canvas-observation Specification

## Purpose

Enables the planning agent to observe the rendered canvas thumbnail, active selection overlay, and deterministic pyvips image diagnostics so edits are grounded in actual visual state.

## Requirements

### Requirement: Bounded Canvas Thumbnail Rendering with Selection Overlay
For non-empty `LayerDocument` canvases, the system SHALL render a composite JPEG thumbnail with longest edge `<= 768px` using export rendering semantics, overlaying a semi-transparent highlight when `include_selection` is true and an active mask exists. Rendered thumbnails and `ImageDiagnostics` SHALL be co-cached in Redis keyed by `(revision_id, mask_asset_id)` with a 1800-second TTL. Empty documents SHALL skip thumbnail rendering.

#### Scenario: Non-empty canvas produces bounded cached thumbnail
- **WHEN** the observation service renders a 2048x1024 document
- **THEN** the output JPEG MUST have longest edge 768px and subsequent requests for the same `(revision_id, mask_asset_id)` within 1800 seconds MUST hit the Redis cache for both thumbnail and `ImageDiagnostics`.

#### Scenario: Active selection is visually highlighted on thumbnail
- **WHEN** `include_selection` is true and a selection mask is committed for the current revision
- **THEN** the rendered thumbnail MUST visually highlight the masked region so the planning model can locate the selection spatially.

#### Scenario: Empty canvas skips rendering
- **WHEN** the document has zero layers
- **THEN** the observation service MUST skip thumbnail rendering and return no image attachment.

### Requirement: Deterministic Image Diagnostics Extraction
Alongside the thumbnail, the system SHALL compute deterministic `ImageDiagnostics` using `pyvips` and layer geometry: mean luminance, luminance standard deviation, highlight clipping percentage (`> 0.98`), shadow clipping percentage (`< 0.02`), per-channel RGB means, sharpness score, and text layout issues (canvas boundary overflow and low foreground-to-background luminance contrast `< 2.5` for visible text layers, accounting for layer rotation).

#### Scenario: Overexposed image reports highlight clipping
- **WHEN** an image contains a large region of pixels above 0.98 luminance
- **THEN** `ImageDiagnostics.highlight_clip_pct` MUST reflect the clipped pixel ratio.

#### Scenario: Rotated or shifted text outside canvas is flagged
- **WHEN** a visible text layer's transformed bounding box extends outside `[0, canvas_width] x [0, canvas_height]`
- **THEN** `ImageDiagnostics.text_layout_issues` MUST report an out-of-bounds issue naming that layer.

### Requirement: Multimodal Context Assembly and Two-Stage Fallback
When `planner_vision_enabled` is true and a thumbnail is available, the planner SHALL attach the current canvas thumbnail and `ImageDiagnostics` summary only to the latest user turn while stripping images from earlier turns. When a separate `vlm_model` is configured, the system SHALL asynchronously obtain a cached or live objective visual description via `await describe_canvas_with_vlm(...)` before invoking `await planner.ainvoke(...)`.

#### Scenario: Historical turns strip prior images
- **WHEN** assembling a multi-turn prompt with 5 prior turns
- **THEN** only the current turn MUST carry an image attachment, and earlier turns MUST remain text-only.

#### Scenario: Two-stage VLM fallback produces visual context
- **WHEN** `vlm_model` is configured separately from `planner_model`
- **THEN** the system MUST asynchronously summarize the thumbnail via `await describe_canvas_with_vlm(...)` (checking the short-TTL Redis cache first) before invoking `await planner.ainvoke(...)` with bound tool schemas.

### Requirement: Co-Cached Diagnostics and Batched Asset Loading
`vision_observe_svc` SHALL store serialized `ImageDiagnostics` alongside `thumbnail_b64` in Redis with a 1800-second TTL, returning complete cached observations without querying `Asset` rows, reading storage, or re-running `pyvips`. On cache miss, `_load_asset_bytes_by_id` SHALL batch-query `Asset` rows via `WHERE id IN (...)`, release the DB transaction before storage I/O when requested, and load storage bytes concurrently.

#### Scenario: Cache hit returns co-cached thumbnail and diagnostics with zero DB or storage I/O
- **WHEN** `observe_canvas` is called for a `(revision_id, mask_asset_id)` whose Redis entry already stores both `thumbnail_b64` and `diagnostics`
- **THEN** `observe_canvas` MUST return the cached `CanvasObservation` with `cached=True` and populated `diagnostics` without querying the `Asset` table, reading object storage, or invoking `analyze_image_diagnostics`.

#### Scenario: Cache miss loads multi-layer assets with one batched SQL query
- **WHEN** `observe_canvas` misses the Redis cache on a document referencing 5 distinct raster assets
- **THEN** `_load_asset_bytes_by_id` MUST execute a single `WHERE id IN (...)` query instead of 5 separate `db.get` calls, commit before storage I/O when requested, and write both `thumbnail_b64` and `diagnostics` to Redis with TTL 1800s.

### Requirement: Downsampled Async Region Grounding
`region_grounding.ground_region` SHALL be a native `async def` coroutine using `LLMClientFactory` (`await model.ainvoke(...)`) that downsamples input images via `pyvips` in `asyncio.to_thread` to longest edge `<= 1024px` and JPEG `Q=80` before base64 encoding.

#### Scenario: High-resolution source image is downsampled before VLM grounding
- **WHEN** `await ground_region(image_bytes, "red coffee mug")` receives a 4000x3000 PNG image
- **THEN** the service MUST resize the image via `pyvips` to longest edge `<= 1024px` (1024x768) and encode it as JPEG `Q=80` before base64-encoding the `image_url` payload sent to `await model.ainvoke(...)`.

#### Scenario: Small source image preserves dimensions while encoding JPEG Q=80
- **WHEN** `await ground_region(image_bytes, "logo")` receives a 640x480 image
- **THEN** the service MUST NOT upscale the image beyond its original dimensions and MUST still return a validated normalized bounding box `(x0, y0, x1, y1)` in `[0.0, 1.0]`.

### Requirement: Short-TTL Objective VLM Description Cache
`describe_canvas_with_vlm` SHALL produce an objective visual summary of the canvas thumbnail and cache it in Redis for 600 seconds keyed by revision/content hash, mask identifier, and model identifier so repeated turns or retries on the same revision skip redundant VLM RTTs.

#### Scenario: Repeated observation of unchanged revision hits VLM description cache
- **WHEN** `await describe_canvas_with_vlm(...)` is called twice for the same canvas revision and model within 600 seconds
- **THEN** the second call MUST return the cached description from Redis without issuing another `vlm.ainvoke(...)` network request.

#### Scenario: Redis cache failure degrades cleanly to live async VLM call
- **WHEN** Redis is unavailable during `describe_canvas_with_vlm`
- **THEN** the service MUST fall back to `await vlm.ainvoke(...)` via `LLMClientFactory` without raising an unhandled cache exception.
