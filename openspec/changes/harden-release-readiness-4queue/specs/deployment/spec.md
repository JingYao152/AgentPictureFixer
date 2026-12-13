## MODIFIED Requirements

### Requirement: Automated Release Readiness Verification Script

The repository SHALL provide a zero-secret, Python stdlib-only CLI `scripts/release-readiness-check.py` configured via CLI flags and environment variables (redacting credentials from all logs and `--json` output) to verify API/SPA health, provider capabilities (supporting `--auth-token` for PAT `Authorization: Bearer` and `--session-cookie` for JWT session cookies), SAM2 `.onnx`/`.wasm` serving and strict CORS preflight headers, object storage readiness, Alembic migration head alignment, and ARQ worker heartbeats across both 4-queue split (`q:io_cloud`, `q:local_cv`, `q:batch_item`, `q:control`) and unified (`arq:queue`) topologies via `--worker-topology` (`auto` | `split` | `unified`, env `READINESS_WORKER_TOPOLOGY`).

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
- **WHEN** `--redis-url` is provided (including `redis://`, `rediss://`, password `AUTH`, and database `SELECT`) with `--worker-topology` set to `auto`, `split`, or `unified`
- **THEN** in `split` mode the script MUST require all 4 heartbeat keys (`q:io_cloud:health-check`, `q:local_cv:health-check`, `q:batch_item:health-check`, `q:control:health-check`) to return `:1` and fail with exit code `1` naming any missing queue
- **AND** in `unified` mode the script MUST verify `EXISTS arq:queue:health-check` returns `:1`
- **AND** in `auto` mode, if any split heartbeat key exists, the script MUST require all 4 split heartbeat keys to exist (preventing partial-liveness false positives), and only when all 4 split keys are absent MUST it fall back to `arq:queue:health-check`
- **AND** `CheckResult.details` MUST record the detected topology and per-queue heartbeat status

#### Scenario: Storage and migration checks detect misconfiguration
- **WHEN** `--check-storage` (with optional `--local-storage-dir`) or `--check-alembic` is enabled and the local storage directory is unwritable, S3/R2 endpoint is unreachable, or the database revision is behind Alembic `head`
- **THEN** the script MUST report `FAIL` for the failing check and exit with status code `1`
- **AND** an unsigned HTTP `403` from an S3/R2 endpoint MUST be treated as endpoint reachable
