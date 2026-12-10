## MODIFIED Requirements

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
