## MODIFIED Requirements

### Requirement: Production web image and reverse proxy

The repository SHALL provide `frontend/Dockerfile` that builds static assets with pnpm from `frontend/pnpm-lock.yaml` and serves them through nginx. The web container SHALL serve single-page application routes with an index fallback, proxy `/api/` with prefix precedence (`^~ /api/`) to the API service, disable response buffering and gzip compression on `/api/` for server-sent events, accept upload bodies up to the application's 20 MB limit, serve `.wasm` assets with `application/wasm` MIME type, immutable static caching, and `404` on missing paths (never falling back to `index.html`), serve `.onnx` assets via an isolated `location ~* \.onnx$` block with `default_type application/octet-stream`, immutable caching (`Cache-Control: public, max-age=2592000, immutable`), and `try_files $uri =404` (without overriding `mime.types` via `types { ... }` in the combined static block), and enable gzip compression for static text and `application/wasm` assets.

#### Scenario: SPA deep link resolves

- **WHEN** a client requests a client-side route such as `/editor/<session_id>` directly
- **THEN** the web server MUST return the application's `index.html`.

#### Scenario: API requests reach the backend

- **WHEN** a client requests `/api/health` through the web port
- **THEN** the request MUST be forwarded to the API service and return its response.

#### Scenario: Event stream is not buffered

- **WHEN** a client subscribes to a session event stream through the web port with `Accept-Encoding: gzip`
- **THEN** events MUST be delivered incrementally as they are published
- **AND** the proxy MUST NOT wait for the stream to finish or apply `Content-Encoding: gzip` before forwarding.

#### Scenario: Upload boundary matches the application

- **WHEN** a client uploads an image at the application's 20 MB limit through the web port
- **THEN** the request MUST reach the API and be evaluated by the application's own size validation.

#### Scenario: ONNX Runtime WASM assets are served with wasm MIME, immutable caching, and gzip

- **WHEN** a client requests a built `.wasm` asset under `/assets/` with `Accept-Encoding: gzip`
- **THEN** nginx MUST serve the asset with `Content-Type: application/wasm`, `Content-Encoding: gzip`, `Vary: Accept-Encoding`, and `Cache-Control` containing `public` and `immutable`
- **AND** requesting a nonexistent `.wasm` path MUST return `404` rather than `index.html`.

#### Scenario: ONNX model assets are served via isolated location block

- **WHEN** a client requests a `.onnx` asset through nginx
- **THEN** nginx MUST serve existing `.onnx` files with `Content-Type: application/octet-stream` and `Cache-Control: public, max-age=2592000, immutable` without overriding `mime.types` for other static extensions
- **AND** requesting a nonexistent `.onnx` path MUST return `404` rather than `index.html`.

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

## ADDED Requirements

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

`backend/app/core/config.py` and `backend/app/main.py` SHALL expose a configurable `CORS_ALLOW_ORIGINS` setting (accepting comma-separated strings or JSON arrays, merging localhost defaults and the `urlsplit`-normalized `FRONTEND_BASE_URL` origin), and `frontend/nginx.conf` SHALL serve `.onnx` static assets via an isolated `location ~* \.onnx$` block with `default_type application/octet-stream`, immutable caching, and `try_files $uri =404`.

#### Scenario: Staging frontend origin passes CORS preflight
- **WHEN** `FRONTEND_BASE_URL=https://staging.example.com` (or `CORS_ALLOW_ORIGINS` includes `https://staging.example.com`) and a client sends `OPTIONS /api/health` with `Origin: https://staging.example.com`
- **THEN** the API MUST respond with `Access-Control-Allow-Origin: https://staging.example.com` (exact origin match under `allow_credentials=True`)

#### Scenario: Missing ONNX static asset returns 404 instead of SPA HTML
- **WHEN** a client requests a nonexistent `/assets/missing.onnx` path through nginx
- **THEN** nginx MUST return HTTP `404` rather than `200` with `index.html`
