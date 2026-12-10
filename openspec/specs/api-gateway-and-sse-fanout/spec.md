# api-gateway-and-sse-fanout Specification

## Purpose
TBD - created by archiving change scale-api-sse-gateway. Update Purpose after archive.

## Requirements

### Requirement: In-Process Redis Pub/Sub SSE Multiplexer with Slow-Consumer Eviction

Each API worker process SHALL maintain 1 to 4 shared Redis Pub/Sub connections (`SSEPubSubMultiplexer`) fanning out to an in-memory `channel -> set[asyncio.Queue(maxsize=64)]` table. The multiplexer SHALL subscribe on first local listener, unsubscribe on last exit, and evict any slow consumer hitting `asyncio.QueueFull` without blocking healthy subscribers.

#### Scenario: Thousands of SSE clients share a bounded Redis Pub/Sub pool

- **WHEN** 5,000 concurrent clients subscribe to session or batch SSE channels on an API process configured with `SSE_PUBSUB_SHARDS=2`
- **THEN** the API process MUST maintain at most 2 Redis Pub/Sub connections for fan-out
- **AND** every active subscriber MUST receive messages published to its subscribed channel.

#### Scenario: Slow SSE consumer is evicted without stalling healthy subscribers

- **WHEN** one subscriber's bounded queue (`maxsize=64`) fills while another subscriber on the same channel is actively draining
- **THEN** the multiplexer MUST evict the stalled subscriber and close its stream cleanly
- **AND** the healthy subscriber MUST continue receiving live events without delay.

### Requirement: Graceful SSE Shutdown, Single-Transaction Handshake and `Last-Event-ID` Resume

FastAPI `lifespan` SHALL expose `shutdown_event` (`asyncio.Event`) to drain all active SSE generators on SIGTERM. SSE connect SHALL merge ownership check and snapshot replay into one short DB transaction. Unified `publish_sse_event` SHALL write `sse:stream:{channel}` + `PUBLISH` with monotonic `id:`, and SSE endpoints SHALL support `Last-Event-ID` Header and `last_event_id` Query (Header takes precedence).

#### Scenario: Active SSE streams drain immediately on SIGTERM

- **WHEN** the API process receives SIGTERM while clients are connected to `/api/sessions/{session_id}/events` or `/api/batch-jobs/{batch_id}/events`
- **THEN** `lifespan` MUST set `shutdown_event`
- **AND** all active SSE generators MUST exit promptly within the Uvicorn `--timeout-graceful-shutdown 15` window.

#### Scenario: SSE reconnect with `Last-Event-ID` Header or `last_event_id` Query replays without duplicates

- **WHEN** a client reconnects to `/api/sessions/{session_id}/events` supplying `Last-Event-ID` Header or `last_event_id` Query within `sse_replay_window_seconds`
- **THEN** the server MUST prefer `Last-Event-ID` Header over `last_event_id` Query, subscribe to the multiplexer first, replay only events strictly after that ID from `sse:stream:{channel}`, and drop any live duplicate whose ID was already sent.

#### Scenario: SSE connect uses at most one short database transaction

- **WHEN** an authenticated client opens `/api/sessions/{session_id}/events`
- **THEN** the handler MUST perform ownership verification and snapshot loading in a single short DB transaction and release the DB connection before yielding the first event.

### Requirement: Concurrency-Safe ARQ Pool, 4-Queue Producer Routing and Dual-Redis Isolation

`get_arq_pool()` SHALL be guarded by `asyncio.Lock` with Redis pools bounded to `max_connections=200`, `socket_timeout=5.0`, `health_check_interval=30`. `QueueService` SHALL pass `_queue_name` (`q:io_cloud`, `q:local_cv`, `q:batch_item`, `q:control`) on enqueue and in `abort_tool_job`. Cache services (`sam_embedding_svc`, `vision_observe_svc`, `usage_svc`, auth, rate-limit, selection) SHALL use `get_cache_redis_client()`.

#### Scenario: Concurrent first calls to `get_arq_pool` create only one pool

- **WHEN** multiple coroutines invoke `get_arq_pool()` concurrently on cold start
- **THEN** the lock MUST serialize initialization so exactly one `ArqRedis` pool is created and shared.

#### Scenario: Producer enqueue and cancellation route to the 4 dedicated ARQ queues

- **WHEN** `QueueService` enqueues a cloud tool run, local CV/batch-zip job, batch pipeline job, or verify job, or calls `abort_tool_job`
- **THEN** it MUST pass the corresponding `_queue_name` (`q:io_cloud`, `q:local_cv`, `q:batch_item`, or `q:control`) and `abort_tool_job` MUST target the specified queue (or iterate all 4 queues when omitted).

#### Scenario: Cache workloads use dedicated Cache Redis

- **WHEN** `CACHE_REDIS_URL` is configured separately from `REDIS_URL`
- **THEN** `sam_embedding_svc`, `vision_observe_svc`, `usage_svc`, auth caches, rate-limit counters, OTP counters, and `SelectionService` state MUST read and write exclusively via `get_cache_redis_client()`, leaving `REDIS_URL` isolated for ARQ queues and SSE Pub/Sub.

### Requirement: Short-Transaction Media Boundaries

API handlers (`upload_asset`, `get_asset_binary`, `import_psd_session`, `export_composite_image`, `export_batch_zip`, `export_batch_job_zip`, `segment_point`, `segment_embedding`, and mask uploads in `selection.py`) SHALL release DB transactions before any file read, object storage I/O, image/PSD decode, or AI provider call. Direct uploads SHALL stream in 256 KB chunks into `SpooledTemporaryFile`, aborting with HTTP `413` on overflow and deleting orphan objects on DB commit failure.

#### Scenario: Direct upload aborts oversized payloads with `413` and cleans up orphans on DB error

- **WHEN** a client streams a payload exceeding 20 MB to `POST /api/assets/upload` (or 50 MB to `POST /api/sessions/import-psd`)
- **THEN** the API MUST abort chunked reading immediately with HTTP `413` (`upload.too_large`)
- **AND** if a valid upload fails during DB commit, the API MUST issue a compensating delete for the newly uploaded storage key(s).

#### Scenario: Media endpoints release DB sessions before external I/O

- **WHEN** `import_psd_session`, `segment_point`, or `export_composite_image` executes storage reads, decoding, or AI provider calls
- **THEN** no database transaction or pooled DB connection MUST remain checked out during external I/O or CPU rendering.

### Requirement: Two-Stage Presigned URL Upload and Direct Asset Redirect

The assets API SHALL provide `POST /api/assets/presign` and `POST /api/assets/complete` for direct client-to-S3/R2 uploads verified via Cache Redis upload intents. `GET /api/assets/{asset_id}` SHALL perform ownership and ETag `304` checks in a short transaction, then return HTTP `302 Found` to a Presigned/CDN URL in cloud mode or `FileResponse` / `X-Accel-Redirect` in local mode.

#### Scenario: Two-stage presigned URL upload persists an asset without proxying bytes

- **WHEN** an authenticated user calls `POST /api/assets/presign`, uploads the image directly to the returned S3/R2 PUT URL, and calls `POST /api/assets/complete`
- **THEN** the API MUST verify the Redis upload intent and object metadata, persist the `Asset` row in a short DB transaction, and return HTTP `201` with `AssetResponse`.

#### Scenario: Cloud asset download redirects via authenticated `302`

- **WHEN** an authenticated owner requests `GET /api/assets/{asset_id}` under S3/R2 storage without a matching `If-None-Match` ETag
- **THEN** the API MUST close the DB session after ownership verification and return HTTP `302` redirecting to a short-lived Presigned or CDN URL without proxying binary bytes through FastAPI.

### Requirement: Multi-Tier Redis Lua Rate Limiting and Atomic OTP Counters

The API SHALL enforce tiered sliding-window rate limiting via atomic Redis Lua scripts on Cache Redis, keyed by `user_id` or client IP across `auth`, `export`, `segmentation`, `agent`, `sse`, and `default` tiers, returning HTTP `429` (`ErrorCode.RATE_LIMIT_EXCEEDED` = `"rate_limit.exceeded"`) with `Retry-After` and `X-RateLimit-*` headers. `email_svc.send_otp` SHALL use an atomic Redis Lua `INCR + EXPIRE` script for IP counting.

#### Scenario: Tiered rate limiter rejects excess requests with standard headers

- **WHEN** a user or IP exceeds the configured sliding-window quota for a route tier (such as `export` or `auth`)
- **THEN** the middleware MUST return HTTP `429` with `error_code: "rate_limit.exceeded"`, `Retry-After`, and `X-RateLimit-Limit` / `X-RateLimit-Remaining` headers.

#### Scenario: Atomic OTP IP counter always sets an expiration TTL

- **WHEN** `send_otp` increments `auth:otp_rate:{client_ip}`
- **THEN** the Redis Lua script MUST atomically increment the counter and attach the 3600-second TTL when the key is new or missing a TTL, rejecting counts above 20 with HTTP `429` (`otp.ip_rate_limited`).

### Requirement: Redis-Cached Auth State and Throttled PAT Usage Tracking

`load_user_from_request` and `authenticate_token` SHALL cache active JWT user identities and verified PAT mappings in Cache Redis (TTL 60s) and immediately delete cache entries on revocation, password reset, or deactivation. PAT `last_used_at` DB updates SHALL be throttled via Cache Redis `SET NX EX 300` so writes execute asynchronously at most once per 5 minutes.

#### Scenario: Repeated authenticated requests hit Cache Redis instead of Postgres

- **WHEN** an active user makes repeated requests with a valid JWT cookie or PAT within 60 seconds
- **THEN** the auth resolver MUST serve the user identity from Cache Redis without querying Postgres on subsequent requests
- **AND** revoking the PAT MUST immediately delete its cache entry so the next request returns HTTP `401`.

#### Scenario: PAT `last_used_at` DB writes are throttled to once per 5 minutes

- **WHEN** a client sends 50 requests within 60 seconds using the same PAT
- **THEN** `SET auth:pat_touch:{token_id} 1 NX EX 300` MUST allow at most one asynchronous DB update for `last_used_at` during that 5-minute window.
