# Tasks: Scale API Gateway, SSE Fan-Out & Production Runtime

> **Wave 2 Prerequisite**: Execute after Wave 1 (`scale-db-storage-media`, `scale-worker-provider-resilience`, `scale-agent-vlm-async`, `scale-frontend-resilience`) is merged. All modifications MUST remain strictly within Wave 2's exclusive file domain.

## 1. Dual-Redis Pools, 4-Queue Routing, SSE Multiplexer & Graceful Shutdown

- [x] 1.1 Update `backend/app/core/config.py` and `backend/app/services/queue_svc.py` to add `CACHE_REDIS_URL` (dual-Redis isolation), `SSE_PUBSUB_SHARDS`, explicit Redis pool bounds (`max_connections=200, socket_timeout=5.0, health_check_interval=30`), `asyncio.Lock` double-checked locking around `get_arq_pool()`, 4-queue `_queue_name` routing (`q:io_cloud`, `q:local_cv`, `q:batch_item`, `q:control`) on enqueue + `abort_tool_job`, and unified `publish_sse_event` (`XADD sse:stream:{channel}` + `PUBLISH`). Wire `sam_embedding_svc.py`, `vision_observe_svc.py`, and `usage_svc.py` to `get_cache_redis_client()`.
  - Verify: `cd backend && uv run pytest tests/test_runtime_hardening.py tests/test_sam_embedding.py tests/test_vision_observe.py tests/test_usage_dashboard.py -q`
- [x] 1.2 Implement `SSEPubSubMultiplexer` (1~4 sharded Redis Pub/Sub connections, `channel -> set[asyncio.Queue(maxsize=64)]` fan-out, slow-consumer eviction, reconnect supervisor) and Redis Streams replay deduplication; add `tests/test_sse_multiplexer.py`（新建测试文件）.
  - Verify: `cd backend && uv run pytest tests/test_sse_multiplexer.py tests/test_events.py -q`
- [x] 1.3 Refactor `backend/app/api/events.py` and `backend/app/api/batch.py` SSE endpoints to use `SSEPubSubMultiplexer`, consolidate the 3 connect-time DB checkouts into 1 short transaction, support both `Last-Event-ID` Header and `last_event_id` Query parameter (Header takes precedence over Query), and exit immediately when `app.state.shutdown_event` is set.
  - Verify: `cd backend && uv run pytest tests/test_events.py tests/test_batch_pipeline.py -q`
- [x] 1.4 Update `backend/app/main.py` `lifespan` to inject `app.state.shutdown_event`, call Wave 1 startup hooks (`configure_pyvips_runtime()`, `storage_service.startup()`, `llm_factory.startup()`), start/stop `SSEPubSubMultiplexer`, and drain SSE connections before disposing pools.
  - Verify: `cd backend && uv run pytest tests/test_runtime_hardening.py tests/test_events.py -q`

## 2. Short Transaction Boundaries, Presigned URLs & Async Export

- [x] 2.1 Refactor `backend/app/api/assets.py` to add `POST /api/assets/presign` and `POST /api/assets/complete`, switch `GET /api/assets/{asset_id}` to short-transaction ownership check + `302` Presigned/CDN redirect (or `FileResponse` / `X-Accel-Redirect` in local mode), and harden `POST /api/assets/upload` with 256KB chunked `SpooledTemporaryFile` (`413` on overflow) + orphan object cleanup on DB commit failure; add `tests/test_presigned_assets.py`（新建测试文件）.
  - Verify: `cd backend && uv run pytest tests/test_presigned_assets.py tests/test_storage.py -q`
- [x] 2.2 Refactor `backend/app/api/sessions.py` (`import_psd_session`), `backend/app/api/segmentation.py` (`segment_point`, `segment_embedding`, `get_sam_decoder_model`), and `backend/app/api/selection.py` (`_store_mask_upload`) to release DB transactions before all file/S3/provider I/O, stream-read uploads in 256KB chunks (`413` on overflow), clean up orphan objects on DB failure, and serve ONNX decoder models via CDN `302` or `FileResponse` / `X-Accel-Redirect`.
  - Verify: `cd backend && uv run pytest tests/test_sessions.py tests/test_psd_interop.py tests/test_segmentation.py tests/test_selection.py -q`
- [x] 2.3 Refactor `backend/app/api/export.py` and `backend/app/api/batch.py` (`export_batch_job_zip`): optimize `_load_asset_bytes` with single `IN (...)` DB query + `asyncio.gather(Semaphore(8))`, offload `export_batch_zip` and AI-upscaled `export_composite_image` to ARQ async jobs (`202 Accepted` on `q:local_cv` / `q:io_cloud`), and package ZIPs with stdlib `ZIP_STORED` (or add `zipstream-ng` in `backend/pyproject.toml`) without holding DB sessions.
  - Verify: `cd backend && uv run pytest tests/test_export.py tests/test_export_fidelity.py tests/test_commercial_export.py tests/test_batch_pipeline.py -q`

## 3. Multi-Tier Rate Limiting, Auth Cache & Atomic Lua Services

- [x] 3.1 Add `ErrorCode.RATE_LIMIT_EXCEEDED = "rate_limit.exceeded"` to `backend/app/core/errors.py`, implement FastAPI Redis Lua sliding-window rate-limiting middleware (tiered by User ID + Client IP for `auth`, `export`, `segmentation`, `agent`, `sse`, `default`) registered in `backend/app/main.py`, and update `backend/app/services/email_svc.py` OTP IP counter to use an atomic Redis Lua `INCR + EXPIRE` script (`ErrorCode.OTP_IP_RATE_LIMITED` = `"otp.ip_rate_limited"`); add `tests/test_rate_limit.py`（新建测试文件）.
  - Verify: `cd backend && uv run pytest tests/test_rate_limit.py tests/test_error_codes.py tests/test_auth.py -q`
- [x] 3.2 Update `backend/app/api/auth.py` and `backend/app/services/token_svc.py` to cache active JWT user and PAT verification state in Cache Redis (TTL 60s, immediate invalidation on revocation/deactivation/password reset) and throttle PAT `last_used_at` updates via `SET NX EX 300`.
  - Verify: `cd backend && uv run pytest tests/test_auth.py tests/test_mcp_server.py -q`
- [x] 3.3 Rewrite `backend/app/services/selection_svc.py` (`commit`, `undo`, `redo`, `clear`) to execute atomic Redis Lua scripts on Cache Redis, preventing concurrent lost updates.
  - Verify: `cd backend && uv run pytest tests/test_selection.py -q`

## 4. Health Probes, Production Guardrails, Nginx, Compose & Contract Sync

- [x] 4.1 Split `/api/health/live` and `/api/health/ready` (concurrent 2s timeout probing Postgres `SELECT 1`, Queue Redis `PING`, and Cache Redis `PING`, returning `503` during shutdown or dependency failure) in `backend/app/main.py`, and add `ENV=production` guardrails in `backend/app/core/config.py` (force `debug=False`, disable `/docs`/`/redoc`/`X-Debug-OTP`/SQL echo, reject `storage_provider == "local"`).
  - Verify: `cd backend && uv run pytest tests/test_config.py tests/test_cors.py tests/test_runtime_hardening.py -q`
- [x] 4.2 Update `frontend/nginx.conf` and `frontend/Dockerfile` to split regex SSE `location ~ ^/api/(?:sessions|batch-jobs)/[^/]+/events$` (unbuffered, gzip off, 3600s, `limit_conn sse_per_ip`) from standard `location /api/` (**without `^~`** so SSE regex is never shadowed; `proxy_buffering on`, `gzip on`, 60s, `limit_req`), configure `upstream api_backend { keepalive 256; }`, set `worker_rlimit_nofile 65535; worker_connections 16384;`, and verify both `nginx -t` and live route precedence (SSE unbuffered / no gzip vs REST buffered / gzip).
  - Verify: `docker build -t ai-photo-web-test frontend && docker run --rm ai-photo-web-test nginx -t && grep -nE 'location /api/|location ~ \^/api/' frontend/nginx.conf && ! grep -n 'location \^~ /api/' frontend/nginx.conf`
- [x] 4.3 Update `backend/Dockerfile` to install `libjemalloc2` with `LD_PRELOAD` and `MALLOC_CONF`, and update `docker-compose.yml` to add `pgbouncer` (`transaction` pool mode), `redis-cache` (`--maxmemory 512mb --maxmemory-policy allkeys-lru`), `DB_PGBOUNCER_MODE=true` on `api` and all 4-queue workers (`q:io_cloud`, `q:local_cv`, `q:batch_item`, `q:control`), Uvicorn `--workers`, `--limit-concurrency`, `--timeout-graceful-shutdown 15`, and `--forwarded-allow-ips`, and `/api/health/ready` healthcheck.
  - Verify: `docker compose --profile app config --quiet && docker build -t ai-photo-backend-test backend`
- [x] 4.4 Synchronize `openapi.json` and generated frontend API client (`pnpm gen:api`) for the new Presigned URL, async export, and health endpoints, then run full backend lint, format check, typecheck, and regression test suite.
  - Verify: `cd backend && uv run python -c "import json; from app.main import app; open('../openapi.json', 'w').write(json.dumps(app.openapi(), indent=2))" && cd ../frontend && pnpm gen:api && cd ../backend && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest -q`
