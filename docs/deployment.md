# Docker deployment

Run the multi-worker API, the 4-queue isolated ARQ workers, PgBouncer, dual Redis instances, and the web client on any Docker host with one command. The images build from `backend/uv.lock` and `frontend/pnpm-lock.yaml`, so the host needs neither Python nor Node.

## What runs

### Core infrastructure (default profile)

| Service | Image | Role |
| --- | --- | --- |
| `postgres` | `postgres:17-alpine` | Primary PostgreSQL database (`max_connections=200`, named volume `postgres_data`) |
| `pgbouncer` | `edoburu/pgbouncer:v1.23.1-p0` | Transaction connection pooler (`POOL_MODE=transaction`, `MAX_CLIENT_CONN=1000`, `DEFAULT_POOL_SIZE=50`, `RESERVE_POOL_SIZE=10`; internal `pgbouncer:5432`) |
| `redis` | `redis:7-alpine` | Persistent ARQ job queue (`--appendonly yes --maxmemory-policy noeviction`, named volume `redis_data`) |
| `redis-cache` | `redis:7-alpine` | Volatile LRU cache and SSE Pub/Sub (`--maxmemory 512mb --maxmemory-policy allkeys-lru --save "" --appendonly no`) |

### Application services (`--profile app`)

| Service | Image | Role |
| --- | --- | --- |
| `migrate` | `ai-photo-backend` | Runs `alembic upgrade head` once directly against `postgres:5432` (`DB_PGBOUNCER_MODE=false`), then exits |
| `api` | `ai-photo-backend` | Multi-worker FastAPI/Uvicorn on port 8000 (`UVICORN_WORKERS`, default `4`; connects via `pgbouncer:5432` with `DB_PGBOUNCER_MODE=true`) |
| `worker-io-cloud` | `ai-photo-backend` | ARQ worker (`CloudIOWorkerSettings`, queue `q:io_cloud`) for high-concurrency cloud vision APIs and composite exports |
| `worker-local-cv` | `ai-photo-backend` | ARQ worker (`LocalCVWorkerSettings`, queue `q:local_cv`) isolated for low-concurrency CPU/ONNX local CV tools |
| `worker-batch-item` | `ai-photo-backend` | ARQ worker (`BatchItemWorkerSettings`, queue `q:batch_item`) for fanned-out batch items and batch ZIP exports |
| `worker-control` | `ai-photo-backend` | ARQ worker (`ControlWorkerSettings`, queue `q:control`) for plan recovery cron, verification, and batch fan-out |
| `web` | `ai-photo-web` | nginx serving the SPA and proxying `/api/` (with unbuffered SSE regex routing and edge rate limiting) |

### Optional observability services (`--profile monitoring`)

| Service | Image | Role |
| --- | --- | --- |
| `prometheus` | `prom/prometheus:v3.2.1` | Scrapes `http://api:8000/metrics` over the internal Docker network (`15d` TSDB retention, named volume `prometheus_data`) |
| `grafana` | `grafana/grafana:11.5.2` | Pre-provisioned Prometheus datasource and default home dashboard `agent-picture-fixer-100x.json` (named volume `grafana_data`) |

The `migrate`, `api`, and all 4 worker containers share the same `ai-photo-backend` image with different commands. Startup order is fixed: Postgres healthy → PgBouncer started & `migrate` succeeds → `api` and 4 workers start (with `redis` and `redis-cache` healthy) → `api` healthy → `web`. If `migrate` fails, `api` and the workers do not start.

## Prerequisites

- Docker Engine with Compose v2.24 or newer (the compose file uses `env_file.required`).
- Network access on the first build: PyPI, the npm registry, and the base image registries.
- No GPU and no model volume. Every vision model (generation, background removal, segmentation, inpainting, relighting, upscaling) is a hosted cloud API called with provider keys.

## Quickstart

```bash
git clone <repository> ai-photo-studio
cd ai-photo-studio
cp .env.example .env
# Recommended: put a generated secret into SECRET_KEY (see below).
just up
```

`just up` runs `docker compose --profile app up -d --build`. The first start builds both images, applies migrations, and starts the stack.

Open http://localhost:3000 and register an account.

Without the `app` profile, `docker compose up -d` (and `just infra-up`) starts only the infrastructure services (`postgres`, `pgbouncer`, `redis`, `redis-cache`) for the local `just dev-backend` / `just dev-frontend` flow.

## Ports

| Default Host Port | Container Port | Service | Variable | Profile |
| --- | --- | --- | --- | --- |
| 3000 | 80 | Web (`web`) | `WEB_PORT` | `app` |
| 8000 | 8000 | API (`api`) | `API_PORT` | `app` |
| 5432 | 5432 | Postgres (`postgres`) | `POSTGRES_PORT` | default |
| 6379 | 6379 | Queue Redis (`redis`) | `REDIS_PORT` | default |
| 6380 | 6379 | Cache / PubSub Redis (`redis-cache`) | `CACHE_REDIS_PORT` | default |
| 9090 | 9090 | Prometheus (`prometheus`) | `PROMETHEUS_PORT` | `monitoring` |
| 3001 | 3000 | Grafana (`grafana`) | `GRAFANA_PORT` | `monitoring` |

`pgbouncer` is internal-only (`pgbouncer:5432` inside the Compose network) and does not publish a host port.

The local development flow expects Postgres on **5433**, so `.env.example` sets `POSTGRES_PORT=5433`; compose falls back to **5432** when the variable is unset. Inside the compose network, `migrate` reaches `postgres:5432` directly (`DB_PGBOUNCER_MODE=false`), while `api` and all 4 worker containers reach `pgbouncer:5432` (`DB_PGBOUNCER_MODE=true`), `redis:6379` (queue), and `redis-cache:6379` (cache and SSE Pub/Sub). The host-side values in `DATABASE_URL`, `REDIS_URL`, and `CACHE_REDIS_URL` only apply to `just dev-backend` and local workers.

## Environment variables

`.env.example` is the template; copy it to `.env` and edit the values. Real credentials belong in `.env` only — images never contain environment files or provider keys.

| Group | Variables |
| --- | --- |
| Application | `ENV`, `SECRET_KEY`, `DEBUG`, `FRONTEND_BASE_URL`, `CORS_ALLOW_ORIGINS`, `DEMO_LOGIN_ENABLED` |
| API runtime (Uvicorn) | `UVICORN_WORKERS` (default `4`), `UVICORN_LIMIT_CONCURRENCY` (default `1000`), `UVICORN_FORWARDED_ALLOW_IPS` (default `127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16`) |
| Host ports | `WEB_PORT`, `API_PORT`, `POSTGRES_PORT`, `REDIS_PORT`, `CACHE_REDIS_PORT`, `PROMETHEUS_PORT`, `GRAFANA_PORT` |
| Database & pooling | `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `DATABASE_URL`, `DB_PGBOUNCER_MODE` |
| Redis (queue & cache) | `REDIS_URL`, `CACHE_REDIS_URL` |
| Observability & metrics | `METRICS_BEARER_TOKEN`, `METRICS_ALLOWED_CIDRS`, `METRICS_TRUST_PROXY_HEADERS`, `PROMETHEUS_MULTIPROC_DIR`, `PGBOUNCER_ADMIN_DSN`, `GRAFANA_ADMIN_USER`, `GRAFANA_ADMIN_PASSWORD` |
| Storage | `STORAGE_PROVIDER`, `STORAGE_BUCKET`, `STORAGE_ACCESS_KEY`, `STORAGE_SECRET_KEY`, `STORAGE_REGION`, `STORAGE_ENDPOINT_URL` |
| Vision providers | `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `FAL_API_KEY`, `DASHSCOPE_API_KEY`, `PROVIDER_PROFILE`, `VISION_PROVIDER_MODE`, `VISION_PROVIDER_STRICT`, `CLOUD_PROVIDERS`, `SAM_REMOTE_URL`, `SAM_REMOTE_API_KEY`, `SAM_REMOTE_TIMEOUT_SECONDS` |
| Email | `EMAIL_PROVIDER`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM`, `RESEND_API_KEY` |
| OAuth / SSO | `GOOGLE_CLIENT_*`, `GITHUB_CLIENT_*`, `OIDC_*` |

Set `SECRET_KEY` when `ENV=production`: the application refuses to start while it is still the built-in default and prints an error naming `SECRET_KEY`. Generate one with `openssl rand -hex 32`.

Internal container host names are `postgres`, `pgbouncer`, `redis`, and `redis-cache`. The compose `app` services override `DATABASE_URL` (via `pgbouncer:5432` with `DB_PGBOUNCER_MODE=true`, except `migrate` which connects directly to `postgres:5432` with `DB_PGBOUNCER_MODE=false`), `REDIS_URL` (`redis://redis:6379/0`), and `CACHE_REDIS_URL` (`redis://redis-cache:6379/0`), so one `.env` serves both the host-side development flow and the containers. If the database access credential contains characters such as `@`, `:`, or `/`, URL-encode them in `DATABASE_URL`.

## Optional observability stack (`--profile monitoring`)

To launch Prometheus and Grafana alongside the application stack:

```bash
docker compose --profile app --profile monitoring up -d
```

- **Prometheus** (`http://localhost:9090`, configurable via `PROMETHEUS_PORT`): mounts `./monitoring/prometheus/prometheus.yml` and `./monitoring/prometheus/alerts.yml`, retains 15 days of TSDB data in `prometheus_data`, and scrapes `http://api:8000/metrics` directly over the internal Docker network (every 10 seconds), bypassing public nginx.
- **Grafana** (`http://localhost:3001`, configurable via `GRAFANA_PORT`): auto-provisions the Prometheus datasource and loads the built-in `agent-picture-fixer-100x.json` dashboard (`/var/lib/grafana/dashboards/agent-picture-fixer-100x.json`) as the default home dashboard. Override default `admin`/`admin` credentials with `GRAFANA_ADMIN_USER` and `GRAFANA_ADMIN_PASSWORD` before exposing Grafana.
- **Metrics access controls**:
  - `METRICS_ALLOWED_CIDRS`: comma-separated CIDRs permitted to scrape `/metrics` (defaults to `127.0.0.1/32,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16`).
  - `METRICS_BEARER_TOKEN`: optional shared Bearer token verified in constant time; when enabled on `api`, configure Prometheus `authorization` in `monitoring/prometheus/prometheus.yml` to send the matching token.
  - Keep `/metrics` on the internal network only — never proxy `/metrics` through public nginx. See [`docs/testing/scale-100x-plan.md`](testing/scale-100x-plan.md) for full PromQL queries and 100x SLO gates.

## Health checks and logs

```bash
# Inspect status of all app services
docker compose --profile app ps

# Follow API and all 4 isolated worker containers
docker compose --profile app logs -f api worker-io-cloud worker-local-cv worker-batch-item worker-control

# Probe liveness and readiness (Postgres + Queue Redis + Cache Redis)
curl -fsS http://localhost:3000/api/health
curl -fsS http://localhost:3000/api/health/ready
curl -fsS http://localhost:3000/api/health/live

# Verify each ARQ worker's health sentinel
docker compose --profile app exec worker-io-cloud arq --check app.worker.worker.CloudIOWorkerSettings
docker compose --profile app exec worker-local-cv arq --check app.worker.worker.LocalCVWorkerSettings
docker compose --profile app exec worker-batch-item arq --check app.worker.worker.BatchItemWorkerSettings
docker compose --profile app exec worker-control arq --check app.worker.worker.ControlWorkerSettings
```

`migrate` is a one-shot container; `Exited (0)` means the schema is current. Each containerized worker writes a health sentinel every 60 seconds for its dedicated queue (`q:io_cloud`, `q:local_cv`, `q:batch_item`, `q:control`), and `arq --check` returns `0` only while that sentinel is fresh.

For **local non-container development** (`just infra-up` + `just dev-backend`), you do not need to run four separate worker terminals; the backward-compatible unified single-process worker remains available via `cd backend && uv run arq app.worker.worker.WorkerSettings`.

`just ps` and `just logs` wrap `docker compose --profile app ps` and `docker compose --profile app logs -f`.

## Migrations and rollback

`migrate` applies `alembic upgrade head` directly against `postgres:5432` (`DB_PGBOUNCER_MODE=false`) before `api` and the 4 workers start. Re-running the stack is idempotent: an already-migrated database exits successfully without duplicating schema changes.

```bash
# Apply pending migrations with the same command the service runs.
docker compose --profile app run --rm migrate

# Step the schema back one revision from the backend image.
docker compose --profile app run --rm --entrypoint alembic migrate downgrade -1
```

Rolling back a release: `just down`, check out the previous revision, `just up`. Data volumes are untouched by that sequence.

## Data and reset

Persistent application data lives in named volumes: `postgres_data`, `redis_data` (queue AOF), and `app_storage_data` (uploaded assets and generated images under `/app/storage`). `redis-cache` is an ephemeral in-memory LRU cache with persistence disabled. When `--profile monitoring` is enabled, Prometheus and Grafana persist metrics and dashboards in `prometheus_data` and `grafana_data`.

`just down` stops the containers and keeps every volume. Restarting the stack keeps users, sessions, revisions, and assets. To delete all of it — a full reset — run:

```bash
docker compose --profile app --profile monitoring down -v
```

The next start begins with an empty database, empty queue, empty local storage, and empty monitoring volumes. This cannot be undone.

## Production notes

- Set `ENV=production`. Authentication cookies are then marked `Secure`, interactive `/docs` and `/redoc` are disabled, and the application refuses to start with the default `SECRET_KEY` or `STORAGE_PROVIDER=local`.
- `Secure` cookies require HTTPS. On anything other than `localhost`, terminate TLS in a reverse proxy or load balancer in front of the `web` service and forward `X-Forwarded-Proto`; nginx forwards it to the API.
- Expose only the `web` port publicly. The `api`, `prometheus`, and `grafana` port mappings are for internal/debugging use; keep them off the public internet (and never expose `/metrics` through public nginx). nginx splits unbuffered regex SSE routes (`proxy_buffering off`, gzip off) from standard buffered `location /api/` and permits 20 MB image / 50 MB PSD uploads to reach the application's own size validation.
- Provider keys enter at runtime through `.env`. They are never baked into an image.
- This compose profile targets a single host. It is not a Kubernetes or multi-replica deployment.

## Updating

```bash
git pull
just up          # rebuilds changed images; migrate runs again
```

## Known limitations

- The first build requires access to PyPI, npm, and the base image registries.
- The backend image is relatively large because it carries libvips and the Noto CJK fonts (needed for Chinese text in exports).
- The stack does not terminate TLS or manage certificates.
- Object storage is local to the `app_storage_data` volume; no S3 service is bundled. Point `STORAGE_PROVIDER` at an external S3-compatible service if shared object storage is required.
- Infrastructure and monitoring services keep fixed `container_name` values. To run a second stack next to an existing one, use an independent compose project and different host ports, or stop the first stack.
- Vision providers are cloud APIs, so image quality and latency depend on the configured provider and network access; no local model fallback runs inside these containers beyond the application's existing mock behavior.

## Optional browser SAM-2 ONNX hover preview

When `activeTool === "brush"` is open in the editor, the frontend lazily loads `onnxruntime-web` (`webgpu` with automatic `wasm` fallback) and requests `POST /api/sessions/{session_id}/segment-embedding` + `GET /api/sessions/segmentation/decoder-model`. To enable real-time browser contour previews on a self-hosted node:

1. Place a quantized SAM ONNX decoder file at one of the auto-discovered locations (or set `SAM_DECODER_ONNX_PATH` in `.env`):
   - `SAM_DECODER_ONNX_PATH=/path/to/sam2.1-hiera-tiny-decoder.onnx`
   - `~/.u2net/vit_b-decoder-quant.onnx` or `~/.u2net/sam_vit_b_01ec64.decoder.onnx`
   - `backend/models/sam2.1-hiera-tiny-decoder.onnx` or `models/sam2.1-hiera-tiny-decoder.onnx`
2. Ensure SAM encoder inference is available either via a dedicated remote inference node (`SAM_REMOTE_URL=http://<sam-server>:18791` plus optional `SAM_REMOTE_API_KEY`, running `scripts/remote_sam_service.py` so the API host consumes zero local ONNX/CV RAM) or via local `cv` dependencies in the backend environment; otherwise the endpoint returns `503` (`segment.provider_unavailable`) and the editor automatically switches to **SAM Click Mode** (`segment-point`) without interrupting selection.

## Release Readiness Verification (Staging & Production)

Before cutting a Staging or Production release, configure `FRONTEND_BASE_URL` (and optional `CORS_ALLOW_ORIGINS`, accepting either a comma-separated string or a JSON array) in `.env`. The API automatically merges the `urlsplit`-normalized origin of `FRONTEND_BASE_URL` into `CORSMiddleware(allow_origins=...)`.

Run the zero-secret, stdlib-only verification CLI `scripts/release-readiness-check.py` (all tokens, cookies, and storage keys are redacted from output and `--json` reports):

```bash
# Basic local / smoke check (health, SPA routing, WASM 404 non-fallback, strict CORS preflight)
python3 scripts/release-readiness-check.py \
  --base-url http://127.0.0.1:3000

# Full Staging / Production release gate (PAT or JWT cookie + real providers + storage + Alembic + Redis worker)
python3 scripts/release-readiness-check.py \
  --base-url https://staging.example.com \
  --auth-token "$READINESS_PAT" \
  --require-real-providers \
  --check-storage \
  --local-storage-dir /app/storage \
  --check-alembic \
  --redis-url "$REDIS_URL" \
  --worker-topology split \
  --json
```

### Checklist

- **API & SPA Health (`health`)**: `GET /api/health` returns `200` with `"message"`, and `GET /workspace` returns `200 text/html`.
- **Real Vision Providers (`providers`)**: Pass `--auth-token "$PAT"` (Personal Access Token via `Authorization: Bearer`) or `--session-cookie "$JWT"` (`Cookie: access_token=...`) with `--require-real-providers` to fail if `VISION_PROVIDER_MODE=mock` or any core task (`generate`, `remove_background`, `inpaint`) resolves to mock.
- **SAM2 `.onnx`, `.wasm` & Strict CORS (`sam_onnx_and_cors`)**: Confirms `/index.html` has no `ort`/`.wasm` preloads, missing `.wasm` returns `404`, optional `--wasm-path` returns `application/wasm` + `gzip` + `immutable`, `/api/sessions/segmentation/decoder-model` returns `application/octet-stream` (or warns on `404` unless `--require-sam-onnx` is set), and `OPTIONS /api/health` returns an exact `Access-Control-Allow-Origin` match (never `*`).
- **Object Storage (`storage`)**: `--check-storage` performs an atomic write/read/delete probe on `--local-storage-dir` when `STORAGE_PROVIDER=local`, or checks S3/R2 endpoint reachability (treating unsigned HTTP `403` as reachable).
- **Migrations & ARQ Worker (`migrations_and_worker`)**: `--check-alembic` asserts `alembic current == alembic heads` (single head), and `--redis-url` (supporting `redis://`, `rediss://`, `AUTH`, and `SELECT`) with `--worker-topology` (`auto` | `split` | `unified`, env `READINESS_WORKER_TOPOLOGY`) asserts all 4 split worker heartbeats (`q:io_cloud:health-check`, `q:local_cv:health-check`, `q:batch_item:health-check`, `q:control:health-check`) in `split` mode (or `auto` when any split key is present, falling back to `arq:queue:health-check` for unified single-process dev).
