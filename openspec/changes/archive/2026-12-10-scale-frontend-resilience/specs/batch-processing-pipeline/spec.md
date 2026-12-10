## MODIFIED Requirements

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

## ADDED Requirements

### Requirement: Pluggable Presigned URL Batch Upload Strategy Contract

Batch asset upload SHALL be abstracted behind an `AssetUploadStrategy` interface (`upload(file, { signal }) => Promise<AssetResponse>`) with a default `directMultipartUploadStrategy` targeting the existing multipart upload endpoint and a `createPresignedUploadStrategy` extension hook reserving two-phase Presigned URL uploads.

#### Scenario: Default upload strategy preserves direct multipart upload compatibility
- **WHEN** `BatchStudioPage` uploads a validated image using the default `AssetUploadStrategy`
- **THEN** it MUST invoke the existing multipart upload endpoint with the active `AbortSignal` and return the uploaded `AssetResponse`
