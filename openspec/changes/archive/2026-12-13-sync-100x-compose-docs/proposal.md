# Proposal: Sync 100x Compose Topology Across Deployment Docs and Bilingual READMEs

## Why

The 100x scaling wave upgraded `docker-compose.yml` to a production-grade topology with PgBouncer transaction pooling (`pgbouncer`), dual Redis instances (`redis` for AOF `noeviction` queues and `redis-cache` for volatile `allkeys-lru` cache and SSE Pub/Sub), multi-worker Uvicorn (`api`), four queue-isolated ARQ worker services (`worker-io-cloud`, `worker-local-cv`, `worker-batch-item`, `worker-control`), and an optional `--profile monitoring` stack (`prometheus` and `grafana`).

However, `docs/deployment.md`, `README.md`, and `README.en.md` still documented the legacy single-Redis, single-`worker` topology and contained broken operational commands (such as `docker compose --profile app logs -f api worker` and `docker compose --profile app exec worker arq --check app.worker.worker.WorkerSettings`) that fail against the current Compose service definitions.

## What Changes

- Update `docs/deployment.md` to document the real 100x container topology across default, `app`, and `monitoring` profiles (`postgres`, `pgbouncer`, `redis`, `redis-cache`, `migrate`, `api`, `worker-io-cloud`, `worker-local-cv`, `worker-batch-item`, `worker-control`, `web`, `prometheus`, `grafana`).
- Add an optional observability section covering `docker compose --profile app --profile monitoring up -d`, internal Prometheus scraping (`http://api:8000/metrics`), Grafana (`:3001`, `agent-picture-fixer-100x.json`), and metrics security environment variables (`METRICS_BEARER_TOKEN`, `METRICS_ALLOWED_CIDRS`).
- Replace obsolete single-`worker` log and health-check commands with the four real worker service names and Settings classes, while explicitly distinguishing the local non-container single-process `WorkerSettings` workflow.
- Expand the ports and environment variable tables with `CACHE_REDIS_URL`, `CACHE_REDIS_PORT`, `DB_PGBOUNCER_MODE`, `UVICORN_WORKERS`, `UVICORN_LIMIT_CONCURRENCY`, `UVICORN_FORWARDED_ALLOW_IPS`, `PROMETHEUS_PORT`, `GRAFANA_PORT`, `GRAFANA_ADMIN_USER`, `GRAFANA_ADMIN_PASSWORD`, and metrics controls.
- Synchronize `README.md` and `README.en.md` (strict bilingual parity) to reflect the PgBouncer + dual Redis + 4-queue ARQ worker architecture in the ASCII diagram and quick-start comments, link `docs/testing/scale-100x-plan.md`, and summarize `--profile monitoring` startup.

## Capabilities

### Modified Capabilities
- `deployment`: Align `docs/deployment.md` and bilingual README deployment guidance with the 100x Compose topology, 4-queue worker health checks, and optional `--profile monitoring` observability stack.

## Impact

- Modified files: `docs/deployment.md`, `README.md`, `README.en.md`
- Added OpenSpec change files: `openspec/changes/sync-100x-compose-docs/**`
- No runtime code, `docker-compose.yml`, `scripts/**`, or shared `openspec/specs/` files are modified in this branch (archiving deferred to main-branch integration).
