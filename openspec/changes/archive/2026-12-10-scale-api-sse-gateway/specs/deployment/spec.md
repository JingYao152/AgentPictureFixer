# Delta Specification: `deployment`

## MODIFIED Requirements

### Requirement: Production backend image

The repository SHALL provide `backend/Dockerfile` on Python 3.13 with `libvips42`, CJK fonts, and `libjemalloc2` (`LD_PRELOAD` + `MALLOC_CONF`), running as a non-root user on port 8000 for both API and ARQ worker commands. On startup, the API `lifespan` SHALL invoke `configure_pyvips_runtime()`, `storage_service.startup()`, and `llm_factory.startup()`.

#### Scenario: Runtime dependencies are present

- **WHEN** the backend image is built and started
- **THEN** `python -c "import pyvips"` MUST succeed, `fc-list :lang=zh` MUST list at least one installed font, and `LD_PRELOAD` MUST point to an existing `libjemalloc.so.2` binary.

#### Scenario: Application runs as non-root

- **WHEN** the backend image is inspected at runtime
- **THEN** the effective user ID MUST NOT be `0`.

#### Scenario: One image serves both processes

- **WHEN** the stack starts
- **THEN** the API and worker containers MUST use the same backend image with different commands
- **AND** both MUST become healthy.

#### Scenario: Build context excludes local state

- **WHEN** the backend image is built
- **THEN** the image MUST NOT contain a `.env` file, a local `.venv`, local `storage/` contents, or test caches.

#### Scenario: Startup lifespan initializes Wave 1 runtime hooks

- **WHEN** the FastAPI application starts
- **THEN** `lifespan` MUST invoke `configure_pyvips_runtime()`, `await storage_service.startup()`, and `await llm_factory.startup()`, and cleanly invoke their shutdown counterparts on exit.

### Requirement: Production web image and reverse proxy

`frontend/Dockerfile` and `frontend/nginx.conf` SHALL serve the SPA through nginx with `worker_rlimit_nofile 65535`, `worker_connections 16384`, and `upstream api_backend { keepalive 256; }`. Nginx SHALL split regex SSE routes (unbuffered, gzip off, `3600s`, `limit_conn`) from standard `location /api/` (WITHOUT `^~` so SSE regex is never shadowed, with `proxy_buffering on`, `gzip on`, `60s`, `limit_req`), while preserving `.wasm` and isolated `.onnx` immutable static serving with `=404`.

#### Scenario: SPA deep link resolves

- **WHEN** a client requests a client-side route such as `/editor/<session_id>` directly
- **THEN** the web server MUST return the application's `index.html`.

#### Scenario: API requests reach the backend

- **WHEN** a client requests `/api/health` or `/api/sessions` through the web port with `Accept-Encoding: gzip`
- **THEN** the request MUST be forwarded via `api_backend` keepalive upstream with `proxy_buffering on`, `gzip on`, and `60s` timeout.

#### Scenario: Event stream is not buffered

- **WHEN** a client subscribes to a session or batch event stream through the web port with `Accept-Encoding: gzip`
- **THEN** nginx MUST match the regex SSE location (not shadowed by `location /api/`), deliver events incrementally without buffering or `Content-Encoding: gzip`, and cap per-IP concurrent SSE connections via `limit_conn`.

#### Scenario: Upload boundary matches the application

- **WHEN** a client uploads an image at the application's 20 MB limit (or 50 MB PSD) through the web port
- **THEN** the request MUST reach the API and be evaluated by the application's own size validation.

#### Scenario: ONNX Runtime WASM assets are served with wasm MIME, immutable caching, and gzip

- **WHEN** a client requests a built `.wasm` asset under `/assets/` with `Accept-Encoding: gzip`
- **THEN** nginx MUST serve the asset with `Content-Type: application/wasm`, `Content-Encoding: gzip`, `Vary: Accept-Encoding`, and `Cache-Control` containing `public` and `immutable`
- **AND** requesting a nonexistent `.wasm` path MUST return `404` rather than `index.html`.

#### Scenario: ONNX model assets are served via isolated location block

- **WHEN** a client requests a `.onnx` asset through nginx
- **THEN** nginx MUST serve existing `.onnx` files with `Content-Type: application/octet-stream` and `Cache-Control: public, max-age=2592000, immutable` without overriding `mime.types` for other static extensions
- **AND** requesting a nonexistent `.onnx` path MUST return `404` rather than `index.html`.

#### Scenario: Edge rate limiting protects OTP and general API endpoints

- **WHEN** a single IP floods `/api/auth/send-code` beyond the `auth_otp` burst limit
- **THEN** nginx MUST reject excess requests at the edge with HTTP `429`.

### Requirement: Full-stack compose profile

`docker-compose.yml` SHALL provide `postgres`, `pgbouncer` (`transaction` mode), `redis` (AOF, `noeviction`), and `redis-cache` (`--maxmemory`, `allkeys-lru`) plus `app` profile services (`migrate`, `api`, 4-queue workers for `q:io_cloud`/`q:local_cv`/`q:batch_item`/`q:control`, and `web`). `api` and workers SHALL set `DB_PGBOUNCER_MODE=true`; `api` SHALL launch Uvicorn with `--workers`, `--limit-concurrency`, `--timeout-graceful-shutdown 15`, `--proxy-headers`, and `--forwarded-allow-ips`.

#### Scenario: Complete stack starts with the app profile

- **WHEN** an operator runs `docker compose --profile app up -d`
- **THEN** Postgres, PgBouncer, Queue Redis, Cache Redis, migration, API, 4-queue workers (`q:io_cloud`, `q:local_cv`, `q:batch_item`, `q:control`), and web services MUST start with `DB_PGBOUNCER_MODE=true` on API and workers
- **AND** the application MUST be reachable through the web port.

#### Scenario: Infrastructure-only workflow is unchanged

- **WHEN** an operator runs `docker compose up -d` without a profile
- **THEN** only infrastructure services (`postgres`, `pgbouncer`, `redis`, `redis-cache`) MUST start
- **AND** no API, worker, migration, or web container MUST be created.

#### Scenario: Migration gates application startup

- **WHEN** the migration service has not completed successfully
- **THEN** the API and worker MUST NOT start.

#### Scenario: Docker proxied requests preserve real client IP for OTP rate limiting

- **WHEN** two distinct external clients request `POST /api/auth/send-code` through the `web` Nginx container with different `X-Forwarded-For` addresses
- **THEN** Uvicorn with `--proxy-headers` and `--forwarded-allow-ips` MUST resolve each client's real IP into `request.client.host` rather than sharing Nginx's Docker bridge IP.

### Requirement: Configuration and secret handling

Deployment configuration SHALL enter via environment variables documented in `.env.example`, with zero credentials baked into images. When `ENV=production`, `Settings` SHALL refuse default `SECRET_KEY`, refuse `STORAGE_PROVIDER=local`, force `debug=False` (disabling SQL `echo`, `X-Debug-OTP`, `/docs`, `/redoc`), and mark auth cookies `Secure`.

#### Scenario: Production rejects the default secret

- **WHEN** `ENV=production` and `SECRET_KEY` is left at the built-in default
- **THEN** the API and worker MUST fail to start with a readable error naming `SECRET_KEY`.

#### Scenario: Production accepts an explicit secret

- **WHEN** `ENV=production` and `SECRET_KEY` is set to a non-default value with non-local `STORAGE_PROVIDER`
- **THEN** the API and worker MUST start normally.

#### Scenario: Production cookies are secure

- **WHEN** a user authenticates through a production deployment
- **THEN** the authentication cookie MUST be `HttpOnly`, `SameSite=Lax`, and `Secure`.

#### Scenario: Credentials enter at runtime

- **WHEN** the images are built
- **THEN** no provider API key, database password, or JWT secret MUST be present in the image content.

#### Scenario: Production rejects local storage provider

- **WHEN** `ENV=production` and `STORAGE_PROVIDER=local`
- **THEN** `Settings()` MUST raise a `ValueError` naming `STORAGE_PROVIDER` and refusing startup.

#### Scenario: Production forces debug off and disables interactive docs and `X-Debug-OTP`

- **WHEN** `ENV=production` (even if `DEBUG=true` is set in the environment)
- **THEN** `settings.debug` MUST resolve to `False`, `/docs` and `/redoc` MUST return `404`, SQL `echo` MUST be disabled, and `POST /api/auth/send-code` MUST NOT emit `X-Debug-OTP`.

### Requirement: Health checks and schema migration

The API SHALL expose `/api/health/live` (zero-I/O liveness) and `/api/health/ready` (concurrent 2s timeout probing Postgres `SELECT 1`, Queue Redis `PING`, and Cache Redis `PING`, returning `503` on failure or shutdown), keeping `/api/health` compatible. `docker-compose.yml` SHALL probe `/api/health/ready`, `arq --check`, and `/` on web, gated by idempotent `alembic upgrade head`.

#### Scenario: All application services report healthy

- **WHEN** the app profile has finished starting
- **THEN** `docker compose --profile app ps` MUST report the API, worker, and web services as healthy.

#### Scenario: Fresh database is migrated

- **WHEN** the stack starts against an empty database volume
- **THEN** the migration service MUST create the current schema before the API accepts traffic
- **AND** user registration MUST succeed.

#### Scenario: Repeated startup is idempotent

- **WHEN** the stack is restarted against an already migrated database
- **THEN** the migration service MUST exit successfully without duplicating schema changes.

#### Scenario: Worker health is observable

- **WHEN** the worker has been running for at least 60 seconds
- **THEN** `arq --check app.worker.worker.WorkerSettings` MUST return a successful exit status.

#### Scenario: Readiness probe returns 503 when database or Redis is unreachable or during shutdown

- **WHEN** Postgres or either Redis instance is unreachable (or times out after 2 seconds) or `shutdown_event` is set
- **THEN** `GET /api/health/ready` MUST return HTTP `503 Service Unavailable` identifying the failing dependency
- **AND** `GET /api/health/live` MUST still return HTTP `200` while the process is running.
