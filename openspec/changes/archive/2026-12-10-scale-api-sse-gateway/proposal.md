# Proposal: Scale API Gateway, SSE Fan-Out & Production Runtime (`scale-api-sse-gateway`)

## Why

Source audit of the API gateway, SSE streaming, asset I/O, authentication, and container deployment layers identified four high-concurrency bottlenecks and production hazards that block scaling beyond a few hundred concurrent users:

1. **Unbounded Redis Pub/Sub connections & non-graceful SSE shutdown** (`backend/app/api/events.py:76-156`, `backend/app/api/batch.py:606-641`, `backend/app/main.py:48-59`, `backend/app/services/queue_svc.py:24-46`): Every SSE client opens a dedicated Redis Pub/Sub connection (`redis_client.pubsub()`), causing 5,000 concurrent SSE connections to exhaust 5,000 Redis sockets. Connecting performs 3 separate DB pool checkouts (`get_stream_user`, `require_owned_session`, `_load_snapshot`), events lack monotonic IDs for `Last-Event-ID` resume, `lifespan` has no shutdown signal for active generators, and `get_arq_pool()` lacks an `asyncio.Lock` and explicit Redis pool bounds.
2. **DB connections held across file/S3/render I/O & synchronous event-loop blocking exports** (`backend/app/api/assets.py:50-193`, `backend/app/api/sessions.py:395-485`, `backend/app/api/export.py:232-244, 396-664`, `backend/app/api/batch.py:472-561`, `backend/app/api/segmentation.py:225-429`, `backend/app/api/selection.py:148-155`): Uploads read full payloads into memory (`await file.read()`) while holding DB transactions, binary downloads proxy full S3/local bytes through FastAPI, `_load_asset_bytes` issues N+1 DB queries + serial storage reads, `export_batch_zip` (up to 20 images with `ZIP_DEFLATED`) and AI-upscaled `export_composite_image` block API workers, and the ONNX decoder model is read into Python RAM per request.
3. **Global OTP IP rate-limit bug in Docker, missing multi-tier rate limiting, hot-path DB auth & single-Redis OOM risk** (`docker-compose.yml:34, 70`, `backend/app/api/auth.py:61-121, 160-161`, `backend/app/services/email_svc.py:246-256`, `backend/app/services/token_svc.py:121-148`, `backend/app/services/selection_svc.py:162-288`, `backend/app/core/config.py:81`): Uvicorn runs `--proxy-headers` without `--forwarded-allow-ips`, so all Docker traffic shares Nginx's bridge IP as `request.client.host`, triggering the 20/hr OTP IP limit globally (`429` for all users). Auth hits Postgres on every request (and PAT `last_used_at` flushes a write every call), `email_svc` OTP counting and `SelectionService` history updates are non-atomic, and multi-MB SAM embeddings share the AOF queue Redis without `maxmemory` eviction.
4. **Nginx proxy bottlenecks, shallow health checks & missing production guardrails** (`frontend/nginx.conf:26-41`, `frontend/Dockerfile:13-15`, `backend/Dockerfile`, `backend/app/main.py:67-68, 172-184`, `docker-compose.yml`): Nginx disables buffering and gzip across all `/api/` routes (not just SSE) with a 3600s timeout, lacks upstream keepalive and high `worker_connections`, `/api/health` never probes Postgres or Redis, `ENV=production` still permits `debug=True` (exposing `/docs`, SQL echo, `X-Debug-OTP`) and `storage_provider="local"`, and the backend container lacks `jemalloc` and PgBouncer topology.

### Execution Wave & File Boundary

- **Wave 2**: Developed after the four Wave 1 worktrees (`scale-db-storage-media`, `scale-worker-provider-resilience`, `scale-agent-vlm-async`, `scale-frontend-resilience`) are merged, converging the entry gateway, SSE fan-out, short-transaction APIs, direct-to-storage transfer, and production deployment topology.
- **Exclusive file domain**:
  - `backend/app/main.py`, `backend/app/core/config.py`, `backend/app/core/errors.py`, `backend/pyproject.toml`
  - `backend/app/api/events.py`, `backend/app/api/auth.py`, `backend/app/api/assets.py`, `backend/app/api/export.py`, `backend/app/api/sessions.py`, `backend/app/api/batch.py`, `backend/app/api/segmentation.py`, `backend/app/api/selection.py`
  - `backend/app/services/queue_svc.py`, `backend/app/services/selection_svc.py`, `backend/app/services/token_svc.py`, `backend/app/services/email_svc.py` (plus Cache Redis client wiring in `sam_embedding_svc.py`, `vision_observe_svc.py`, `usage_svc.py`)
  - `frontend/nginx.conf`, `frontend/Dockerfile`, `backend/Dockerfile`, `docker-compose.yml`

## What Changes

- **In-Process Redis Pub/Sub Multiplexer, Graceful Shutdown & `Last-Event-ID`**:
  - Introduce an in-process Redis Pub/Sub multiplexer (1~4 sharded connections per API process) fanning out to per-client bounded `asyncio.Queue(maxsize=64)` queues with slow-consumer eviction.
  - Inject global `shutdown_event` in FastAPI `lifespan` to drain SSE generators immediately on SIGTERM alongside Uvicorn `--timeout-graceful-shutdown 15`.
  - Consolidate SSE connect DB checkouts from 3 down to 1 short transaction, add unified `publish_sse_event` (Redis Stream `sse:stream:{channel}` + `PUBLISH`) with monotonic event IDs supporting both `Last-Event-ID` Header and `last_event_id` Query fallback (Header takes precedence), route ARQ producers & `abort_tool_job` across the 4 queues (`q:io_cloud`, `q:local_cv`, `q:batch_item`, `q:control`), guard `get_arq_pool()` with `asyncio.Lock`, and configure Redis pools (`max_connections=200, socket_timeout=5.0, health_check_interval=30`).
- **Short Transaction Boundaries, Async Export & S3/R2 Presigned URL Direct Transfer**:
  - Release DB transactions before all file, S3/R2, pyvips/PSD, and AI provider I/O across `assets.py`, `sessions.py`, `export.py`, `batch.py`, `segmentation.py`, and `selection.py`.
  - Add two-stage Presigned URL upload (`POST /api/assets/presign` + `POST /api/assets/complete`) and authenticated `302` redirect on `GET /api/assets/{asset_id}` (with `FileResponse` / `X-Accel-Redirect` in local mode); stream fallback direct uploads in 256KB chunks into `SpooledTemporaryFile` (aborting immediately with `413` on overflow) and delete orphan objects if DB commit fails.
  - Offload `export_batch_zip` and AI-upscaled `export_composite_image` to ARQ async jobs (`ZIP_STORED` or `zipstream-ng`), batch `_load_asset_bytes` via `IN (...)` + `asyncio.gather(Semaphore(8))`, and offload ONNX decoder model delivery to Nginx/CDN static serving.
- **Multi-Tier Rate Limiting, Docker OTP IP Fix, Auth Cache & Dual-Redis Isolation**:
  - Configure Uvicorn `--forwarded-allow-ips`, `--workers`, and `--limit-concurrency` to fix the Docker shared-IP OTP `429` bug.
  - Add Nginx `limit_req_zone` / `limit_conn_zone` (per-IP SSE cap) and FastAPI Redis Lua sliding-window rate limiting tiered by User ID + IP across auth, export, segmentation, Agent, and SSE routes; make `email_svc` OTP IP counting atomic via Redis Lua `INCR + EXPIRE`.
  - Cache JWT/PAT auth state in Cache Redis (TTL 60s, immediate delete on revocation), throttle PAT `last_used_at` updates via `SET NX EX 300`, rewrite `SelectionService` mutations with atomic Redis Lua scripts, and split Queue Redis (`REDIS_URL`, AOF, `noeviction`) from Cache Redis (`CACHE_REDIS_URL`, `--maxmemory`, `allkeys-lru`).
- **Nginx Route Splitting, Real Health Probes, Production Guardrails & PgBouncer/jemalloc Deployment**:
  - Split Nginx SSE regex `location` (unbuffered, gzip off, 3600s) from standard `location /api/` (removing `^~` so SSE regex is never shadowed, with `proxy_buffering on`, `gzip on`, 60s), add `upstream api_backend { keepalive 256; }`, and tune `worker_rlimit_nofile 65535; worker_connections 16384;`.
  - Split `/api/health/live` and `/api/health/ready` (concurrent 2s timeout probe of Postgres `SELECT 1` + Queue/Cache Redis `PING`).
  - Enforce `ENV=production` guardrails in `Settings` (force `debug=False`, disable SQL `echo`, `X-Debug-OTP`, and `/docs`/`/redoc`, and reject `storage_provider == "local"`).
  - Bundle `jemalloc` in `backend/Dockerfile`, wire Wave 1 startup hooks (`configure_pyvips_runtime()`, `storage_service.startup()`, `llm_factory.startup()`) in `main.py` lifespan, add PgBouncer (`DB_PGBOUNCER_MODE=true` for `api` and `worker`) + `redis-cache` + 4-queue Worker orchestration to `docker-compose.yml`, register `ErrorCode.RATE_LIMIT_EXCEEDED` in `errors.py`, and sync `openapi.json` / frontend generated SDK (`pnpm gen:api`).

## Capabilities

### New Capabilities

- `api-gateway-and-sse-fanout`: In-process Redis Pub/Sub SSE multiplexer with slow-consumer eviction, `Last-Event-ID` resume, graceful shutdown draining, multi-tier Redis Lua rate limiting, Redis-backed JWT/PAT auth caching with throttled `last_used_at`, atomic Lua `SelectionService` & OTP counters, two-stage Presigned URL asset upload/download, and short-transaction API boundaries.

### Modified Capabilities

- `cloud-models-sam-and-export`: Migrate batch ZIP and AI-upscaled single exports to ARQ async jobs with `ZIP_STORED` / streaming packaging, batch-load layer assets via `IN (...)` + bounded concurrency, serve ONNX decoder models via Nginx/CDN rather than Python RAM, and enforce atomic Redis Lua persistence for `SelectionService`.
- `deployment`: Split Nginx SSE vs. standard `/api/` locations with keepalive upstreams, rate/connection limits, and high file-descriptor/worker limits; add PgBouncer and dual-Redis (`redis` + `redis-cache`) topology to `docker-compose.yml`; add `/api/health/live` and `/api/health/ready`; enforce `ENV=production` guardrails (no `debug`, no `local` storage); and ship `jemalloc` + Uvicorn multi-worker / `--forwarded-allow-ips` / `--timeout-graceful-shutdown 15` in the backend runtime.

## Impact

- **Backend Gateway, APIs & Services**: `backend/app/main.py`, `backend/app/core/config.py`, `backend/app/core/errors.py`, `backend/pyproject.toml`, `backend/app/api/{events,auth,assets,export,sessions,batch,segmentation,selection}.py`, `backend/app/services/{queue_svc,selection_svc,token_svc,email_svc,sam_embedding_svc,vision_observe_svc,usage_svc}.py`.
- **Edge Proxy, Containers & SDK**: `frontend/nginx.conf`, `frontend/Dockerfile`, `backend/Dockerfile`, `docker-compose.yml`, `openapi.json` + `pnpm gen:api`.
- **LayerDocument / ToolSpec Contracts**: `LayerDocument` schema and registered `ToolSpec` definitions remain unchanged; new API contracts (`POST /api/assets/presign`, `POST /api/assets/complete`, async export job responses, `/api/health/live`, `/api/health/ready`) are additive and strictly typed in FastAPI/Pydantic.
