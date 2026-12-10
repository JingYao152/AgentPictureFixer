# batch-processing-pipeline Specification

## ADDED Requirements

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

The frontend SHALL provide a protected `/batch` route linked from Workspace navigation supporting multi-file upload (up to 20 images), visual pipeline step configuration, live SSE progress updates per image, cancellation, and one-click ZIP download.

#### Scenario: Configure pipeline and track live batch progress
- **WHEN** a user uploads images on `/batch`, selects pipeline steps, and clicks Start Batch
- **THEN** the UI MUST submit `POST /api/batch-jobs`, connect to `/api/batch-jobs/{id}/events`, display per-item status/progress, and enable ZIP export once succeeded outputs exist
