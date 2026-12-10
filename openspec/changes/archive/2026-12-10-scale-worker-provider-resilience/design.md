## Context

Source auditing of the backend worker, provider routing layer, and plan/batch/CV services identified five classes of reliability and throughput bottlenecks that block horizontal worker scaling:

- **Lock-order inversion (PostgreSQL AB-BA deadlock)**: `PlanService.cancel_plan` (`plan_svc.py:1123-1135`) and `_load_locked_plan_run` (`plan_recovery.py:60-80`) acquire `FOR UPDATE` on `ExecutionPlan` first and `ToolRun` second. In contrast, `expire_stale_runs` (`plan_recovery.py:176-184`) re-locks the CAS-expired `ToolRun` with `with_for_update=True` before calling `PlanService.advance_after_tool_run(db, fresh)`, which then locks `ExecutionPlan`. Under concurrent cancellation and expiry, PostgreSQL aborts one transaction with `deadlock_detected`.
- **Unpooled HTTP clients & event-loop blocking**: `DashScopeAdapter.__init__` (`dashscope_adapter.py:139-143`) allocates an `httpx.AsyncClient` that is never closed, leaking file descriptors when BYOK configs rebuild adapters per task. `DashScopeAdapter._edit` and `inpaint` (`dashscope_adapter.py:182-186, 312-326`) perform base64 encoding and Pillow decode/blur/composite synchronously on the event loop, ignore `Retry-After` on 429 (`L237-238`), hardcode `self._timeout` instead of `self.timeout_for(task)` (`L231`), and fetch multi-image URLs sequentially (`L272`). `OpenAICompatibleAdapter._request` and `_decode_ref` (`adapters.py:533, 599, 698`) instantiate a new `httpx.AsyncClient` per request, and `NvidiaGenAIAdapter.generate` (`adapters.py:856-873`) loops serially across candidates.
- **Process-local semaphores & blind retries**: `cloud_provider.py:44-65` stores `_PROVIDER_SEMAPHORES` and `_USER_SEMAPHORES` in process-local unbounded dicts, offering no cross-replica cap and leaking one `asyncio.Semaphore` per user. `cloud_provider.py:199-255` has no circuit breaker, repeatedly hammering failing upstreams, and `_backoff` (`L353-362`) sleeps inline for arbitrary upstream `Retry-After` values without jitter or cap.
- **Single-queue head-of-line blocking, missing async export workers, & slow crash recovery**: `worker.py:2664-2682` runs cloud I/O, local CPU/CV, `verify_plan_job`, `recover_plans`, and monolithic 64-minute `execute_batch_job` (`batch_svc.py:388-542`) in one queue. Wave 2's asynchronous composite and batch-ZIP export endpoints require registered ARQ job handlers with Redis status tracking and streaming storage output. Deadlines are the only crash detector (up to 15 min for `ToolRun`; none at all for `BatchJob`), `recover_plans` (`plan_recovery.py:280-297`) scans unbounded rows without leader locking, and `worker.py` holds DB transactions across object-storage calls.
- **Slot pinning & CPU/DB inefficiencies**: `FalAdapter` (`adapters.py:915-916`) and `DashScopeAdapter` (`dashscope_adapter.py:22-25`) hold worker slots synchronously for 30–180s. `local_cv_adapter.py:84-123` leaves ONNX Runtime thread pools unbounded. `sam_embedding_svc.py:120-143` computes `sha256` synchronously on the event loop, has no singleflight lock against duplicate concurrent requests, and JSON-encodes base64 embeddings in Redis. `ocr_svc.py:433` decodes full images with Pillow. `plan_svc.py:209-212` loads all revisions (including full `document` JSONB) just to slice `[:5]`, and `advance_plan` (`L997`) recurses once per step with a commit per `SYNC_DOCUMENT` step.

## Goals / Non-Goals

**Goals:**

- Eliminate PostgreSQL AB-BA deadlocks across plan advancement, cancellation, and recovery via a single global lock partial order (`ExecutionPlan -> ToolRun` sorted by UUID ascending).
- Share one HTTP/2 `httpx.AsyncClient` pool per worker process (with `h2` availability fallback) across all adapters with clean `aclose()` on shutdown, zero event-loop blocking in `DashScopeAdapter`, and concurrent multi-image / multi-candidate I/O.
- Enforce cross-replica provider/user concurrency via Redis Lua `ZSET` lease semaphores, fail fast on degraded upstreams via a Redis sliding-window circuit breaker, and release worker slots via ARQ `_defer_by` with unique `_job_id`s on long rate-limit delays (`retry_after > 15s`).
- Isolate workloads into 4 ARQ queues (`q:io_cloud`, `q:local_cv`, `q:batch_item`, `q:control`) with explicit `queue_name` attributes, register Wave 2's `execute_export_composite_job` and `execute_export_batch_zip_job` handlers, fan out `BatchJob` items into atomic per-item jobs, cut OOM-kill MTTR to <45s via 30s Redis heartbeat leases, and bound recovery with leader locking + `LIMIT 200` pagination.
- Decouple long-running Fal and DashScope generations via async submission APIs + ARQ `_defer_by` polling (storing runtime state in `ToolRun.result_data["_runtime"]`), bound ONNX Runtime CPU threads, add SAM singleflight + gzip binary caching, migrate `ocr_svc` sampling to `pyvips`, and make `plan_svc` history queries and `advance_plan` lightweight and iterative.
- Stay strictly within Wave 1's exclusive worktree file boundary (putting new cross-cutting tests in `backend/tests/test_worker_resilience.py` without touching `test_runtime_hardening.py`) so parallel frontend, agent, and DB/storage worktrees have zero merge conflicts.

**Non-Goals:**

- Adding Alembic schema migrations or changing database table schemas (owned by the DB worktree).
- Implementing inbound HTTP webhook receiver endpoints for Fal/DashScope (webhook callbacks are deferred to a future extension; this phase uses ARQ `_defer_by` asynchronous polling).
- Changing public REST/SSE contracts, `LayerDocument` schema, or `ToolSpec` parameter schemas.
- Relaxing the `concurrency-hardening` invariant: a session still allows at most one active revision-writing async `ToolRun` at a time.
- Implementing a full distributed tracing stack or k6 load tests (owned by the observability/loadtest change).

## Decisions

### 1. Unified PostgreSQL Lock Partial Order (`ExecutionPlan -> ToolRun`)

All transactions that lock both `ExecutionPlan` and `ToolRun` MUST acquire row locks in strict order:
1. `ExecutionPlan` (`SELECT ... FOR UPDATE`)
2. `ToolRun` rows ordered by `ToolRun.id ASC` (when locking multiple runs, e.g. in `PlanService.cancel_plan`, sort target `run_id` UUIDs ascending before locking).

Specifically, in `plan_recovery.expire_stale_runs`:
- Step 1 performs the atomic compare-and-set `UPDATE tool_runs SET status = 'failed', ... WHERE id = :id AND status = :original_status RETURNING *` and commits immediately.
- Step 2 publishes the SSE expiry event outside any transaction.
- Step 3, when `expired_run.plan_id is not None`, passes `expired_run` (or loads it **without** `with_for_update=True`) into `PlanService.advance_after_tool_run(db, expired_run)`. `advance_after_tool_run` locks `ExecutionPlan` first via `_lock_plan(db, plan_id)`, then reads or updates the already-terminal `ToolRun` as needed.

- *Alternative*: Lock `ToolRun` first everywhere. Rejected because `cancel_plan`, `advance_plan`, and `_load_locked_plan_run` naturally start from `plan_id` and may touch multiple runs.

### 2. Worker-Scoped Shared HTTP/2 Client, Runtime Hooks & Non-Blocking Adapters

In `worker.startup(ctx)`:
- Invoke `configure_pyvips_runtime()` (via `getattr` compatibility against `image_svc` so Wave 1 works whether or not the DB/media worktree has landed it yet) to configure libvips cache/concurrency defaults for worker processes.
- Initialize a singleton `StorageService()` at `ctx["storage"]` and invoke `startup_fn = getattr(storage, "startup", None); if startup_fn: await startup_fn()` (and symmetrically `shutdown_fn = getattr(storage, "shutdown", None); if shutdown_fn: await shutdown_fn()` in `worker.shutdown`).
- Resolve the cache/limiter/lease Redis client via `getattr(queue_svc, "get_cache_redis_client", queue_svc.get_redis_client)()`, storing it for Redis semaphores, circuit breaker, heartbeat leases, and export status updates while staying compatible with single-Redis environments.
- Create a single `httpx.AsyncClient(http2=importlib.util.find_spec("h2") is not None, limits=httpx.Limits(max_connections=200, max_keepalive_connections=50))` and store it at `ctx["http_client"]`.
- Inject `http_client` into `CloudAPIProvider` and into `build_adapters(..., client=http_client)`. Adapters MUST NOT close an injected shared client; if an adapter is constructed standalone (e.g., in unit tests without `client`), it creates an owned client and exposes `aclose()`.
- Per-request BYOK credentials and base URLs are passed via per-request `headers` and absolute URLs rather than mutating shared client defaults, guaranteeing strict tenant credential isolation across concurrent BYOK requests.
- In `worker.shutdown(ctx)`, call `await ctx["http_client"].aclose()` and the `storage.shutdown()` hook.

Adapter fixes:
- `DashScopeAdapter`:
  - Offload `_data_uri` encoding and the full Pillow decode/resize/GaussianBlur/composite/`_png` pipeline in `inpaint` to `asyncio.to_thread(...)`.
  - Pass `timeout=self.timeout_for(task)` on POST requests instead of hardcoded `self._timeout`.
  - Parse `Retry-After` on HTTP 429 using the shared `_retry_after_seconds` helper and attach it to `AdapterError(RATE_LIMITED, retryable=True, retry_after=...)`.
  - Download multi-image URLs concurrently via `await asyncio.gather(*(self._download(url) for url in urls))`.
- `OpenAICompatibleAdapter` / `FalAdapter` / `NvidiaGenAIAdapter`:
  - Reuse the injected shared `httpx.AsyncClient` for both `_request` and `_decode_ref` URL fetches instead of `async with httpx.AsyncClient(...)`.
  - Parallelize `_decode_images` URL/base64 decoding via `asyncio.gather(*(self._decode_ref(ref) for ref in refs))`.
  - Parallelize `NvidiaGenAIAdapter.generate` multi-candidate requests (`count > 1`) via `asyncio.gather` while preserving candidate order and `_validate_finish_reason` checks.

### 3. Redis Lua `ZSET` Distributed Semaphore, Circuit Breaker, and Deferred Backoff

#### 3a. Distributed Lease Semaphore (`backend/app/providers/redis_limiter.py`)

Replace `_PROVIDER_SEMAPHORES` and `_USER_SEMAPHORES` with a Redis Lua `ZSET` lease semaphore backed by `getattr(queue_svc, "get_cache_redis_client", queue_svc.get_redis_client)()`:
- **Key isolation**:
  - Provider key: `sem:provider:{adapter.name}:{api_key_hash[:8]}` (where `api_key_hash = sha256(api_key or "local").hexdigest()`, ensuring BYOK users with separate upstream keys do not contend on each other's rate-limit buckets, while replicas sharing a key do coordinate).
  - User key: `sem:user:{user_id}`.
- **Lease semantics**:
  - Members are unique lease tokens (`uuid4().hex`); scores are expiry timestamps (`now_ms + lease_ttl_ms`).
  - **Acquire Lua script**: atomically `ZREMRANGEBYSCORE key -inf now_ms`, check `ZCARD key < limit`, if below limit `ZADD key (now_ms + lease_ttl_ms) token` and `PEXPIRE key (lease_ttl_ms * 2)`, return `1`; else return `0`.
  - **Renew Lua script**: update score to `now_ms + lease_ttl_ms` while a long call is active (default `lease_ttl_ms = max(int(timeout * 1000) + 15000, 60000)` or background heartbeat renewal).
  - **Release Lua script**: `ZREM key token` in `finally`.
  - **Bounded wait & graceful fallback**: Poll with jittered sleep up to an acquire timeout; if Redis is unavailable in unit-test or degraded mode, fall back cleanly to a bounded local `asyncio.Semaphore` (LRU-capped to prevent unbounded dict growth).

#### 3b. Redis Sliding-Window Circuit Breaker (`backend/app/providers/circuit_breaker.py`)

Per-provider-key circuit breaker keyed by `cb:{adapter.name}:{api_key_hash[:8]}`:
- **States**:
  - `CLOSED`: Record call outcomes (success / failure) into a 60s sliding-window Redis `ZSET` (pruned by `ZREMRANGEBYSCORE` on each record).
  - `OPEN`: Triggered atomically when within the last 60s `total_samples >= 10` AND `failure_count / total_samples > 0.50`. Sets `cb:{...}:state` to `OPEN` with `EX 30` (30s cooldown). While `OPEN`, `CloudAPIProvider.run_task` immediately skips the adapter without issuing a network call, records an attempt with `outcome="circuit_open"`, and falls through to the next configured provider in priority order.
  - `HALF_OPEN`: After the 30s `OPEN` TTL expires, the next caller acquires a single probe gate (`SET cb:{...}:probe 1 NX EX 15`). If the probe succeeds, the breaker resets the failure window and transitions back to `CLOSED`; if the probe fails, it re-enters `OPEN` for 30s. Non-retryable capability signals (`PromptUnsupportedError`, `MultiReferenceUnsupportedError`) and client 4xx validation errors do NOT count as provider health failures.

#### 3c. Backoff Capping, Jitter, and ARQ `_defer_by` Slot Release

- In `CloudAPIProvider._backoff(attempt, retry_after)`:
  - When `retry_after` is provided: `delay = min(max(0.0, retry_after), settings.provider_retry_cap_seconds) + random.uniform(0.0, 1.0)`.
  - When `retry_after` is absent: existing exponential ceiling capped at `provider_retry_cap_seconds` plus jitter.
- **Slot release for long rate-limit delays**:
  - When an adapter returns HTTP 429 with `retry_after > 15.0` (and no fallback provider is available or all candidates are rate-limited), raise `ProviderDeferredRetryError(retry_after=capped_delay)`.
  - `execute_tool_job` persists `defer_count` inside `ToolRun.result_data["_runtime"]["defer_count"]` (bounded by `max_deferrals`, e.g. 3), transitions `ToolRun.status` back to `queued`, releases its heartbeat lease, and re-enqueues `execute_tool_job` in ARQ with `_defer_by=timedelta(seconds=capped_delay)` and a **unique** `_job_id=f"{tool_run_id}:defer:{defer_count}"`. Using a unique `_job_id` is mandatory because `WorkerSettings.max_tries = 1` causes ARQ to silently drop re-enqueues reusing the completed/active original `tool_run_id` job ID.

### 4. ARQ 4-Queue Topology, Async Export Jobs, BatchJob Fan-Out, and 30s Heartbeat Crash Recovery

#### 4a. Four Dedicated ARQ Queues & Worker Settings (`queue_name`)

Each specialized `WorkerSettings` class declares an explicit ARQ `queue_name` class attribute so workers bind strictly to their assigned queue:

| `WorkerSettings` Class | `queue_name` | Registered `functions` / `cron_jobs` | Concurrency (`max_jobs`) | Rationale |
| :--- | :--- | :--- | :--- | :--- |
| `CloudIOWorkerSettings` | `queue_name = "q:io_cloud"` | `execute_tool_job` (handles initial run & `_defer_by` async poll/retry continuations), `execute_export_composite_job` | `100` (configurable) | High-concurrency async network I/O & composite exports; never blocked by CPU/CV |
| `LocalCVWorkerSettings` | `queue_name = "q:local_cv"` | `execute_tool_job` (local CV tasks: `remove_background`, `segment`, `ocr`, `decompose_layers`, `relight`, `upscale` when routed to local CV) | `1`–`2` (default `2`) | Prevents ONNX/pyvips CPU thrashing and OOM |
| `BatchItemWorkerSettings` | `queue_name = "q:batch_item"` | `execute_batch_item_job`, `execute_batch_job` (fan-out coordinator), `execute_export_batch_zip_job` | `20` (configurable) | Isolates bulk batch & ZIP export throughput from interactive studio edits |
| `ControlWorkerSettings` | `queue_name = "q:control"` | `verify_plan_job`, cron `recover_plans` | `10` (configurable) | Guarantees watchdog recovery & verification never starve behind image jobs |

- **Unified continuation handler**: Rather than maintaining a separate `poll_async_provider_job`, `execute_tool_job` handles both initial execution and `_defer_by` async-poll continuations by inspecting `ToolRun.result_data["_runtime"].get("upstream_async")`, reusing the same lease, cancellation guard, revision commit, and plan-advancement code path.
- **Backward compatibility**: Retain `WorkerSettings` in `worker.py` (registering `execute_tool_job`, `verify_plan_job`, `execute_batch_job`, `execute_batch_item_job`, `execute_export_composite_job`, `execute_export_batch_zip_job`, and cron `recover_plans`) for single-process dev/test deployments while exposing the four specialized `WorkerSettings` classes for multi-queue production deployment.
- **Storage outside DB transactions**: All handlers reuse `ctx["storage"]` and perform `read_file_bytes` / `save_file_bytes` / streaming writes strictly **outside** open SQLAlchemy transactions (commit before storage I/O, open a short transaction after storage I/O to register `Asset` and `Revision`).

#### 4b. Wave 2 Asynchronous Export Jobs (`execute_export_composite_job` & `execute_export_batch_zip_job`)

To unblock Wave 2's non-blocking export APIs without modifying API routes in Wave 1:
- **Redis Job Status Contract (`export:job:{job_id}`)**:
  - Stored in Redis (via `getattr(queue_svc, "get_cache_redis_client", queue_svc.get_redis_client)()`) as JSON with 1-hour TTL (`EX 3600`):
    ```json
    {
      "job_id": "<uuid>",
      "kind": "composite | batch_zip",
      "user_id": "<uuid>",
      "status": "queued | running | completed | failed",
      "progress": 0,
      "storage_key": "users/<uid>/exports/<job_id>.<ext>",
      "mime_type": "image/png | image/jpeg | image/webp | application/zip",
      "file_size": 0,
      "error_code": null,
      "error_message": null,
      "updated_at": "<iso8601>"
    }
    ```
- **`execute_export_composite_job(ctx, job_id, user_id, session_id, revision_id, export_options)`** (registered on `q:io_cloud`):
  - Marks `export:job:{job_id}` as `running` (`progress=10`), loads the target `Revision` and `Asset` metadata in a short read-only DB transaction and commits immediately.
  - Streams/fetches required layer assets via `ctx["storage"]`, composites the document via `render_document` off the event loop (`asyncio.to_thread`), streams/writes the encoded output directly to `ctx["storage"]` (`users/{user_id}/exports/{job_id}.{ext}`), and updates `export:job:{job_id}` to `completed` (`progress=100`, `storage_key`, `mime_type`, `file_size`) or `failed` with a safe error code/message.
- **`execute_export_batch_zip_job(ctx, job_id, user_id, batch_id, export_options)`** (registered on `q:batch_item`):
  - Marks `export:job:{job_id}` as `running` (`progress=5`), reads succeeded `BatchJobItem` output asset keys in a short DB transaction and commits immediately.
  - Streams each output asset from `ctx["storage"]` into a temporary spool/ZIP archive (bounded memory, updating `export:job:{job_id}` progress monotonically as items are packed), streams the completed ZIP archive to `ctx["storage"]` (`users/{user_id}/exports/batches/{batch_id}/{job_id}.zip`), cleans up temporary files in `finally`, and marks `export:job:{job_id}` `completed` or `failed`.

#### 4c. BatchJob Fan-Out & Atomic Counter Settlement

Refactor `batch_svc.py` from a single monolithic `for item_id in item_ids` loop into a two-stage fan-out:
1. **Coordinator (`execute_batch_job` / `dispatch_batch_items`)**: Marks `BatchJob.status = "running"`, validates inputs, resolves brand logo reference, and enqueues one `execute_batch_item_job(batch_id, item_id)` per `queued` `BatchJobItem` onto `q:batch_item` (using deterministic ARQ job ID `batch_item:{item_id}` for idempotency).
2. **Per-item worker (`execute_batch_item_job`)**:
   - Claims `BatchJobItem` (`queued -> running`) in a short DB transaction (skipping if `BatchJob.status == "cancelled"` or item already claimed/terminal).
   - Acquires a 30s Redis heartbeat lease `batch:lease:{batch_id}:{item_id}` (and refreshes `batch:lease:{batch_id}`), releases the DB transaction, executes `apply_batch_step` + optional brand logo composite + `inspect_image_bytes` + `storage.save_file_bytes`.
   - Opens a short final DB transaction: inserts `Asset`, updates `BatchJobItem` (`succeeded` or `failed`), and executes an atomic SQL increment on `BatchJob`:
     ```sql
     UPDATE batch_jobs
     SET completed_items = completed_items + 1, updated_at = NOW()
     WHERE id = :batch_id
     RETURNING total_items, completed_items, failed_items, status
     ```
     (or `failed_items = failed_items + 1` on error).
   - When `completed_items + failed_items >= total_items` (and `status != "cancelled"`), atomically transitions `BatchJob.status` to `completed` / `partial_failed` / `failed` with `WHERE status = 'running'` CAS guard and publishes `batch_completed`.

#### 4d. 30s Heartbeat Leases, `expire_stale_batches`, and Leader-Locked Paginated Recovery

- **Heartbeat Leases**:
  - When `execute_tool_job` claims a `ToolRun`, it sets `run:lease:{run_id}` in Redis (`EX 30`) and spawns a background asyncio task renewing the lease every 10s (`EXPIRE 30`), cancelled and deleted on normal exit.
  - Similarly, `execute_batch_item_job` maintains `batch:lease:{batch_id}:{item_id}` (and `batch:lease:{batch_id}` for coordinator/active items) with TTL 30s, renewed every 10s.
- **Fast Crash Detection (<45s MTTR)**:
  - `expire_stale_runs` checks `running` `ToolRun` rows: if a run has been `running` for >35s (grace buffer beyond 30s TTL) and `EXISTS run:lease:{run_id}` is `0` in Redis (or its hard `tool_deadline_seconds` has elapsed), it immediately CAS-fails the run with `ErrorCode.JOB_TIMEOUT` without waiting 15 minutes.
  - `plan_recovery.expire_stale_batches` scans `running` `BatchJobItem` rows (and `running` `BatchJob` rows whose items are all settled or missing leases >35s), CAS-fails orphaned items, atomically increments `failed_items`, and settles parent `BatchJob` rows that have reached `completed_items + failed_items >= total_items`.
- **Leader Lock & Pagination**:
  - `recover_plans` acquires `SET lock:recover_plans {worker_id} NX EX 55` at entry; if not acquired, it exits immediately so multiple `q:control` replicas never duplicate scans.
  - All recovery queries (`expire_stale_runs`, `expire_stale_batches`, active `ExecutionPlan` scan) apply `ORDER BY created_at ASC LIMIT 200` to cap memory and DB latency per tick.

### 5. Async Upstream Decoupling, Local CV Hygiene, and Iterative DAG Dispatch

#### 5a. Fal & DashScope Asynchronous Submission Protocol (ARQ `_defer_by` Polling)

To avoid pinning worker slots for 30–180s on slow generative models, this phase implements ARQ `_defer_by` asynchronous polling (inbound webhook callbacks are deferred to a future extension):
- **Fal (`FalAdapter`)**: When async queue mode is enabled (`fal_async_queue_enabled`), submit to `https://queue.fal.run/{model}` and receive `request_id` + `status_url` + `response_url`.
- **DashScope (`DashScopeAdapter`)**: When async mode is enabled, send header `X-DashScope-Async: enable` to the generation/edit endpoint and receive `output.task_id`.
- **Continuations without pinning slots**:
  - Persist `{provider, task_id, status_url, response_url, poll_count}` in `ToolRun.result_data["_runtime"]["upstream_async"]`, transition `ToolRun.status` back to `queued`, release the heartbeat lease, and re-enqueue `execute_tool_job` with `_defer_by=timedelta(seconds=poll_interval)` (2s -> 3s -> 5s capped) and a **unique** `_job_id=f"{tool_run_id}:poll:{poll_count}"` so ARQ `max_tries=1` does not drop the continuation.
  - On poll completion (`SUCCEEDED` / `COMPLETED`), fetch outputs via the shared HTTP/2 client, clear `_runtime["upstream_async"]`, and finish the normal asset/revision commit path. Synchronous mode remains supported as a fallback when async mode is disabled or in unit tests.

#### 5b. Local CV Thread Caps, SAM Singleflight & Gzip Binary Cache, `pyvips` OCR Sampling

- **ONNX Runtime thread capping (`local_cv_adapter.py`)**:
  - Configure `onnxruntime.SessionOptions()` with `intra_op_num_threads = settings.local_cv_onnx_threads` (bounded 2–4, default 2) and `inter_op_num_threads = 1`, passing it to SAM ONNX sessions, `rembg.session_factory.new_session("u2net", sess_options=...)`, and `RapidOCR` (`intra_op_num_threads` parameter).
- **SAM Embedding Singleflight & Binary Cache (`sam_embedding_svc.py`)**:
  - Compute `digest = await asyncio.to_thread(lambda b: hashlib.sha256(b).hexdigest(), image_data)`.
  - Guard cache misses with an in-process per-digest `asyncio.Lock` (or shared `asyncio.Future` singleflight map cleaned up in `finally`) + optional Redis `SETNX` short lock so concurrent requests for the same image compute the ONNX embedding only once.
  - Store the compressed payload directly as gzip binary bytes in Redis (`sam:embedding:v2:{digest}`) instead of base64-inside-JSON, reducing Redis memory and eliminating JSON/base64 serialization overhead on the event loop; keep read-time compatibility or decode into the existing API response dict shape.
- **OCR Color Sampling with `pyvips` (`ocr_svc.py:433`)**:
  - Replace `Image.open(io.BytesIO(image_data)).convert("RGB")` + Pillow crop/thumbnail/getcolors in `sample_text_colors` with `pyvips.Image.new_from_buffer(image_data, "")` using `crop(left, top, width, height)` and `thumbnail_image(_SAMPLE_EDGE, height=_SAMPLE_EDGE)` + `write_to_memory()` for histogram sampling, avoiding full-image Pillow decoding and high peak RAM.

#### 5c. Lightweight Plan History Query & Iterative `advance_plan`

- **Lightweight revision summary (`plan_svc.py:209`)**:
  - Query only `(Revision.id, Revision.revision_number, Revision.action_summary, Revision.created_at)` with `ORDER BY Revision.revision_number DESC LIMIT 5` instead of calling `list_revisions(db, session.id)` (which loads every revision's full `document` JSONB column).
- **Iterative `advance_plan` (`plan_svc.py:831-998`)**:
  - Remove the tail-recursive `return await cls.advance_plan(plan, db)` at `L997`.
  - Use a `while` loop that drains all consecutively ready `SYNC_DOCUMENT` steps in **one** DB transaction (wrapping each step in `async with db.begin_nested():` savepoint and appending each `committed_rev` to a local `committed_revs` list), commits once when either (a) no more `SYNC_DOCUMENT` steps are ready, (b) a ready `ASYNC_WORKER` step is encountered, or (c) a step fails.
  - After committing: publish `revision_updated` for each committed revision in order, enqueue at most **one** `ASYNC_WORKER` step (preserving the `concurrency-hardening` single-in-flight async invariant — if an async step was queued, exit the loop immediately), and publish `plan_updated`.

## Risks / Trade-offs

- **Multi-queue deployment requires launching 4 worker processes (or queue-specific workers)** → Mitigated by keeping `WorkerSettings` intact for single-process local development and explicitly declaring `queue_name` on each specialized `WorkerSettings` class.
- **ARQ `max_tries=1` silently drops duplicate job IDs** → Mitigated by deriving unique `_job_id`s (`f"{tool_run_id}:defer:{defer_count}"` / `f"{tool_run_id}:poll:{poll_count}"`) for every `_defer_by` continuation.
- **30s heartbeat lease could false-expire if a worker event loop freezes >30s** → Mitigated by offloading all Pillow/ONNX/sha256 CPU work out of the event loop, isolating local CV into `q:local_cv`, and requiring both missing Redis lease AND >35s elapsed runtime before lease-based expiry (plus Redis outage guard falling back to hard `tool_deadline_seconds`).
- **Optional `h2` / Wave 2 helper availability during parallel Wave 1 development** → Mitigated by `http2=importlib.util.find_spec("h2") is not None`, `getattr(queue_svc, "get_cache_redis_client", queue_svc.get_redis_client)()`, `getattr(storage, "startup"/"shutdown", None)`, and placing new resilience tests in `backend/tests/test_worker_resilience.py` without touching `test_runtime_hardening.py`.

## Migration Plan

1. No database schema migrations required.
2. Deploy updated worker code; Redis keys (`sem:provider:*`, `sem:user:*`, `cb:*`, `run:lease:*`, `batch:lease:*`, `export:job:*`, `lock:recover_plans`, `sam:embedding:v2:*`) are self-initializing with bounded TTLs.
3. Roll out 4-queue worker processes (`CloudIOWorkerSettings`, `LocalCVWorkerSettings`, `BatchItemWorkerSettings`, `ControlWorkerSettings`) or run the unified `WorkerSettings` during staged rollout.
4. Roll back by reverting the worker deployment; no persistent DB schema or SSE payload format changes exist.

## Open Questions

- None that block implementation or spec validation.
