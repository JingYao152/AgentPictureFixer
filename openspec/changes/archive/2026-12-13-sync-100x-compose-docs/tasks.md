# Tasks: sync-100x-compose-docs

## 1. Deployment Documentation Sync
- [x] 1.1 Update `docs/deployment.md` service tables, ports table, and startup sequence to match `docker-compose.yml` (`postgres`, `pgbouncer`, `redis`, `redis-cache`, `migrate`, `api`, `worker-io-cloud`, `worker-local-cv`, `worker-batch-item`, `worker-control`, `web`, `prometheus`, `grafana`). Verify by diffing service names and ports against `docker-compose.yml`.
- [x] 1.2 Add the `--profile monitoring` observability section (`prometheus` `:9090`, `grafana` `:3001`, `agent-picture-fixer-100x.json`, `METRICS_BEARER_TOKEN`, `METRICS_ALLOWED_CIDRS`) and update the environment variables and volume reset sections in `docs/deployment.md`. Verify with `rg "METRICS_BEARER_TOKEN|METRICS_ALLOWED_CIDRS|CACHE_REDIS_URL|DB_PGBOUNCER_MODE|UVICORN_WORKERS|PROMETHEUS_PORT|GRAFANA_PORT" docs/deployment.md`.
- [x] 1.3 Replace obsolete single-`worker` log/health commands in `docs/deployment.md` with the 4-queue worker commands while preserving local-dev `WorkerSettings` distinction. Verify with `rg "worker-io-cloud|worker-local-cv|worker-batch-item|worker-control" docs/deployment.md`.

## 2. Bilingual README Sync
- [x] 2.1 Update `README.md` and `README.en.md` ASCII architecture diagrams and quick-start comments for PgBouncer + dual Redis + 4-queue ARQ workers while preserving local `WorkerSettings`. Verify parity via side-by-side diff of `README.md` and `README.en.md`.
- [x] 2.2 Add `docs/testing/scale-100x-plan.md` and `--profile monitoring` notes to the documentation index in both `README.md` and `README.en.md`. Verify with `rg "scale-100x-plan.md|--profile monitoring" README.md README.en.md`.

## 3. Validation & Independent Review
- [x] 3.1 Verify all relative Markdown links in `README.md`, `README.en.md`, and `docs/deployment.md` resolve to `git ls-files` tracked paths, run `docker compose --profile app --profile monitoring config --quiet` (if Docker is installed), and run `openspec validate sync-100x-compose-docs --strict`.
- [x] 3.2 Run an independent read-only subagent review against `docker-compose.yml` checking ports, service names, worker Settings class names, environment variable names, and bilingual parity; fix any valid P0/P1 findings and commit on `docs/sync-100x-compose-topology`.
