# Docker deployment

Run the API, the ARQ worker, and the web client on any Docker host with one command. The images build from `backend/uv.lock` and `frontend/pnpm-lock.yaml`, so the host needs neither Python nor Node.

## What runs

| Service | Image | Role |
| --- | --- | --- |
| `postgres` | `postgres:17-alpine` | Primary database (named volume `postgres_data`) |
| `redis` | `redis:7-alpine` | Queue and pub/sub for SSE (named volume `redis_data`) |
| `migrate` | `ai-photo-backend` | Runs `alembic upgrade head` once, then exits |
| `api` | `ai-photo-backend` | FastAPI behind uvicorn on port 8000 |
| `worker` | `ai-photo-backend` | ARQ worker for asynchronous tools |
| `web` | `ai-photo-web` | nginx serving the SPA and proxying `/api/` |

The API, worker, and migration containers use the same backend image with different commands. Startup order is fixed: Postgres healthy → migration succeeds → API and worker healthy → web. If the migration fails, the API and worker do not start.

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

Without the `app` profile, `docker compose up -d` (and `just infra-up`) still starts only Postgres and Redis for the local `just dev-backend` / `just dev-frontend` flow.

## Ports

| Port | Service | Variable | Default |
| --- | --- | --- | --- |
| 3000 | Web | `WEB_PORT` | 3000 |
| 8000 | API | `API_PORT` | 8000 |
| 5432 | Postgres | `POSTGRES_PORT` | 5432 |
| 6379 | Redis | `REDIS_PORT` | 6379 |

The local development flow expects Postgres on **5433**, so `.env.example` sets `POSTGRES_PORT=5433`; compose falls back to **5432** when the variable is unset. Inside the compose network the app always reaches `postgres:5432` and `redis:6379`; the host-side values in `DATABASE_URL` and `REDIS_URL` only apply to `just dev-backend`.

## Environment variables

`.env.example` is the template; copy it to `.env` and edit the values. Real credentials belong in `.env` only — images never contain environment files or provider keys.

| Group | Variables |
| --- | --- |
| Application | `ENV`, `SECRET_KEY`, `DEBUG`, `FRONTEND_BASE_URL`, `CORS_ALLOW_ORIGINS` |
| Host ports | `WEB_PORT`, `API_PORT`, `POSTGRES_PORT`, `REDIS_PORT` |
| Database | `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `DATABASE_URL` |
| Redis | `REDIS_URL` |
| Storage | `STORAGE_PROVIDER`, `STORAGE_BUCKET`, `STORAGE_ACCESS_KEY`, `STORAGE_SECRET_KEY`, `STORAGE_REGION`, `STORAGE_ENDPOINT_URL` |
| Vision providers | `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `FAL_API_KEY`, `DASHSCOPE_API_KEY`, `PROVIDER_PROFILE`, `VISION_PROVIDER_MODE`, `VISION_PROVIDER_STRICT`, `CLOUD_PROVIDERS` |
| Email | `EMAIL_PROVIDER`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM`, `RESEND_API_KEY` |
| OAuth / SSO | `GOOGLE_CLIENT_*`, `GITHUB_CLIENT_*`, `OIDC_*` |

Set `SECRET_KEY` when `ENV=production`: the application refuses to start while it is still the built-in default and prints an error naming `SECRET_KEY`. Generate one with `openssl rand -hex 32`.

Container host names are `postgres` and `redis`. The compose app services override `DATABASE_URL` and `REDIS_URL` to use them, so one `.env` serves both the host-side development flow and the containers. If the database access credential contains characters such as `@`, `:`, or `/`, URL-encode them in `DATABASE_URL`.

## Health checks and logs

```bash
docker compose --profile app ps
docker compose --profile app logs -f api worker
curl -fsS http://localhost:3000/api/health
docker compose --profile app exec worker arq --check app.worker.worker.WorkerSettings
```

`migrate` is a one-shot container; `Exited (0)` means the schema is current. The worker writes a health sentinel every 60 seconds, and `arq --check` returns 0 only while that sentinel is fresh.

`just logs` and `just ps` wrap the first two commands.

## Migrations and rollback

`migrate` applies `alembic upgrade head` before the API and worker start. Re-running the stack is idempotent: an already-migrated database exits successfully without duplicating schema changes.

```bash
# Apply pending migrations with the same command the service runs.
docker compose --profile app run --rm migrate

# Step the schema back one revision from the backend image.
docker compose run --rm --entrypoint alembic migrate downgrade -1
```

Rolling back a release: `just down`, check out the previous revision, `just up`. Data volumes are untouched by that sequence.

## Data and reset

Application data lives in named volumes: `postgres_data`, `redis_data`, and `app_storage_data` (uploaded assets and generated images; the backend stores them under `/app/storage`).

`just down` stops the containers and keeps every volume. Restarting the stack keeps users, sessions, revisions, and assets. To delete all of it — a full reset — run:

```bash
docker compose --profile app down -v
```

The next start begins with an empty database and empty local storage. This cannot be undone.

## Production notes

- Set `ENV=production`. Authentication cookies are then marked `Secure`, and the application refuses to start with the default `SECRET_KEY`.
- `Secure` cookies require HTTPS. On anything other than `localhost`, terminate TLS in a reverse proxy or load balancer in front of the `web` service and forward `X-Forwarded-Proto`; nginx forwards it to the API.
- Expose only the `web` port publicly. The API port mapping is for debugging; keep it on the internal network in production. nginx disables `proxy_buffering` for `/api/` and allows `client_max_body_size 21m`, so SSE progress streams arrive incrementally and 20 MB uploads reach the application's own size validation.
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
- Infrastructure services keep fixed `container_name` values. To run a second stack next to an existing one, use an independent compose project and different host ports, or stop the first stack.
- Vision providers are cloud APIs, so image quality and latency depend on the configured provider and network access; no local model fallback runs inside these containers beyond the application's existing mock behavior.

## Optional browser SAM-2 ONNX hover preview

When `activeTool === "brush"` is open in the editor, the frontend lazily loads `onnxruntime-web` (`webgpu` with automatic `wasm` fallback) and requests `POST /api/sessions/{session_id}/segment-embedding` + `GET /api/sessions/segmentation/decoder-model`. To enable real-time browser contour previews on a self-hosted node:

1. Place a quantized SAM ONNX decoder file at one of the auto-discovered locations (or set `SAM_DECODER_ONNX_PATH` in `.env`):
   - `SAM_DECODER_ONNX_PATH=/path/to/sam2.1-hiera-tiny-decoder.onnx`
   - `~/.u2net/vit_b-decoder-quant.onnx` or `~/.u2net/sam_vit_b_01ec64.decoder.onnx`
   - `backend/models/sam2.1-hiera-tiny-decoder.onnx` or `models/sam2.1-hiera-tiny-decoder.onnx`
2. Ensure local SAM encoder dependencies are available in the backend environment; otherwise the endpoint returns `503` (`segment.provider_unavailable`) and the editor automatically switches to **SAM Click Mode** (`segment-point`) without interrupting selection.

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
  --json
```

### Checklist

- **API & SPA Health (`health`)**: `GET /api/health` returns `200` with `"message"`, and `GET /workspace` returns `200 text/html`.
- **Real Vision Providers (`providers`)**: Pass `--auth-token "$PAT"` (Personal Access Token via `Authorization: Bearer`) or `--session-cookie "$JWT"` (`Cookie: access_token=...`) with `--require-real-providers` to fail if `VISION_PROVIDER_MODE=mock` or any core task (`generate`, `remove_background`, `inpaint`) resolves to mock.
- **SAM2 `.onnx`, `.wasm` & Strict CORS (`sam_onnx_and_cors`)**: Confirms `/index.html` has no `ort`/`.wasm` preloads, missing `.wasm` returns `404`, optional `--wasm-path` returns `application/wasm` + `gzip` + `immutable`, `/api/sessions/segmentation/decoder-model` returns `application/octet-stream` (or warns on `404` unless `--require-sam-onnx` is set), and `OPTIONS /api/health` returns an exact `Access-Control-Allow-Origin` match (never `*`).
- **Object Storage (`storage`)**: `--check-storage` performs an atomic write/read/delete probe on `--local-storage-dir` when `STORAGE_PROVIDER=local`, or checks S3/R2 endpoint reachability (treating unsigned HTTP `403` as reachable).
- **Migrations & ARQ Worker (`migrations_and_worker`)**: `--check-alembic` asserts `alembic current == alembic heads` (single head), and `--redis-url` (supporting `redis://`, `rediss://`, `AUTH`, and `SELECT`) asserts `EXISTS arq:queue:health-check == 1`.
