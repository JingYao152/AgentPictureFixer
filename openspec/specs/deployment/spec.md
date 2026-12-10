# deployment Specification

## Purpose
Provide a reproducible, single-command deployment of the API, asynchronous worker, and web client on any Docker host, without requiring a local Python or Node toolchain, while preserving the existing development workflow and keeping credentials out of images.

## Requirements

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

### Requirement: Persistent data volumes

Postgres data, Redis append-only data, and local object storage SHALL be stored in named volumes so that container recreation and `docker compose down` preserve users, sessions, revisions, and assets. Removing volumes SHALL require the explicit destructive command `docker compose down -v`, which the deployment documentation identifies as a full reset.

#### Scenario: Restart preserves application data

- **WHEN** the API, worker, and web containers are recreated without removing volumes
- **THEN** previously registered users, sessions, revisions, and assets MUST remain accessible.

#### Scenario: Down and up preserves application data

- **WHEN** the stack is stopped with `docker compose --profile app down` and started again
- **THEN** application data MUST remain accessible.

#### Scenario: Volume removal resets the stack

- **WHEN** the operator runs `docker compose --profile app down -v`
- **THEN** the next start MUST begin with an empty database and empty local storage.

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

### Requirement: Deployment documentation

The repository SHALL provide `docs/deployment.md` covering prerequisites, quickstart, required environment variables, health and log commands, migration and rollback, destructive volume reset, the HTTPS requirement for non-localhost production, and the fact that vision models are cloud-hosted and require no GPU or model volume. The document SHALL be sufficient for an operator to go from a fresh clone to a working login page on localhost. In addition, `docs/deployment.md` SHALL document `CORS_ALLOW_ORIGINS` configuration and include a Staging/Production **Release Readiness Verification** section covering `scripts/release-readiness-check.py`.

#### Scenario: Fresh operator reaches a running stack

- **WHEN** an operator with Docker and Docker Compose follows the deployment document on a fresh clone
- **THEN** they MUST reach the login page through the documented web URL
- **AND** they MUST be able to register and create a session.

#### Scenario: Production TLS requirement is stated

- **WHEN** an operator plans a non-localhost deployment with `ENV=production`
- **THEN** the documentation MUST state that HTTPS is required for secure-cookie authentication to work.

#### Scenario: Staging and production operator runs release readiness verification

- **WHEN** an operator prepares a Staging or Production release using `docs/deployment.md`
- **THEN** the documentation MUST provide copy-pasteable `scripts/release-readiness-check.py` commands covering provider capabilities, SAM2 `.onnx`/`.wasm` + CORS checks, object storage verification, and Alembic/worker health checks.

### Requirement: Development workflow preservation

Existing development recipes and local services SHALL remain available and unchanged in behavior. The full-stack deployment commands SHALL be additive.

#### Scenario: Existing recipes remain available

- **WHEN** an operator runs `just --list`
- **THEN** `dev-backend`, `dev-frontend`, `infra-up`, and the existing test recipes MUST still be listed
- **AND** the new `up`, `down`, `logs`, and `ps` recipes MUST also be listed.

#### Scenario: Infrastructure recipe starts only infrastructure

- **WHEN** an operator runs `just infra-up`
- **THEN** only the infrastructure services MUST start
- **AND** the local development servers MUST remain the operator's responsibility.

### Requirement: Automated Release Readiness Verification Script

The repository SHALL provide a zero-secret, Python stdlib-only CLI `scripts/release-readiness-check.py` configured via CLI flags and environment variables (redacting credentials from all logs and `--json` output) to verify API/SPA health, provider capabilities (supporting `--auth-token` for PAT `Authorization: Bearer` and `--session-cookie` for JWT `Cookie: access_token=...`), SAM2 `.onnx`/`.wasm` & strict CORS preflight headers, object storage readiness (supporting `--local-storage-dir` and treating unsigned S3/R2 `403` as endpoint reachable), and Alembic migration head + ARQ worker Redis heartbeat (supporting `AUTH`, `SELECT`, and `rediss://`).

#### Scenario: Staging release gate fails when providers resolve to mock
- **WHEN** an operator runs `scripts/release-readiness-check.py --base-url https://staging.example.com --auth-token "$TOKEN" --require-real-providers` (or `--session-cookie "$JWT"`) and `/api/providers/capabilities` reports `mode: "mock"` or core tasks with `resolves_to_mock: true`
- **THEN** the script MUST fail the `providers` check with exit code `1` and MUST NOT echo `$TOKEN` or `$JWT` in output

#### Scenario: SAM2 ONNX missing warns by default and fails in strict mode
- **WHEN** `/api/sessions/segmentation/decoder-model` returns `404`
- **THEN** the script MUST report `WARN` (graceful SAM Click Mode fallback) and exit `0` when `--require-sam-onnx` is omitted
- **AND** MUST report `FAIL` and exit `1` when `--require-sam-onnx` is set

#### Scenario: WASM static asset headers and 404 non-fallback are verified
- **WHEN** the script probes a built `.wasm` asset with `Accept-Encoding: gzip` and a nonexistent `.wasm` path
- **THEN** it MUST verify `Content-Type: application/wasm`, `Content-Encoding: gzip`, `Cache-Control` containing `immutable`, and HTTP `404` for the nonexistent `.wasm` path

#### Scenario: ARQ worker Redis heartbeat is verified across Redis URL schemes
- **WHEN** `--redis-url` is provided (including `redis://`, `rediss://`, password `AUTH`, and database `SELECT`)
- **THEN** the script MUST verify `EXISTS arq:queue:health-check` returns `1` and fail with exit code `1` when the heartbeat key is absent

#### Scenario: Storage and migration checks detect misconfiguration
- **WHEN** `--check-storage` (with optional `--local-storage-dir`) or `--check-alembic` is enabled and the local storage directory is unwritable, S3/R2 endpoint is unreachable, or the database revision is behind Alembic `head`
- **THEN** the script MUST report `FAIL` for the failing check and exit with status code `1`
- **AND** an unsigned HTTP `403` from an S3/R2 endpoint MUST be treated as endpoint reachable

### Requirement: Configurable CORS and ONNX Asset Delivery
`backend/app/core/config.py` and `backend/app/main.py` SHALL expose a configurable `CORS_ALLOW_ORIGINS` setting (accepting comma-separated strings or JSON arrays; when explicitly configured, replacing localhost defaults while merging the validated `urlsplit`-normalized `FRONTEND_BASE_URL` origin, and rejecting wildcards or non-HTTP(S) schemes on both `CORS_ALLOW_ORIGINS` and `FRONTEND_BASE_URL`), and `frontend/nginx.conf` SHALL serve `.onnx` static assets via an isolated `location ~* \.onnx$` block with `default_type application/octet-stream`, immutable caching, and `try_files $uri =404`.

#### Scenario: Staging frontend origin passes CORS preflight
- **WHEN** `FRONTEND_BASE_URL=https://staging.example.com` (or `CORS_ALLOW_ORIGINS` includes `https://staging.example.com`) and a client sends `OPTIONS /api/health` with `Origin: https://staging.example.com`
- **THEN** the API MUST respond with `Access-Control-Allow-Origin: https://staging.example.com` (exact origin match under `allow_credentials=True`)

#### Scenario: Missing ONNX static asset returns 404 instead of SPA HTML
- **WHEN** a client requests a nonexistent `/assets/missing.onnx` path through nginx
- **THEN** nginx MUST return HTTP `404` rather than `200` with `index.html`

#### Scenario: Explicit CORS_ALLOW_ORIGINS replaces localhost defaults in production
- **WHEN** `CORS_ALLOW_ORIGINS=https://app.example.com` and `FRONTEND_BASE_URL=https://app.example.com` are set
- **THEN** resolved CORS origins MUST contain `https://app.example.com` and MUST NOT automatically retain `http://localhost:5173`.

#### Scenario: Invalid or wildcard FRONTEND_BASE_URL is rejected
- **WHEN** `FRONTEND_BASE_URL` is set to `*` or a non-HTTP(S) URL
- **THEN** `Settings()` MUST raise a validation error.

### Requirement: Safe CORS Origin Environment Parsing
The backend configuration SHALL accept comma-separated and JSON-array `CORS_ALLOW_ORIGINS` environment values without crashing on Pydantic pre-decoding, and SHALL reject wildcard (`*`) or malformed origins.

#### Scenario: Comma-separated CORS_ALLOW_ORIGINS environment variable
- **WHEN** `CORS_ALLOW_ORIGINS` is set to `"https://a.example.com,https://b.example.com"`
- **THEN** `Settings()` parses both origins cleanly without raising a JSON decode error

#### Scenario: Wildcard or malformed origin rejected
- **WHEN** `CORS_ALLOW_ORIGINS` includes `"*"` or a non-HTTP(S) malformed origin
- **THEN** `Settings()` raises a validation error

### Requirement: Crash-Free Release Readiness Verification CLI
The release readiness script SHALL parse alphanumeric Alembic revision identifiers, fail explicitly when `--require-sam-onnx` is supplied without `--auth-token` or `--session-cookie`, verify `Access-Control-Allow-Credentials: true` on strict CORS preflight, treat S3/R2 HTTP 404 as failure, catch both transport (`OSError`) and URL parsing (`ValueError`) errors cleanly in `--json` mode, default `--local-storage-dir` to `backend/storage`, and redact URL-decoded Redis passwords.

#### Scenario: Alphanumeric Alembic revision parsing
- **WHEN** `alembic current` or `alembic heads` outputs `0015_brand_kit_and_batch_logo (head)` alongside `INFO [alembic...]` log lines
- **THEN** `_parse_alembic_revisions` extracts `["0015_brand_kit_and_batch_logo"]` and ignores log lines

#### Scenario: Network timeout or HTTP 404 on S3/R2
- **WHEN** an HTTP probe raises `TimeoutError`, `HTTPException`, or `OSError`, or S3/R2 HEAD returns `404`
- **THEN** the check reports `FAIL` without crashing `--json` output

#### Scenario: Strict SAM ONNX check fails when credentials are missing
- **WHEN** `scripts/release-readiness-check.py` is invoked with `--require-sam-onnx` and neither `--auth-token` nor `--session-cookie`
- **THEN** the `sam_onnx_and_cors` check MUST report `FAIL` with an actionable missing-credentials error and exit with code `1`.

#### Scenario: Malformed Redis URL port emits structured JSON failure
- **WHEN** `scripts/release-readiness-check.py --json --redis-url redis://127.0.0.1:notaport/0` is executed
- **THEN** the script MUST NOT crash with an unhandled `ValueError` traceback and MUST output valid JSON with a failed Redis check.
