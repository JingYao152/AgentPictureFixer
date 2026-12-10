## ADDED Requirements

### Requirement: Multi-Queue ARQ Workload Isolation
The worker subsystem SHALL partition jobs across four ARQ `WorkerSettings` classes with explicit `queue_name` attributes: `q:io_cloud` (`max_jobs=100` default), `q:local_cv` (`max_jobs` in `1`–`2`), `q:batch_item`, and `q:control`. Worker `startup`/`shutdown` SHALL call `configure_pyvips_runtime()` and `ctx["storage"].startup()/shutdown()` (when present), resolve cache Redis via `get_cache_redis_client` fallback, and run storage I/O outside DB transactions.

#### Scenario: Cloud I/O and local CV run in isolated queues
- **WHEN** the specialized worker settings classes are inspected or started
- **THEN** `CloudIOWorkerSettings` MUST set `queue_name = "q:io_cloud"` (`max_jobs=100` default), `LocalCVWorkerSettings` MUST set `queue_name = "q:local_cv"` (`max_jobs` in `1`–`2`), `BatchItemWorkerSettings` MUST set `queue_name = "q:batch_item"`, and `ControlWorkerSettings` MUST set `queue_name = "q:control"` running `verify_plan_job` and `recover_plans`.

#### Scenario: Object storage I/O and lifecycle hooks run safely
- **WHEN** a worker starts, executes a handler that reads or writes object storage, and shuts down
- **THEN** `startup` MUST invoke `configure_pyvips_runtime()` and `ctx["storage"].startup()` (if defined), any active DB transaction MUST commit before storage I/O begins, and `shutdown` MUST invoke `ctx["storage"].shutdown()` (if defined).

### Requirement: Asynchronous Export Worker Jobs
The worker subsystem SHALL register `execute_export_composite_job` on `q:io_cloud` and `execute_export_batch_zip_job` on `q:batch_item` (plus the unified `WorkerSettings`). Both handlers SHALL track status in Redis under `export:job:{job_id}` (`queued` -> `running` -> `completed` or `failed`) with progress and output metadata, and SHALL stream encoded export artifacts to `ctx["storage"]` outside open database transactions.

#### Scenario: Composite export job updates Redis status and writes to storage
- **WHEN** `execute_export_composite_job` runs for a valid session revision
- **THEN** it MUST release its DB transaction before rendering/uploading, stream the rendered composite to `ctx["storage"]`, and update `export:job:{job_id}` to `completed` with `storage_key`, `mime_type`, and `file_size`.

#### Scenario: Batch ZIP export job packs succeeded items and streams archive
- **WHEN** `execute_export_batch_zip_job` runs for a batch with succeeded items
- **THEN** it MUST read item keys in a short DB transaction, stream item outputs into a ZIP archive uploaded to `ctx["storage"]`, clean up temporary files, and update `export:job:{job_id}` monotonically to `completed` (or `failed` with a safe error code on error).

### Requirement: BatchJob Item Fan-Out and Atomic Counter Settlement
The batch pipeline SHALL fan out each `BatchJob` into independent single-item ARQ jobs on `q:batch_item`. Each item job MUST release its DB transaction before provider/storage I/O, update `completed_items` or `failed_items` via atomic SQL increment (`+ 1`), and atomically settle `BatchJob.status` with a CAS guard once `completed_items + failed_items >= total_items` unless already `cancelled`.

#### Scenario: Batch job fans out to per-item queue jobs
- **WHEN** a `BatchJob` containing `N` queued items is dispatched
- **THEN** the coordinator MUST enqueue `N` independent item jobs onto `q:batch_item` with idempotent per-item job IDs and MUST NOT block a worker slot for all `N` items.

#### Scenario: Concurrent item completions update counters atomically
- **WHEN** multiple `q:batch_item` workers finish different items of the same `BatchJob` concurrently
- **THEN** each worker MUST increment `completed_items` or `failed_items` atomically in SQL without lost updates, and exactly one worker MUST settle `BatchJob.status` and emit `batch_completed`.

#### Scenario: Cancelled batch stops remaining queued items
- **WHEN** a `BatchJob` is marked `cancelled` while per-item jobs remain queued on `q:batch_item`
- **THEN** subsequent item jobs MUST observe `cancelled` before starting provider calls and exit without overwriting `cancelled`.

### Requirement: Redis Heartbeat Lease Crash Recovery
Workers executing a `ToolRun` or `BatchJobItem` SHALL maintain a 30-second Redis heartbeat lease (`run:lease:{id}` or `batch:lease:{batch_id}:{item_id}`) renewed every 10 seconds and deleted on exit. `plan_recovery` SHALL expire running `ToolRun` and `BatchJobItem` rows whose lease is absent past a 35-second grace window via CAS update (crash MTTR < 45s), falling back to hard deadlines if Redis is unreachable.

#### Scenario: OOM-killed ToolRun recovers in under 45 seconds
- **WHEN** a worker executing a `running` `ToolRun` dies and `run:lease:{run_id}` expires after 30 seconds
- **THEN** `expire_stale_runs` MUST detect the missing lease after the 35-second grace window, CAS-fail the `ToolRun` with a timeout error, emit the error event, and advance or resume its parent plan within 45 seconds.

#### Scenario: OOM-killed BatchJobItem is expired by watchdog
- **WHEN** a `BatchJobItem` remains `running` after its `batch:lease:{batch_id}:{item_id}` expires without a live worker
- **THEN** `expire_stale_batches` MUST CAS-mark the item `failed`, atomically increment `BatchJob.failed_items`, and settle the parent `BatchJob` if no active items remain.

#### Scenario: Healthy long-running job stays alive via lease renewal
- **WHEN** a `ToolRun` executes longer than 30 seconds while its worker is healthy
- **THEN** the background heartbeat task MUST renew `run:lease:{run_id}` every 10 seconds so `expire_stale_runs` MUST NOT expire it before its hard deadline.

### Requirement: Leader-Locked and Bounded Recovery Reconciliation
`recover_plans` SHALL acquire a Redis leader mutex (`SET lock:recover_plans <owner> NX EX 55`) at entry so at most one control-plane replica runs recovery per tick. Every recovery query in `expire_stale_runs`, `expire_stale_batches`, and active plan reconciliation MUST be bounded with `LIMIT 200` ordered by `created_at ASC`.

#### Scenario: Concurrent control replicas skip duplicate recovery
- **WHEN** two `q:control` workers trigger `recover_plans` concurrently
- **THEN** only the worker acquiring `lock:recover_plans` MUST run recovery, and the other MUST exit immediately without querying PostgreSQL.

#### Scenario: Recovery scan respects page limit
- **WHEN** more than 200 stale runs or active plans exist in PostgreSQL
- **THEN** a single `recover_plans` tick MUST process at most 200 rows per query and leave remaining rows for subsequent ticks.

### Requirement: Local CV Thread Bounding, SAM Singleflight, and pyvips OCR Sampling
Local CV ONNX Runtime sessions (`rembg`, `RapidOCR`, `SAM`) SHALL cap `intra_op_num_threads` to `2`–`4`. `sam_embedding_svc` SHALL compute `sha256` off the event loop, deduplicate concurrent cache misses per `digest` via singleflight locking, and store gzip binary payloads directly in Redis. `ocr_svc.sample_text_colors` SHALL use `pyvips` instead of Pillow full-image decoding.

#### Scenario: ONNX sessions apply explicit thread limits
- **WHEN** `local_cv_adapter` initializes `rembg`, `RapidOCR`, or `SAM` ONNX sessions
- **THEN** each session MUST configure `intra_op_num_threads` within `[2, 4]` rather than leaving thread count unbounded.

#### Scenario: Concurrent SAM embedding requests for identical image compute once
- **WHEN** two concurrent callers request `get_or_compute_sam_embedding` for the same uncached image bytes
- **THEN** the `sha256` digest MUST be computed via `asyncio.to_thread`, the ONNX encoder MUST execute only once via singleflight coordination, and the gzip binary payload MUST be stored directly in Redis.

#### Scenario: OCR color sampling avoids Pillow full-image decode
- **WHEN** `ocr_svc.sample_text_colors` samples text box colors for an image
- **THEN** it MUST decode and crop regions using `pyvips` and MUST NOT require `PIL.Image.open` on the full source image.

## MODIFIED Requirements

### Requirement: Durable Plan Dispatch Recovery
The system SHALL persist a unique logical ToolRun and step association before attempting delivery, and SHALL periodically reconcile confirmed active plans, their ToolRuns, and active BatchJobs under a Redis leader lock (`SET lock:recover_plans NX EX 55`) with `LIMIT 200` bounds. Queue delivery MAY repeat with the same run id, but claimed or terminal runs MUST NOT restart. Interrupted attempts MUST expire via missing 30s heartbeat lease or hard deadline without repeating external calls, and late results MUST NOT overwrite terminal state.

#### Scenario: Process exits before enqueue
- **WHEN** a process exits after committing a queued ToolRun but before delivering it to ARQ
- **THEN** reconciliation MUST enqueue that same run and MUST NOT create a second logical ToolRun.

#### Scenario: Worker completion is not propagated
- **WHEN** a worker commits its terminal ToolRun status but exits before advancing its plan
- **THEN** reconciliation MUST apply the run status and advance eligible dependent steps.

#### Scenario: Plan advancement is interrupted
- **WHEN** a confirmed plan or an updated step is persisted but the process exits before dispatching a ready dependent step
- **THEN** reconciliation MUST advance the plan without repeating completed steps.

#### Scenario: Interrupted worker attempt
- **WHEN** a worker attempt either loses its 30-second Redis heartbeat lease past the grace window or exceeds its configured execution deadline without reaching a terminal state
- **THEN** the run MUST become visibly failed via CAS update and the plan MUST permit an explicit retry without accepting a late result from that attempt. Expiry does not assert that the external provider call has stopped.

### Requirement: Tool runs have a closed lifecycle
Every tool run SHALL reach a terminal state (`succeeded`, `failed`, or `cancelled`) without manual intervention. Interrupted attempts (missing heartbeat lease or exceeded deadline) MUST become `failed` with a timeout error, and late results MUST NOT overwrite terminal state. Runs deferred via ARQ `_defer_by` for `Retry-After > 15s` or async upstream polling MUST persist runtime state in `ToolRun.result_data["_runtime"]` and enqueue with a unique `_job_id` to release worker slots cleanly.

#### Scenario: Interrupted attempt becomes failed
- **WHEN** a worker attempt is cancelled by its execution deadline or the worker process exits and its Redis lease expires
- **THEN** the run MUST become `failed` with a timeout error and MUST NOT remain `running`.

#### Scenario: Automatic retry cannot report success without execution
- **WHEN** a queue delivery is repeated for a run that is already claimed or terminal
- **THEN** the repeated attempt MUST NOT execute the task again and MUST NOT mark the run succeeded.

#### Scenario: Late result cannot overwrite a terminal state
- **WHEN** a provider returns after the run has been failed or cancelled
- **THEN** the late result MUST be discarded and the terminal status MUST remain unchanged.

#### Scenario: Long multi-call task fits its deadline
- **WHEN** a task requires multiple sequential provider calls
- **THEN** its configured deadline MUST cover the worst-case sum of those calls, or the task MUST be split into separate runs.

#### Scenario: Deferred rate-limit or async-poll continuation releases worker slot
- **WHEN** an active run receives an upstream `Retry-After > 15s` or submits an async upstream task ID
- **THEN** the worker MUST record bounded deferral/poll state in `ToolRun.result_data["_runtime"]`, release its Redis heartbeat lease, and re-enqueue `execute_tool_job` via ARQ `_defer_by` with a unique `_job_id` (such as `f"{tool_run_id}:defer:{defer_count}"` or `f"{tool_run_id}:poll:{poll_count}"`) so `max_tries=1` does not drop it.
