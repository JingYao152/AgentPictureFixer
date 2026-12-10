# Specification: `ci-pipeline`

## ADDED Requirements

### Requirement: Automated Backend and OpenAPI Quality Gate

The repository SHALL provide `.github/workflows/ci.yml` triggered on pushes to `main`, pull requests targeting `main`, and `workflow_dispatch`, using least-privilege `contents: read` permissions and per-ref concurrency cancellation. Its `backend-verify` job SHALL run offline-model-free and enforce Ruff lint, Pyright strict typing, pytest (including offline `tests/eval`), and `backend/openapi.json` schema drift detection.

#### Scenario: Backend job catches lint, type, test, or OpenAPI schema drift
- **WHEN** a commit modifies a backend Pydantic schema without regenerating `backend/openapi.json` (or introduces a Ruff/Pyright/pytest failure)
- **THEN** the `backend-verify` job MUST fail on the pull request before merge

#### Scenario: Backend job executes without external provider credentials
- **WHEN** CI runs on a fork or branch with no provider API secrets configured
- **THEN** `backend-verify` MUST complete without calling external AI endpoints

### Requirement: Automated Frontend and Compose Quality Gate

The workflow SHALL include `frontend-verify` and `docker-validate` jobs that enforce Biome lint, TypeScript `tsc -b`, Vitest unit tests, production Vite build, and `docker compose --profile app config --quiet` without external credentials.

#### Scenario: Frontend job catches lint, type, unit test, or build failure
- **WHEN** a commit introduces a Biome, TypeScript, Vitest, or Vite build error
- **THEN** the `frontend-verify` job MUST fail on the pull request before merge

#### Scenario: Compose validation catches invalid service configuration
- **WHEN** `docker-compose.yml` contains invalid syntax or broken interpolation
- **THEN** the `docker-validate` job MUST fail on the pull request
