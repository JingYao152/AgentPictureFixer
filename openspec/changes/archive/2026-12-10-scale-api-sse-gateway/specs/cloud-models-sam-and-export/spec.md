# Delta Specification: `cloud-models-sam-and-export`

## MODIFIED Requirements

### Requirement: High-Resolution Composite & Multi-Format Single Export

The system SHALL provide `POST /api/sessions/{session_id}/export` to render the active document into `png`, `jpeg`, `webp`, or layered `psd` at 1x/2x/4x scale, loading layer assets via one `IN (...)` query and bounded concurrent storage reads (`Semaphore(8)`) outside DB transactions. Non-upscaled exports return binary bytes directly, while `ai_upscale` (`2x` | `4x`) requests validate pixel limits (`422`) and enqueue an ARQ async job returning HTTP `202 Accepted`.

#### Scenario: High-resolution PNG export at 2x scale

- **WHEN** a client posts an export request with format `png` and scale `2.0` (with `ai_upscale="none"`)
- **THEN** the system MUST batch-load layer assets via `IN (...)` + `Semaphore(8)` outside DB transactions, render all visible layers with adjustments at 2x scale, and stream the PNG binary with download headers.

#### Scenario: JPEG export with quality compression

- **WHEN** a client posts an export request with format `jpeg` and quality `85`
- **THEN** the system MUST flatten transparent layers against a white background, compress to JPEG at 85% quality, and return HTTP 200 with `image/jpeg`.

#### Scenario: Layered PSD export preserves multi-layer structure

- **WHEN** a client posts an export request with format `psd` on a document containing a background layer, a subject layer, and a text layer
- **THEN** the system MUST return HTTP 200 with `image/vnd.adobe.photoshop` and a valid `.psd` binary containing all three named layers with matching visibility and opacity.

#### Scenario: Frontend single export download trigger

- **WHEN** a user initiates export from the frontend `ExportModal`
- **THEN** the client application MUST invoke `POST /api/sessions/{session_id}/export` and trigger a native file download of the received binary payload (or download from the completed async job when `202` is returned).

#### Scenario: Color adjustments are applied on export

- **WHEN** a layer has non-zero color adjustments and is exported
- **THEN** the exported pixels MUST reflect the same adjustments as the canvas with mean absolute RGB delta `<= 2/255` (max per-channel error `<= 4/255`).

#### Scenario: Transform fidelity

- **WHEN** a layer is rotated, flipped, or has opacity below 1.0
- **THEN** the exported composite MUST apply the same rotation, flip, and opacity.

#### Scenario: Text layer export

- **WHEN** the document contains a visible text layer
- **THEN** the exported composite MUST render the text with its configured font, size, color, and position.

#### Scenario: AI-upscaled export runs asynchronously via ARQ

- **WHEN** a client posts an export request with `ai_upscale="2x"` or `"4x"` within pixel limits
- **THEN** the API MUST validate pixel budgets upfront, enqueue `execute_export_composite_job` on ARQ, and return HTTP `202 Accepted` with `job_id` and `poll_url` without blocking an API worker.

### Requirement: Batch Packaging and Streaming ZIP Export

`POST /api/sessions/{session_id}/export-batch` (up to 20 items) SHALL validate inputs in a short DB transaction and enqueue an ARQ async job returning HTTP `202 Accepted` instead of blocking the event loop. Both session batch exports and `GET /api/batch-jobs/{batch_id}/export-zip` SHALL batch-load `Asset` rows via `IN (...)`, fetch bytes with `Semaphore(8)` outside DB transactions, package with `ZIP_STORED` or `zipstream-ng`, include `manifest.json`, and expose `X-Batch-Failed-Count`.

#### Scenario: Export 4 candidate images in ZIP archive

- **WHEN** a client requests a batch export of 4 generated candidate assets
- **THEN** the API MUST enqueue the ARQ batch export job (`202 Accepted`) and the worker MUST package the 4 image files using `ZIP_STORED` (or streaming ZIP) plus `manifest.json` downloadable as `application/zip`.

#### Scenario: Limit batch count to maximum 20 items

- **WHEN** a client submits more than 20 asset IDs for batch export
- **THEN** the endpoint MUST reject the request with HTTP 400 Bad Request before enqueueing any job.

#### Scenario: Batch items use the same fidelity path

- **WHEN** a batch export includes composited revisions
- **THEN** each exported image MUST satisfy the same fidelity rules as a single export.

#### Scenario: Partial failure is reported, not hidden

- **WHEN** one requested item cannot be rendered but others succeed
- **THEN** the ZIP MUST contain the successful items and a manifest entry identifying the failed item and its reason
- **AND** the download response MUST carry `X-Batch-Failed-Count` matching the manifest
- **AND** the client MUST show a partial-failure notice.

#### Scenario: Total failure returns no archive

- **WHEN** every requested item fails to render
- **THEN** the export job MUST fail with a stable localizable error and MUST NOT produce an empty or misleading ZIP.

### Requirement: Selection State Persistence and Agent Handoff

The system SHALL persist active selection state and history in Cache Redis using atomic Redis Lua scripts for `commit`, `undo`, `redo`, and `clear` so concurrent clicks or brush strokes cannot lose updates. Selection undo and redo SHALL operate without mutating the layer document, and mask-accepting Agent tools SHALL consume the active selection when no explicit mask is supplied.

#### Scenario: Selection survives refresh

- **WHEN** the user reloads the editor with an active selection
- **THEN** the selection overlay and its mask MUST be restored for the current revision.

#### Scenario: Selection undo and redo

- **WHEN** the user undoes a brush stroke or a point-click selection
- **THEN** the Lua script MUST atomically restore the previous selection without changing any layer, adjustment, or document history entry.

#### Scenario: Agent consumes the active selection

- **WHEN** the user asks the Agent to erase or replace the selected region without providing a mask
- **THEN** the dispatched tool run MUST use the active selection mask.

#### Scenario: Selection bound to a revision

- **WHEN** the user switches to a different revision
- **THEN** the selection MUST resolve to that revision's stored selection, or be empty if none exists.

#### Scenario: Concurrent selection commits preserve atomic history integrity

- **WHEN** two selection `commit` operations execute concurrently for the same `(session_id, revision_id)`
- **THEN** the Redis Lua script MUST execute each read-modify-write atomically so neither history entry is lost and the TTL is refreshed atomically.

## ADDED Requirements

### Requirement: Static and Offloaded SAM ONNX Decoder Model Delivery

`GET /api/sessions/segmentation/decoder-model` SHALL NOT read the ONNX binary into Python process memory via `read_bytes()`. When `SAM_DECODER_CDN_URL` is configured, it SHALL return HTTP `302 Found` to the static Nginx/CDN URL; locally it SHALL stream via `FileResponse` or `X-Accel-Redirect`.

#### Scenario: Production ONNX decoder request redirects to CDN or Nginx static asset

- **WHEN** `SAM_DECODER_CDN_URL` is configured and an authenticated client requests `GET /api/sessions/segmentation/decoder-model`
- **THEN** the API MUST return HTTP `302 Found` with `Location` pointing to the configured static/CDN URL without reading file bytes into Python memory.

#### Scenario: Local ONNX decoder request streams via FileResponse

- **WHEN** `SAM_DECODER_CDN_URL` is unset and a local decoder `.onnx` file exists
- **THEN** the API MUST stream the binary using `FileResponse` (or `X-Accel-Redirect`) with `application/octet-stream` and `Cache-Control` headers.
