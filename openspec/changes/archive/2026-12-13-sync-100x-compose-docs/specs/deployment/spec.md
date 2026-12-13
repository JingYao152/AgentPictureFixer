# deployment Specification

## MODIFIED Requirements

### Requirement: Deployment documentation

The repository SHALL provide `docs/deployment.md` covering prerequisites, quickstart, the 100x Docker Compose topology (`postgres`, `pgbouncer`, `redis`, `redis-cache`, `migrate`, multi-worker `api`, 4 queue-isolated ARQ workers `worker-io-cloud` / `worker-local-cv` / `worker-batch-item` / `worker-control`, and `web`), the optional `--profile monitoring` observability stack (`prometheus` scraping `http://api:8000/metrics` and `grafana` with `agent-picture-fixer-100x.json`), required environment variables (including `CACHE_REDIS_URL`, `CACHE_REDIS_PORT`, `DB_PGBOUNCER_MODE`, `UVICORN_WORKERS`, `PROMETHEUS_PORT`, `GRAFANA_PORT`, `METRICS_BEARER_TOKEN`, and `METRICS_ALLOWED_CIDRS`), 4-worker health and log commands alongside the local non-container single-process `WorkerSettings` distinction, migration and rollback, destructive volume reset, the HTTPS requirement for non-localhost production, and the fact that vision models are cloud-hosted and require no GPU or model volume. The document SHALL be sufficient for an operator to go from a fresh clone to a working login page on localhost. In addition, `docs/deployment.md` SHALL document `CORS_ALLOW_ORIGINS` configuration and include a Staging/Production **Release Readiness Verification** section covering `scripts/release-readiness-check.py`.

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

#### Scenario: Operator inspects 4-queue worker logs and health checks

- **WHEN** an operator follows `docs/deployment.md` against the `app` profile defined in `docker-compose.yml`
- **THEN** the documented log and `arq --check` commands MUST reference `worker-io-cloud` (`CloudIOWorkerSettings`), `worker-local-cv` (`LocalCVWorkerSettings`), `worker-batch-item` (`BatchItemWorkerSettings`), and `worker-control` (`ControlWorkerSettings`) rather than a nonexistent single `worker` service
- **AND** the documentation MUST distinguish the local non-container single-process `WorkerSettings` command.

#### Scenario: Operator enables optional observability profile

- **WHEN** an operator starts the stack with `docker compose --profile app --profile monitoring up -d` using `docs/deployment.md`
- **THEN** the documentation MUST describe `prometheus` (default `:9090`, scraping `api:8000/metrics` over the internal network), `grafana` (default `:3001`, preloaded with `agent-picture-fixer-100x.json`), and `/metrics` access controls (`METRICS_BEARER_TOKEN`, `METRICS_ALLOWED_CIDRS`).

## ADDED Requirements

### Requirement: Bilingual README topology parity

`README.md` and `README.en.md` SHALL maintain strict bilingual parity for the system architecture diagram, Docker Compose quickstart comments (reflecting PgBouncer, dual Redis, 4-queue ARQ workers, and optional `--profile monitoring`), preserved local development single-process `WorkerSettings` command, and documentation index link to `docs/testing/scale-100x-plan.md`, with all relative Markdown links resolving to git-tracked files.

#### Scenario: Bilingual READMEs reflect 100x topology and resolve all tracked links

- **WHEN** `README.md` and `README.en.md` are validated against `docker-compose.yml` and `git ls-files`
- **THEN** both READMEs MUST depict PgBouncer, dual Redis, and the four ARQ worker queues, link to `docs/testing/scale-100x-plan.md`, mention `--profile monitoring`, preserve `uv run arq app.worker.worker.WorkerSettings` for local dev, and contain zero broken relative links.
