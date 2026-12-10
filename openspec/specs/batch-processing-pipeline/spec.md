# batch-processing-pipeline Specification

## Purpose
Defines multi-image batch processing pipelines, ARQ job execution, Brand Kit logo compositing, progress streaming, and batch ZIP export.

## Requirements

### Requirement: Batch Job Creation and Validation

The system SHALL expose `POST /api/batch-jobs` accepting 1 to 20 owned `asset_ids` and 1 to 5 ordered pipeline steps (`remove_background`, `replace_background`, `apply_style_preset`, `adjust_color`, `resize_aspect`, `upscale`). Requests with 0 assets MUST fail with `400` (`batch.empty`); requests with more than 20 assets MUST fail with `400` (`batch.too_large`); requests referencing unowned or missing assets MUST fail with `404` (`asset.not_found`). Valid requests SHALL persist a `BatchJob` and `BatchJobItem` rows, enqueue an ARQ batch job, and return `202 Accepted`.

#### Scenario: Reject batch exceeding 20 images
- **WHEN** an authenticated client submits 21 asset IDs to `POST /api/batch-jobs`
- **THEN** the API MUST reject the request with `400` and error code `batch.too_large`

#### Scenario: Create and enqueue a valid batch job
- **WHEN** an authenticated client submits 3 owned assets with `[remove_background, apply_style_preset(japanese-fresh)]`
- **THEN** the API MUST return `202`, create 1 `BatchJob` and 3 `BatchJobItem` records in `queued` status, and enqueue `execute_batch_job`

### Requirement: Fault-Isolated Asynchronous Execution and Live SSE Progress

The ARQ worker SHALL execute `execute_batch_job` across all queued items, applying each pipeline step in order, saving the resulting output `Asset`, and publishing per-item and batch-level events to Redis Pub/Sub channel `batch:{batch_id}:events`. Failure of one item MUST NOT abort other items; the batch terminal status MUST be `completed` (0 failed), `partial_failed` (some succeeded, some failed), `failed` (all failed), or `cancelled`. `GET /api/batch-jobs/{batch_id}/events` SHALL subscribe before replaying the current database snapshot.

#### Scenario: One failing item does not block remaining items
- **WHEN** item 2 fails due to missing storage bytes while items 1 and 3 succeed
- **THEN** item 2 MUST record `status="failed"` with an error message, items 1 and 3 MUST record `status="succeeded"` with `output_asset_id`, and the batch MUST finish with `status="partial_failed"`

### Requirement: Batch Cancellation and ZIP Export

The system SHALL expose `POST /api/batch-jobs/{batch_id}/cancel` to mark remaining queued items as `cancelled` and `GET /api/batch-jobs/{batch_id}/export-zip` to stream a ZIP archive containing all `succeeded` item outputs (named deterministically from source filenames) plus a `manifest.json` summarizing succeeded and failed items. Exporting a batch with zero succeeded items MUST return `400` (`batch.no_outputs`).

#### Scenario: Export ZIP from a partially failed batch
- **WHEN** an authenticated owner calls `GET /api/batch-jobs/{batch_id}/export-zip` on a `partial_failed` batch with 2 succeeded and 1 failed item
- **THEN** the response MUST return `application/zip` containing 2 output PNG files and a `manifest.json` listing all 3 items and the failure reason

### Requirement: Batch Studio UI

The frontend SHALL provide a protected `/batch` route linked from Workspace navigation supporting multi-file upload (up to 20 images), visual pipeline step configuration, live SSE progress updates per image, cancellation, and one-click ZIP download. `BatchStudioPage` SHALL parse SSE `evt.data` directly to incrementally update `activeBatch` (`item_id`, `progress`, `status`, `completed_items`, `failed_items`), issuing full `GET /api/batch-jobs/{batch_id}` fetches only on initial entry, terminal states, or malformed-payload fallback throttled to `500ms` and guarded by an `AbortController`. Selected files MUST be validated client-side (`<= 20MB`, MIME in `image/png`, `image/jpeg`, `image/webp`) and uploaded through a 3-concurrency pool with `AbortController`, `isMountedRef`, and immediate `ObjectURL` cleanup on unmount. Batch ZIP export MUST defer `URL.revokeObjectURL(url)` by `60_000ms` after `a.click()`.

#### Scenario: Configure pipeline and track live batch progress
- **WHEN** a user uploads images on `/batch`, selects pipeline steps, and clicks Start Batch
- **THEN** the UI MUST submit `POST /api/batch-jobs`, connect to `/api/batch-jobs/{id}/events`, display per-item status/progress, and enable ZIP export once succeeded outputs exist

#### Scenario: High-frequency item progress events update UI without HTTP read amplification
- **WHEN** a 20-image batch job emits 100 `item_progress` and `item_completed` SSE events with valid JSON payloads
- **THEN** `BatchStudioPage` MUST patch `activeBatch` items and counters from `evt.data` and issue zero intermediate `GET /api/batch-jobs/{batch_id}` requests until a terminal event arrives

#### Scenario: Malformed SSE payload triggers throttled abortable fallback refresh
- **WHEN** multiple malformed or incomplete SSE events arrive within `500ms`
- **THEN** `BatchStudioPage` MUST throttle fallback `GET /api/batch-jobs/{batch_id}` calls to at most once per `500ms` and abort any in-flight fallback request on batch change or unmount

#### Scenario: Oversized or unsupported files are rejected before network upload
- **WHEN** a user selects a `25MB` PNG and an `application/pdf` file alongside a valid `2MB` JPEG
- **THEN** the invalid files MUST be rejected client-side with localized feedback and only the valid JPEG MUST be uploaded

#### Scenario: Concurrent upload pool caps in-flight requests at 3
- **WHEN** a user selects 10 valid images for batch upload
- **THEN** at most 3 upload requests MUST be in flight simultaneously

#### Scenario: Unmounting Batch Studio aborts in-flight uploads and revokes ObjectURLs
- **WHEN** the user navigates away from `/batch` while uploads are in flight
- **THEN** `AbortController` MUST abort remaining uploads, `isMountedRef` MUST skip post-unmount state updates, and transient `ObjectURL`s MUST be revoked immediately

#### Scenario: Exported ZIP ObjectURL remains valid for 60 seconds after download click
- **WHEN** the user clicks Export ZIP and the blob download is triggered
- **THEN** `URL.revokeObjectURL` MUST NOT be called synchronously immediately after `a.click()`
- **AND** `URL.revokeObjectURL` MUST be invoked automatically after `60_000ms`

#### Scenario: Multiple ZIP exports schedule independent deferred cleanup
- **WHEN** the user exports two different batch ZIP archives in succession
- **THEN** each created ObjectURL MUST be revoked after its own `60_000ms` grace window without prematurely revoking the other

### Requirement: Marketing Template Pipeline Preset in Batch Studio

The Batch Studio UI (`/batch`) SHALL allow users to select any built-in or custom marketing template (or arrive via `/batch?templateId=<id>`) to prefill the batch job title and ordered `BatchStepSpec` pipeline steps before submitting `POST /api/batch-jobs`.

#### Scenario: Apply marketing template preset inside Batch Studio
- **WHEN** a user selects a marketing template in `/batch` (or navigates with `?templateId=<id>`)
- **THEN** the Batch Studio MUST populate the pipeline steps and job title from the template's `batch_steps` while still allowing the user to customize steps before starting the batch

### Requirement: Theme-Tokenized Batch Status Badges

The Batch Studio UI SHALL render batch job and item status indicators using the shared `StatusPill` component mapped to Apple HIG CSS tokens rather than hardcoded dark-mode Tailwind palette classes, preserving semantic icons, loading spin animations, and localized status labels.

#### Scenario: Render status badges across batch states
- **WHEN** `BatchStudioPage` displays jobs or items in `succeeded`, `failed`, `running`, `cancelled`, or `pending` states
- **THEN** each badge MUST render through `StatusPill` using semantic CSS token tones (`success`, `danger`, `info`, `neutral`) with its corresponding icon and localized label

### Requirement: Modular Pipeline Configuration and Layout-Decoupled Progress Panel

Batch Studio SHALL encapsulate pipeline configuration in `BatchPipelineConfigSection` and keep `BatchProgressPanel` free of hardcoded parent grid column classes (`lg:col-span-5`), delegating grid layout sizing to `BatchStudioPage`.

#### Scenario: Mount BatchProgressPanel inside parent grid
- **WHEN** `BatchProgressPanel` is rendered without an explicit `className`
- **THEN** its root element MUST NOT hardcode `lg:col-span-5`, allowing the parent layout to control column span via `className`

### Requirement: Accessible Localized Thumbnail Removal in Batch Upload

The per-image remove button in `BatchUploadSection` SHALL use a localized `aria-label` (`batch.removeImage`) and become visible on keyboard focus (`focus-visible:opacity-100`).

#### Scenario: Focus thumbnail remove button with keyboard
- **WHEN** a user focuses a thumbnail remove button in `BatchUploadSection`
- **THEN** the button MUST display at full opacity (`focus-visible:opacity-100`) and expose a localized `aria-label` containing the file name

### Requirement: Brand Kit Style and Logo Consistency in Batch Processing Pipeline
`BatchJob` (migration `0015_brand_kit_and_batch_logo.py`) and batch schemas SHALL persist `brand_kit_id` (`ON DELETE SET NULL`) and `apply_brand_logo: Boolean` (`NOT NULL`, `server_default=false`). `batch_svc.run_batch_job` SHALL filter stale `reference_asset_ids`, append `brand_kit.style_prompt` to `replace_background`, and composite `logo_asset_id` when `apply_brand_logo=true`.

#### Scenario: Batch job applies Brand Kit style prompt and optional logo consistently
- **WHEN** an authenticated user submits a `BatchJob` with `brand_kit_id` (`style_prompt="Nordic pastel daylight aesthetic"`) and `apply_brand_logo=true`
- **THEN** `batch_jobs` MUST persist both `brand_kit_id` and `apply_brand_logo=true`, every processed item MUST receive the style prompt appended to `replace_background`, and succeeded outputs MUST composite the brand logo.

#### Scenario: Batch job rejects unowned Brand Kit
- **WHEN** a client submits `POST /api/batch-jobs` referencing a `brand_kit_id` that does not exist or belongs to another user
- **THEN** the API MUST reject the request with `404` and error code `brand_kit.not_found`.

### Requirement: Accessible Pipeline Step Removal Controls
Every icon-only step removal button inside `BatchPipelineConfigSection.tsx` SHALL carry a localized `aria-label` so screen readers and keyboard users can identify the action unambiguously.

#### Scenario: Screen reader inspects batch pipeline step removal button
- **WHEN** `BatchPipelineConfigSection` renders one or more pipeline steps
- **THEN** each step's delete button MUST have a non-empty localized `aria-label`.

### Requirement: Pluggable Presigned URL Batch Upload Strategy Contract

Batch asset upload SHALL be abstracted behind an `AssetUploadStrategy` interface (`upload(file, { signal }) => Promise<AssetResponse>`) with a default `directMultipartUploadStrategy` targeting the existing multipart upload endpoint and a `createPresignedUploadStrategy` extension hook reserving two-phase Presigned URL uploads.

#### Scenario: Default upload strategy preserves direct multipart upload compatibility
- **WHEN** `BatchStudioPage` uploads a validated image using the default `AssetUploadStrategy`
- **THEN** it MUST invoke the existing multipart upload endpoint with the active `AbortSignal` and return the uploaded `AssetResponse`
