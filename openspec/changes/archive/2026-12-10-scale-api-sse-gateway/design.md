# Design: Scale API Gateway, SSE Fan-Out & Production Runtime (`scale-api-sse-gateway`)

## 1. Wave 2 Integration & Dependencies on Wave 1 Interfaces

Wave 2 converges the API entry gateway, SSE fan-out, short-transaction endpoints, and deployment topology **after** the four Wave 1 worktrees merge. Wave 2 consumes the following Wave 1 contracts without modifying Wave 1 files:

| Wave 1 Change | Consumed Interface / Contract | Wave 2 Usage Site |
| :--- | :--- | :--- |
| `scale-db-storage-media` | `configure_pyvips_runtime()` | Called once during `lifespan` startup in `backend/app/main.py` to cap libvips cache/concurrency. |
| `scale-db-storage-media` | `storage_service.startup()` / `storage_service.shutdown()` | Managed in `backend/app/main.py` `lifespan` to reuse persistent `aioboto3`/HTTP pools. |
| `scale-db-storage-media` | `storage_service.generate_presigned_upload_url(...)`, `storage_service.generate_presigned_download_url(...)`, `storage_service.head_object(...)`, `storage_service.delete_file(...)` | Used by `backend/app/api/assets.py` for 2-stage presigned upload, `302` download redirect, and orphan cleanup on DB commit failure. |
| `scale-db-storage-media` | PgBouncer-compatible asyncpg engine (`statement_cache_size=0`) | Paired with PgBouncer `transaction` pool mode in `docker-compose.yml`. |
| `scale-worker-provider-resilience` | ARQ worker tasks `execute_export_composite_job`, `execute_export_batch_zip_job` & monotonic event envelope | Enqueued by `backend/app/services/queue_svc.py` from `backend/app/api/export.py`. |
| `scale-agent-vlm-async` | `llm_factory.startup()` / `llm_factory.shutdown()` | Managed in `backend/app/main.py` `lifespan` for persistent async LLM/VLM HTTP pools. |
| `scale-frontend-resilience` | Client support for presigned upload flow, `302` asset redirects, `Last-Event-ID` SSE reconnect, and `202` async export jobs | Interoperates with Wave 2 API routes while retaining direct upload & synchronous non-upscale export fallbacks. |

---

## 2. In-Process Redis Pub/Sub Multiplexer, Graceful Shutdown & `Last-Event-ID`

### 2.1 Sharded Pub/Sub Multiplexer (`backend/app/services/queue_svc.py` & `backend/app/api/events.py`, `backend/app/api/batch.py`)

Currently, every SSE client in `session_event_generator` (`events.py:119`) and `_batch_event_generator` (`batch.py:607`) calls `redis_client.pubsub()`, creating 1 dedicated TCP socket per SSE stream (5,000 SSE clients = 5,000 Redis connections).

**Design**:
- Introduce `SSEPubSubMultiplexer` managed as a process-level singleton started/stopped in `main.py` `lifespan`.
- **Sharded Redis Connections**: Maintain `N` shared Pub/Sub reader connections per API worker process (`sse_pubsub_shards: int = 2`, configurable `1..4`). A channel is mapped deterministically to a shard via `zlib.crc32(channel.encode()) % N`. Even at 5,000 SSE connections per worker, Redis Pub/Sub connections stay fixed at `1..4`.
- **In-Memory Fan-Out**: Each shard maintains:
  - `subscribers: dict[str, set[asyncio.Queue[SSEFrame | None]]]`
  - `channel_lock: asyncio.Lock`
  - When the first subscriber joins `channel`, the shard executes `await pubsub.subscribe(channel)`. When the last subscriber leaves `channel`, the shard executes `await pubsub.unsubscribe(channel)`.
- **Bounded Queues & Slow Consumer Eviction**:
  - Every SSE subscriber receives an `asyncio.Queue(maxsize=64)`.
  - On incoming Pub/Sub message, the shard reader loop fans out via `queue.put_nowait(frame)`.
  - If `asyncio.QueueFull` is raised, the slow consumer is evicted immediately: its queue is removed from `subscribers[channel]`, drained/replaced with a `None` (eviction sentinel), and the SSE generator closes cleanly (emitting `event: reconnect\ndata: {"reason":"slow_consumer"}\n\n` if writable) so a stalled client never blocks other subscribers or grows process memory.
- **Reconnect Supervision**: If a shard's Redis Pub/Sub connection drops, its supervisor loop reconnects with bounded exponential backoff (`0.5s` -> `5s`) and re-subscribes all active keys in `subscribers`.

### 2.2 Graceful Shutdown (`backend/app/main.py`, `backend/app/api/events.py`, `backend/app/api/batch.py`)

- `lifespan` creates `shutdown_event = asyncio.Event()` and binds it to `app.state.shutdown_event` (and passes it to `SSEPubSubMultiplexer`).
- On `SIGTERM`, FastAPI enters the `lifespan` `finally` block:
  1. `shutdown_event.set()` immediately wakes all active SSE generators (each generator awaits `asyncio.wait` on `queue.get()` and `shutdown_event.wait()` with a `15.0s` heartbeat timeout).
  2. Each generator breaks out of its loop, unsubscribes from the multiplexer, and returns cleanly without hanging Uvicorn.
  3. `lifespan` closes `sse_multiplexer`, `llm_factory.shutdown()`, `storage_service.shutdown()`, `close_queue_connections()`, and `engine.dispose()`.
- Uvicorn is launched with `--timeout-graceful-shutdown 15` so in-flight HTTP requests finish and SSE connections drain deterministically within 15 seconds.

### 2.3 Single-Transaction SSE Handshake & `Last-Event-ID` Resume

- **Consolidating 3 DB Checkouts into 1 Short Transaction**:
  - Previously, `GET /api/sessions/{session_id}/events` checked out a DB connection in `get_stream_user`, a second in `require_owned_session`, and a third in `_load_snapshot`.
  - Refactor `stream_session_events` and `stream_batch_events` to authenticate via the Redis-cached auth resolver (0 DB hits on cache hit) and execute **one single short read transaction** (`async with async_session_factory() as db:`) that verifies session/batch ownership AND loads the initial replay snapshot before closing the DB session and entering the streaming loop.
- **Monotonic Event IDs, Unified Publisher & `Last-Event-ID` / `last_event_id` Deduplication**:
  - Introduce unified `publish_sse_event(channel: str, payload: dict[str, Any]) -> str` in `backend/app/services/queue_svc.py`: writes to bounded Redis Stream `sse:stream:{channel}` (`XADD ... MAXLEN ~ 500` + `EXPIRE sse_replay_window_seconds`) on Queue Redis to obtain a monotonic `<ms>-<seq>` event ID, attaches `"id"` to the envelope, and publishes the serialized frame via `PUBLISH channel` on Queue Redis.
  - Each SSE frame is formatted as:
    ```text
    id: <event_id>
    event: <event_type>
    data: <json_payload>

    ```
  - Both `GET /api/sessions/{session_id}/events` and `GET /api/batch-jobs/{batch_id}/events` accept `Last-Event-ID` HTTP Header **and** `last_event_id: str | None = Query(default=None)` query parameter (supporting browser `EventSource` manual reconnects where custom headers cannot be attached). Resolution precedence is strictly **Header > Query** (`effective_last_id = request.headers.get("last-event-id") or last_event_id`).
  - On reconnect with `effective_last_id`:
    1. Subscribe to the multiplexer channel first (preventing race gaps).
    2. Replay missed events strictly after `effective_last_id` from `XRANGE sse:stream:{channel} (<effective_last_id> +` (falling back to the DB snapshot if absent or expired outside `sse_replay_window_seconds`).
    3. Track `last_sent_id` in the generator and drop any live Pub/Sub frame with `event_id <= last_sent_id` to guarantee at-most-once delivery across the replay/live boundary.

### 2.4 Redis & ARQ Pool Hardening + 4-Queue Producer Routing (`backend/app/services/queue_svc.py`)

- Guard `get_arq_pool()` with a module-level `_arq_pool_lock = asyncio.Lock()` using double-checked locking to prevent concurrent first-request pool creation leaks.
- Configure `aioredis.from_url(...)` pools for both Queue Redis (`get_redis_client()`) and Cache Redis (`get_cache_redis_client()`) with explicit bounds:
  - `max_connections=200`
  - `socket_timeout=5.0`
  - `socket_connect_timeout=5.0`
  - `health_check_interval=30`
  - `decode_responses=True` (and a binary variant for compressed SAM embeddings).
- **4-Queue ARQ Producer Routing (`_queue_name`) & Cancellation**:
  - `QueueService` routes every enqueued job to its dedicated Wave 1 worker queue via `_queue_name`:
    - `q:io_cloud`: cloud vision/LLM/VLM I/O tasks (`generate_image`, `inpaint`, `replace_background`, `relight`, `outpaint_and_upscale`, `upscale`, `replace_text_region`, `select_region_by_prompt`, and `execute_export_composite_job` with AI upscale).
    - `q:local_cv`: CPU/libvips/local-CV heavy tasks (`remove_background`, `decompose_layers`, `extract_object_to_layer`, and `execute_export_batch_zip_job`).
    - `q:batch_item`: batch processing pipeline jobs (`execute_batch_job`).
    - `q:control`: lightweight control & verification tasks (`verify_plan_job`).
  - `abort_tool_job(tool_run_id: uuid.UUID, queue_name: str | None = None) -> bool`: passes `_queue_name=queue_name` to `Job(str(tool_run_id), pool, _queue_name=...)`; when `queue_name` is omitted, iterates across `("q:io_cloud", "q:local_cv", "q:batch_item", "q:control")` until cancellation succeeds.
- **Cache Redis Consumer Wiring**:
  - Switch `backend/app/services/sam_embedding_svc.py`, `backend/app/services/vision_observe_svc.py`, and `backend/app/services/usage_svc.py` from `get_redis_client()` to `get_cache_redis_client()` so multi-MB SAM embeddings, VLM observation caches, and usage dashboard caches reside exclusively in the LRU-evictable Cache Redis.

---

## 3. Short Transaction Boundaries, Async Export & Presigned URL Direct Transfer

### 3.1 Short-Transaction Rule Across Media/I/O Endpoints

No API handler may hold an open `AsyncSession` transaction across network I/O (S3/R2, AI providers), disk I/O, or CPU-heavy rendering/parsing (`pyvips`, `psd-tools`, `zipfile`).

| Endpoint | Previous Bottleneck | Refactored Short-Transaction Pattern |
| :--- | :--- | :--- |
| `POST /api/assets/upload` (`assets.py`) | Held `db` across `file.read()`, `inspect_image_bytes`, `save_file_bytes`. | Stream-read upload + inspect + S3 upload **before** opening `async_session_factory()`; short `INSERT + commit`; on DB failure, delete orphan S3 object. |
| `GET /api/assets/{asset_id}` (`assets.py`) | Held `db` across `storage_service.read_file_bytes()`. | Short `db.get(Asset)` + ownership check -> close DB -> ETag `304` -> `302` Presigned/CDN URL (cloud) or `FileResponse` / `X-Accel-Redirect` (local). |
| `POST /api/sessions/import-psd` (`sessions.py`) | Held `db` across 50MB read, `parse_psd`, up to 50 layer S3 uploads + `inspect_image_bytes`. | Stream-read PSD (256KB chunks, 413 on >50MB) -> `parse_psd` -> bounded parallel (`Semaphore(8)`) layer inspect + S3 upload -> single short DB transaction inserting all `Asset` + `EditSession` + `Revision` rows; on DB failure, compensating delete of all `saved_keys`. |
| `POST /api/sessions/{id}/export` (`export.py`) | Held `db` during N+1 `_load_asset_bytes`; synchronous AI upscale blocked worker. | Short DB read of revision + single `IN (...)` asset metadata query -> close DB -> parallel `Semaphore(8)` S3 fetch -> sync fast render (non-upscale) OR enqueue ARQ `execute_export_composite_job` (`202 Accepted`) when `ai_upscale != "none"`. |
| `POST /api/sessions/{id}/export-batch` (`export.py`) | Held `db` in loop across 20 renders + `ZIP_DEFLATED` on EventLoop. | Short DB validation + enqueue ARQ `execute_export_batch_zip_job` (`202 Accepted`), packaging via `ZIP_STORED` / `zipstream-ng` and uploading result ZIP to object storage for presigned download. |
| `GET /api/batch-jobs/{id}/export-zip` (`batch.py`) | Held `db` across N `db.get(Asset)` + serial `read_file_bytes` + `ZIP_DEFLATED`. | Short DB query loading `BatchJob` + `IN (...)` `Asset` rows -> close DB -> `asyncio.gather(Semaphore(8))` S3 reads -> stream ZIP with `ZIP_STORED` / `zipstream-ng`. |
| `POST /api/sessions/{id}/segment-point` & `segment-embedding` (`segmentation.py`) | Held `db` during `storage.read_file_bytes` and `storage.save_file_bytes`. | Close DB before reading source bytes; close DB before writing mask bytes; open fresh short transaction only for final `Asset` insert. |
| `POST /api/sessions/{id}/selection/*` (`selection.py`) | Held `db` across `file.read()`, `normalize_mask_bytes`, `save_file_bytes`. | Stream-read mask (256KB chunks, `413` >20MB) -> normalize & inspect -> S3 upload -> short DB transaction to insert mask `Asset` (with orphan cleanup on failure). |

### 3.2 Two-Stage Presigned URL Upload & Direct Download Protocol

1. **Stage 1 — `POST /api/assets/presign`**:
   - Request: `{ "content_type": "image/png" | "image/jpeg" | "image/webp", "file_size": int, "filename": str | None }`.
   - Validates MIME type against `ALLOWED_MIME_TYPES` and `1 <= file_size <= MAX_FILE_SIZE` (20 MB, rejecting oversized with `413` / `upload.too_large`).
   - Generates `asset_id = uuid.uuid4()` and `storage_key = f"users/{current_user.id}/assets/{asset_id}.{ext}"`.
   - Stores upload intent in Cache Redis (`upload:intent:{asset_id}`, TTL 900s) binding `user_id`, `storage_key`, `content_type`, `file_size`.
   - Returns `200 OK`: `{ "asset_id", "storage_key", "upload_url", "method": "PUT", "headers": {"Content-Type": ...}, "expires_in": 900 }`. (When `storage_provider == "local"`, returns `fallback_direct_upload: true` or direct upload URL so local dev stays functional.)
2. **Stage 2 — Client Direct PUT**:
   - Browser uploads binary directly to S3/R2 via `upload_url`, bypassing Nginx and FastAPI memory/bandwidth completely.
3. **Stage 3 — `POST /api/assets/complete`**:
   - Request: `{ "asset_id": UUID }`.
   - Verifies Redis upload intent belongs to `current_user.id` (prevents key-forging / cross-user hijacking).
   - Verifies uploaded object via `storage_service.head_object(storage_key)` (size <= 20MB) and reads/inspects image metadata (`inspect_image_bytes` / header decode) outside any DB transaction.
   - Opens a short DB transaction to insert `Asset` and deletes the Redis intent key. If DB commit fails, triggers compensating `await storage_service.delete_file(storage_key)`.
   - Returns `201 Created` with `AssetResponse`.
4. **Asset Download — `GET /api/assets/{asset_id}`**:
   - Short DB lookup verifying `asset.user_id == current_user.id` -> release DB session.
   - Evaluate `If-None-Match` against ETag `"{asset.id}"` -> return `304 Not Modified` immediately if matched.
   - Cloud mode (`storage_provider != "local"`): return `302 Found` with `Location: <presigned_or_cdn_url>` and `Cache-Control: private, max-age=300` (URL TTL >= 600s).
   - Local mode (`storage_provider == "local"`): return `X-Accel-Redirect` header (when `LOCAL_ACCEL_REDIRECT_PREFIX` is configured) or Starlette `FileResponse` streaming from disk without reading full file bytes into Python RAM.
5. **Direct Upload Fallback Hardening**:
   - `POST /api/assets/upload`, `import_psd_session`, and `selection.py` mask upload read in `256 * 1024` byte chunks into `tempfile.SpooledTemporaryFile(max_size=2 * 1024 * 1024)`. As soon as cumulative bytes exceed `MAX_FILE_SIZE` (20 MB) or `MAX_PSD_BYTES` (50 MB), abort immediately with HTTP `413 Payload Too Large` (`ErrorCode.UPLOAD_TOO_LARGE`).

### 3.3 Async Export Jobs & Static ONNX Distribution

- **Async Export Endpoints (`backend/app/api/export.py`)**:
  - `POST /api/sessions/{session_id}/export`:
    - When `ai_upscale != "none"` (or client requests `async_mode=True`), validate pixel limits (`422`) upfront, create an export job record/status in Cache Redis (`export:job:{job_id}`, TTL 3600s), enqueue `execute_export_composite_job` via `QueueService`, and return `202 Accepted` with `{ "job_id", "status": "queued", "poll_url": "/api/export/jobs/{job_id}" }`.
    - When `ai_upscale == "none"` and `async_mode=False`, keep fast synchronous rendering (with DB session released before S3 fetch and render) for backward compatibility.
  - `POST /api/sessions/{session_id}/export-batch`:
    - Validate count (`1..20`, `400` otherwise) and session ownership in a short DB transaction, then enqueue `execute_export_batch_zip_job` on `q:local_cv` via ARQ and return `202 Accepted` with `{ "job_id", "status": "queued", "poll_url": "/api/export/jobs/{job_id}" }`.
    - Worker packages images with stdlib `zipfile.ZIP_STORED` (zero extra dependency, avoiding redundant zlib CPU compression on already-compressed PNG/JPEG/WebP; alternatively `zipstream-ng` may be added to `backend/pyproject.toml` if true chunked streaming ZIP is selected), writes `manifest.json`, stores the ZIP in object storage, emits SSE progress/completion via `publish_sse_event` on `session:{session_id}:events`, and exposes `download_url` (presigned `302` via `GET /api/export/jobs/{job_id}/download` with `X-Batch-Failed-Count`).
- **Batch Asset Loading (`_load_asset_bytes`)**:
  - Collect all unique `(layer.asset_id, layer.mask_asset_id)` UUIDs, run a single `SELECT Asset WHERE Asset.id.in_(ids) AND Asset.user_id == user_id`, close the DB session, then fetch bytes concurrently via `asyncio.gather` bounded by `asyncio.Semaphore(8)`.
- **ONNX Decoder Model (`GET /api/sessions/segmentation/decoder-model`)**:
  - When `SAM_DECODER_CDN_URL` is configured (production), return `302 Found` to the CDN/Nginx static `.onnx` URL.
  - When serving locally, return `FileResponse` (or `X-Accel-Redirect`) instead of `await asyncio.to_thread(model_path.read_bytes)` so multi-MB model binaries never enter Python heap memory.

---

## 4. Multi-Tier Rate Limiting, Docker OTP IP Fix, Auth Cache & Dual-Redis Isolation

### 4.1 Fixing the Docker OTP IP Rate-Limit Bug

- **Root Cause**: `docker-compose.yml:70` runs `uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers` without `--forwarded-allow-ips`. Uvicorn defaults `--forwarded-allow-ips` to `127.0.0.1`, so requests proxied from the `web` Nginx container (Docker bridge IP `172.x.x.x`) are NOT trusted. Consequently, `request.client.host` is always the Nginx container IP, and all users share one `auth:otp_rate:<nginx_ip>` bucket (20 requests/hour total across the entire site!).
- **Fix**:
  - Pass `--forwarded-allow-ips "${UVICORN_FORWARDED_ALLOW_IPS:-127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16}"` (explicit private/Docker CIDR or reverse-proxy IP list, configurable via env; never blind `*` in untrusted networks).
  - Also configure `--workers "${UVICORN_WORKERS:-4}"`, `--limit-concurrency "${UVICORN_LIMIT_CONCURRENCY:-1000}"`, and `--timeout-graceful-shutdown 15`.

### 4.2 Multi-Tier Rate Limiting (Nginx Edge + FastAPI Redis Lua Sliding Window)

- **Layer 1 (Nginx Edge)**:
  - `limit_req_zone $binary_remote_addr zone=api_general:20m rate=30r/s;` (burst 60 nodelay)
  - `limit_req_zone $binary_remote_addr zone=auth_otp:10m rate=5r/m;` (burst 5 nodelay)
  - `limit_conn_zone $binary_remote_addr zone=sse_per_ip:10m;` (`limit_conn sse_per_ip 10;` on SSE locations)
- **Layer 2 (FastAPI Redis Lua Sliding Window Middleware)**:
  - Backed by **Cache Redis** using an atomic Lua sorted-set (`ZREMRANGEBYSCORE` + `ZCARD` + conditional `ZADD` + `PEXPIRE`) script.
  - Identity key: authenticated `user:{user_id}` when JWT/PAT is valid, falling back to `ip:{client_ip}`.
  - Tiered policies (configurable via `Settings`):
    - `auth` (`/api/auth/send-code`, `/api/auth/login`, `/api/auth/register`): 10 req/min per IP + 3 req/min per email for OTP.
    - `export` (`/api/sessions/*/export*`, `/api/batch-jobs/*/export-zip`): 10 req/min per user.
    - `segmentation` (`/api/sessions/*/segment-*`): 30 req/min per user.
    - `agent` (`/api/sessions/*/agent/*`, `/api/sessions/*/tool-runs`): 20 req/min per user.
    - `sse` (`/api/sessions/*/events`, `/api/batch-jobs/*/events`): 20 connects/min per user + per-IP Nginx `limit_conn`.
    - `default` (all other `/api/*`): 120 req/min per user / 60 req/min per IP.
  - On breach: returns HTTP `429 Too Many Requests` with `Retry-After`, `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`, and standard `AppError` JSON envelope using newly added `ErrorCode.RATE_LIMIT_EXCEEDED = "rate_limit.exceeded"` in `backend/app/core/errors.py`.
  - Fail-open with warning log if Cache Redis is transiently unreachable (except auth OTP which fails closed or falls back safely).
- **Atomic OTP Counter (`backend/app/services/email_svc.py`)**:
  - Replace lines 248-250 (`incr` + `if count == 1: expire`) with a single atomic Lua script:
    ```lua
    local current = redis.call('INCR', KEYS[1])
    if current == 1 or redis.call('TTL', KEYS[1]) == -1 then
        redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
    end
    return current
    ```
    guaranteeing the 3600s TTL is always attached even if a worker crashes mid-operation, rejecting counts above 20 with existing `ErrorCode.OTP_IP_RATE_LIMITED` (`"otp.ip_rate_limited"`).

### 4.3 Auth State Cache & Throttled PAT `last_used_at` (`backend/app/api/auth.py`, `backend/app/services/token_svc.py`)

- **JWT User Cache**:
  - After `decode_access_token(token)` extracts `user_uuid`, check Cache Redis `auth:user:{user_uuid}` (JSON of `{id, email, display_name, is_active, ...}`, TTL `60s`).
  - On cache miss, load `User` from Postgres in a short read and populate Cache Redis.
  - On user deactivation, profile update, or password reset, immediately `DEL auth:user:{user_uuid}`.
- **PAT Verification Cache & Write Throttling**:
  - Key Cache Redis by `auth:pat:{token_hash}` (stores `{token_id, user_id, ...}`, TTL `60s`).
  - On `revoke_token(db, user_id, token_id)`, immediately `DEL auth:pat:{token.token_hash}` after committing revocation.
  - Replace per-request `token.last_used_at = datetime.now(UTC); await db.flush()` (`token_svc.py:146-147`) with a Redis throttle guard: `SET auth:pat_touch:{token_id} 1 NX EX 300`. Only when `SET NX` returns `True` (at most once every 5 minutes per PAT), schedule a lightweight background DB `UPDATE api_tokens SET last_used_at = :now WHERE id = :id`.

### 4.4 Atomic Lua `SelectionService` (`backend/app/services/selection_svc.py`)

- Previously, `commit`, `undo`, and `redo` performed `HGETALL` -> Python list slicing -> `HSET` + `EXPIRE`, causing lost updates when rapid brush strokes or point clicks overlap.
- Move `commit`, `undo`, `redo`, and `clear` into atomic Redis Lua scripts executed on **Cache Redis**, performing JSON array slicing (`cjson.decode` / `cjson.encode`), `MAX_SELECTION_HISTORY` truncation, pointer update, `HSET`, and `EXPIRE` in a single atomic Redis command.

### 4.5 Dual-Redis Isolation (`backend/app/core/config.py`, `backend/app/services/queue_svc.py`, `docker-compose.yml`)

| Redis Instance | Env Var | Persistence & Eviction | Stored Workloads |
| :--- | :--- | :--- | :--- |
| **Queue Redis** (`redis`) | `REDIS_URL` (`redis://redis:6379/0`) | `--appendonly yes --maxmemory-policy noeviction` | ARQ job queues, job results, SSE Pub/Sub & Streams (`sse:stream:*`), worker heartbeats. |
| **Cache Redis** (`redis-cache`) | `CACHE_REDIS_URL` (`redis://redis-cache:6379/0`, defaults to `REDIS_URL` in local dev if unset) | `--maxmemory 512mb --maxmemory-policy allkeys-lru --save "" --appendonly no` | SAM float16 embeddings, JWT/PAT auth cache, PAT touch throttle, rate-limit sliding windows, OTP counters, `SelectionService` history, presigned upload intents, export job status cache. |

---

## 5. Nginx Split Routing, Real Health Probes, Production Guardrails & Deployment Topology

### 5.1 Nginx Full Configuration (`frontend/Dockerfile` & `frontend/nginx.conf`)

`frontend/Dockerfile` configures main `/etc/nginx/nginx.conf` (via a dedicated template or `sed`/copy) so worker and FD limits are unlocked:

```nginx
worker_processes auto;
worker_rlimit_nofile 65535;

events {
    worker_connections 16384;
    multi_accept on;
}

http {
    include /etc/nginx/mime.types;
    default_type application/octet-stream;
    sendfile on;
    tcp_nopush on;
    tcp_nodelay on;
    keepalive_timeout 65;

    limit_req_zone $binary_remote_addr zone=api_general:20m rate=30r/s;
    limit_req_zone $binary_remote_addr zone=auth_otp:10m rate=5r/m;
    limit_conn_zone $binary_remote_addr zone=sse_per_ip:10m;

    include /etc/nginx/conf.d/*.conf;
}
```

And `frontend/nginx.conf` (copied to `/etc/nginx/conf.d/default.conf`) splits SSE from normal API traffic and uses a persistent keepalive upstream:

```nginx
upstream api_backend {
    server api:8000;
    keepalive 256;
    keepalive_requests 10000;
    keepalive_timeout 60s;
}

server {
    listen 80;
    server_name _;

    root /usr/share/nginx/html;
    index index.html;

    gzip on;
    gzip_vary on;
    gzip_min_length 1024;
    gzip_types
        text/plain
        text/css
        application/json
        application/javascript
        text/xml
        application/xml
        image/svg+xml
        application/wasm;

    client_max_body_size 52m;

    # 1. Dedicated SSE endpoints: unbuffered, no gzip, long timeout, per-IP conn cap
    location ~ ^/api/(?:sessions|batch-jobs)/[^/]+/events$ {
        limit_conn sse_per_ip 10;
        proxy_pass http://api_backend;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Connection "";

        gzip off;
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }

    # 2. Strict edge rate limit on OTP endpoint
    location = /api/auth/send-code {
        limit_req zone=auth_otp burst=5 nodelay;
        limit_req_status 429;
        proxy_pass http://api_backend;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Connection "";
        proxy_read_timeout 30s;
    }

    # 3. Standard REST API: MUST use `location /api/` (NO `^~` modifier) so regex SSE
    #    location above is never shadowed by prefix precedence.
    location /api/ {
        limit_req zone=api_general burst=60 nodelay;
        limit_req_status 429;
        proxy_pass http://api_backend;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Connection "";

        gzip on;
        proxy_buffering on;
        proxy_buffers 16 16k;
        proxy_busy_buffers_size 32k;
        proxy_read_timeout 60s;
        proxy_send_timeout 60s;
    }

    # 4. Immutable static assets including ONNX Runtime WASM (negative lookahead excludes /api/)
    location ~* ^(?!/api/).*\.(?:css|js|mjs|wasm|png|jpe?g|gif|svg|webp|ico|woff2?)$ {
        add_header Cache-Control "public, max-age=2592000, immutable";
        try_files $uri =404;
    }

    # 5. Isolated ONNX model distribution (never falls back to index.html, excludes /api/)
    location ~* ^(?!/api/).*\.onnx$ {
        default_type application/octet-stream;
        add_header Cache-Control "public, max-age=2592000, immutable" always;
        try_files $uri =404;
    }

    location = /index.html {
        add_header Cache-Control "no-cache";
    }

    location / {
        try_files $uri /index.html;
    }
}
```

### 5.2 Real Health Probes (`backend/app/main.py`)

- `GET /api/health/live`: Zero-I/O process liveness probe returning `200 OK` (`{"status": "alive"}`).
- `GET /api/health/ready`:
  - Immediately returns `503 Service Unavailable` if `app.state.shutdown_event.is_set()` (graceful drain).
  - Concurrently executes with `asyncio.wait_for(..., timeout=2.0)`:
    1. Postgres `SELECT 1` via `engine.connect()`.
    2. Queue Redis `PING` via `get_redis_client().ping()`.
    3. Cache Redis `PING` via `get_cache_redis_client().ping()` (skipped/deduplicated if same URL as Queue Redis).
  - Returns `200 OK` (`{"status": "ready", "checks": {"database": "ok", "redis_queue": "ok", "redis_cache": "ok"}}`) or `503 Service Unavailable` with failing check names.
- `GET /api/health`: Kept as a backward-compatible alias invoking the readiness check (or returning `MessageResponse` on 200 and `503` on dependency failure) so existing health scripts continue to work.

### 5.3 Production Guardrails (`backend/app/core/config.py`, `backend/app/main.py`)

In `Settings._validate_production_guardrails()` (`@model_validator(mode="after")`):
- When `self.env == "production"`:
  1. Reject `DEFAULT_SECRET_KEY` (existing rule).
  2. Force `self.debug = False` (ensuring SQLAlchemy `echo=False`, `X-Debug-OTP` header never emitted in `auth.py`, and FastAPI `docs_url=None`, `redoc_url=None`, `openapi_url=None` in `main.py`).
  3. Reject `self.storage_provider == "local"` with a readable `ValueError` requiring S3/R2/RustFS object storage in production.

### 5.4 Backend `jemalloc` & Docker Compose PgBouncer Topology (`backend/Dockerfile`, `docker-compose.yml`)

- **`backend/Dockerfile`**:
  - Install `libjemalloc2` alongside `libvips42`, `fonts-noto-cjk`, `fontconfig`.
  - Create an architecture-independent symlink `/usr/local/lib/libjemalloc.so.2` pointing to the installed `/usr/lib/*-linux-gnu/libjemalloc.so.2`, and set:
    ```dockerfile
    ENV LD_PRELOAD="/usr/local/lib/libjemalloc.so.2" \
        MALLOC_CONF="background_thread:true,dirty_decay_ms:5000,muzzy_decay_ms:5000"
    ```
- **`docker-compose.yml` Topology**:
  - `postgres` (`postgres:17-alpine`, tuned `max_connections=200`)
  - `pgbouncer` (`edoburu/pgbouncer:v1.23.1-p0` or equivalent pinned PgBouncer image):
    - `POOL_MODE=transaction`
    - `MAX_CLIENT_CONN=1000`
    - `DEFAULT_POOL_SIZE=50`
    - `RESERVE_POOL_SIZE=10`
    - `IGNORE_STARTUP_PARAMETERS=extra_float_digits`
    - Depends on `postgres` (`service_healthy`).
  - `redis` (Queue Redis, `--appendonly yes --maxmemory-policy noeviction`)
  - `redis-cache` (Cache Redis, `--maxmemory 512mb --maxmemory-policy allkeys-lru --save "" --appendonly no`)
  - `migrate` connects directly to `postgres:5432` with `DB_PGBOUNCER_MODE: "false"` (bypassing PgBouncer for DDL/advisory locks).
  - `api` and all 4-queue workers connect to `pgbouncer:5432` via `DATABASE_URL` with `DB_PGBOUNCER_MODE: "true"`, `redis:6379/0` via `REDIS_URL`, and `redis-cache:6379/0` via `CACHE_REDIS_URL`.
  - **4-Queue Worker Orchestration**: `docker-compose.yml` orchestrates queue-specialized worker services sharing the `ai-photo-backend` image with `DB_PGBOUNCER_MODE: "true"`:
    - `worker-io-cloud` (`q:io_cloud`), `worker-local-cv` (`q:local_cv`), `worker-batch-item` (`q:batch_item`), and `worker-control` (`q:control`)—each running `arq` against its dedicated Wave 1 `WorkerSettings` class / queue binding.
  - `api` command: `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${UVICORN_WORKERS:-4} --limit-concurrency ${UVICORN_LIMIT_CONCURRENCY:-1000} --timeout-graceful-shutdown 15 --proxy-headers --forwarded-allow-ips "${UVICORN_FORWARDED_ALLOW_IPS:-127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16}"`.
  - `api` healthcheck targets `http://127.0.0.1:8000/api/health/ready`.
