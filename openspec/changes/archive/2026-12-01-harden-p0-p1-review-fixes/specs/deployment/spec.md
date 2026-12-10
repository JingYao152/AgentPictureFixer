## ADDED Requirements

### Requirement: Safe CORS Origin Environment Parsing
The backend configuration SHALL accept comma-separated and JSON-array `CORS_ALLOW_ORIGINS` environment values without crashing on Pydantic pre-decoding, and SHALL reject wildcard (`*`) or malformed origins.

#### Scenario: Comma-separated CORS_ALLOW_ORIGINS environment variable
- **WHEN** `CORS_ALLOW_ORIGINS` is set to `"https://a.example.com,https://b.example.com"`
- **THEN** `Settings()` parses both origins cleanly without raising a JSON decode error

#### Scenario: Wildcard or malformed origin rejected
- **WHEN** `CORS_ALLOW_ORIGINS` includes `"*"` or a non-HTTP(S) malformed origin
- **THEN** `Settings()` raises a validation error

### Requirement: Crash-Free Release Readiness Verification CLI
The release readiness script SHALL parse alphanumeric Alembic revision identifiers, treat S3/R2 HTTP 404 as failure, handle HTTP timeout/transport exceptions cleanly in `--json` mode, and redact URL-decoded Redis passwords.

#### Scenario: Alphanumeric Alembic revision parsing
- **WHEN** `alembic current` or `alembic heads` outputs `0015_brand_kit_and_batch_logo (head)` alongside `INFO [alembic...]` log lines
- **THEN** `_parse_alembic_revisions` extracts `["0015_brand_kit_and_batch_logo"]` and ignores log lines

#### Scenario: Network timeout or HTTP 404 on S3/R2
- **WHEN** an HTTP probe raises `TimeoutError`, `HTTPException`, or `OSError`, or S3/R2 HEAD returns `404`
- **THEN** the check reports `FAIL` without crashing `--json` output
