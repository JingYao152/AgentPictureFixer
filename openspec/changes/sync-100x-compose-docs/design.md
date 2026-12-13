# Design: 100x Compose Topology Documentation Sync

## Context

`docker-compose.yml` is the single source of truth for container service names, images, ports, profiles, commands, volumes, and environment defaults. `backend/app/worker/worker.py` defines the four queue-specific ARQ settings classes (`CloudIOWorkerSettings`, `LocalCVWorkerSettings`, `BatchItemWorkerSettings`, `ControlWorkerSettings`) alongside the backward-compatible single-process `WorkerSettings` for local development. `backend/app/main.py` and `backend/app/core/metrics.py` govern `/metrics` access controls (`METRICS_BEARER_TOKEN`, `METRICS_ALLOWED_CIDRS`, `METRICS_TRUST_PROXY_HEADERS`, `PROMETHEUS_MULTIPROC_DIR`, `PGBOUNCER_ADMIN_DSN`).

## Decisions

1. **Profile-grouped Service Inventory in `docs/deployment.md`**
   - Split the `What runs` table into three explicit profile subsections (`default` infrastructure, `--profile app`, and `--profile monitoring`) so operators immediately see which containers start under `just infra-up`, `just up`, and `--profile monitoring`.
   - Document `pgbouncer` as internal-only (`pgbouncer:5432`) with `DB_PGBOUNCER_MODE=true` for `api`/workers and `DB_PGBOUNCER_MODE=false` for `migrate` against `postgres:5432`.

2. **Explicit Separation of Container vs. Local-Dev Worker Commands**
   - Replace every broken `worker` container reference with the four actual services (`worker-io-cloud`, `worker-local-cv`, `worker-batch-item`, `worker-control`) and their exact `arq --check` classes.
   - Preserve `cd backend && uv run arq app.worker.worker.WorkerSettings` strictly for local non-container development so developer onboarding remains frictionless.

3. **Bilingual Parity Between `README.md` and `README.en.md`**
   - Keep the ASCII architecture diagram identical across both READMEs (using canonical English component/queue identifiers) and mirror every quick-start comment, `--profile monitoring` snippet, and `docs/testing/scale-100x-plan.md` index entry in both languages.

4. **Parallel-Safe Non-Destructive OpenSpec Boundary**
   - Keep all OpenSpec delta specs inside `openspec/changes/sync-100x-compose-docs/` without touching `openspec/specs/deployment/spec.md`, preventing merge conflicts with parallel branches until main-branch archiving.

## Risks / Trade-offs

- **Monitoring comment drift**: `monitoring/prometheus/prometheus.yml` contains an older comment naming `METRICS_AUTH_TOKEN`, while `backend/app/main.py` reads `METRICS_BEARER_TOKEN`. Because `monitoring/**` is outside this task's file boundary, `docs/deployment.md` documents the authoritative runtime variable `METRICS_BEARER_TOKEN`.
