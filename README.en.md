# AI Photo Studio

[![CI](https://github.com/JingYao152/AgentPictureFixer/actions/workflows/ci.yml/badge.svg)](https://github.com/JingYao152/AgentPictureFixer/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![React 19](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)](https://react.dev/)

[中文](README.md) | English

An Apple Pro-inspired, multi-layer non-destructive canvas studio and full-stack AI photo-editing agent.

Combining **<20ms in-process synchronous rendering (WebGL2 + Konva)** with **asynchronous vision model orchestration (ARQ + Redis Pub/Sub + SSE)**, it delivers a unified 29-tool contract powering a **Clarify / ReAct / Plan-And-Execute** agent, VLM canvas observation and self-verification loops, an MCP Server bridge, encrypted BYOK provider keys, and layered PSD interoperability.

---

## Key Features

- **Hybrid Execution Engine**: 17 synchronous tools (crop, flip, rotate, scale, move, blend modes, masks, text layers, undo/redo, 11-parameter real-time WebGL2 color grading) mutate `LayerDocument` JSONB in-process; 12 asynchronous vision tools (generation, BiRefNet/u2net background removal, layer decomposition, object extraction to layer, OCR text extraction, text region replacement, click-to-segment, inpainting/removal, background swap, relighting, outpainting, Real-ESRGAN upscaling) run via ARQ workers with live SSE progress streaming—supporting DashScope multi-reference generation/relight, NVIDIA NIM FLUX.2/Nemotron OCR, and `SAM_REMOTE_URL` remote pure-CPU ONNX offloading (`segment`, `remove_background`, and tiled `upscale`).
- **Controllable AI Editing Agent**: Deterministic routing dispatches instructions by complexity to `Clarify` (intent disambiguation), `ReAct` (iterative observe-and-edit loop with duplicate-action guards and async handoff), and `Plan-And-Execute` (DAG dependency validation, human-in-the-loop approval, per-step retry, and crash reconciliation), backed by VLM visual observation and automated Verify checks.
- **Pro Canvas & Client-Side SAM-2 Preview**: Apple HIG dark/light themes with vibrancy floating islands, 11-param WebGL2 non-destructive color grading + style presets, drag-to-reorder layers with thumbnails, hold/split before-after compare, brush + in-browser `onnxruntime-web` (WebGPU → WASM fallback + Redis embedding cache) SAM-2 live mask preview, multi-reference workflows, layered PSD import/export, and built-in starter projects.
- **Marketing Templates & Batch Pipeline (`/batch`)**: 4 built-in marketing scene templates plus user-defined template CRUD (`1:1` / `4:5` / `9:16`), enabling Batch Studio uploads of up to 20 images at once with one-click template pipelines, per-item SSE progress tracking, and ZIP export with `manifest.json`.
- **Usage Dashboard (`/usage`) & Evaluation**: Per-user real-time aggregation of AI invocations, success rates, queue quotas, storage usage, and estimated cost; plus `eval-live` / `eval-record` / `eval-replay` evaluation suites with portable offline replay.
- **Open Ecosystem & Concurrency Safety**: Built-in stdio / HTTP MCP Server (with Personal Access Tokens) for Claude Code / Cursor integration; encrypted per-user BYOK provider key storage; `SELECT ... FOR UPDATE` job claiming + `base_revision_id` optimistic concurrency control with single-flight client saves and cross-tab conflict merging.

---

## Architecture

```
  Browser (React 19 · Konva · WebGL2 · TanStack Query · Zustand)
        │  REST / SSE / Contract-First OpenAPI SDK (via Nginx)
        ▼
  FastAPI API & MCP Server (Multi-Worker Uvicorn · Python 3.13 · SQLAlchemy 2.0 · Pydantic v2)
    ├── PostgreSQL 17 ◀── PgBouncer (Transaction Pooling, DB_PGBOUNCER_MODE=true)
    ├── Agent Engine ──▶ Mode Router (Clarify / ReAct / Plan DAG)
    │                     ├── 17 SYNC_DOCUMENT Tools ──▶ LayerDocument JSONB (<20ms)
    │                     └── 12 ASYNC_WORKER Tools ───▶ Queue Redis (AOF noeviction)
    │                                                        │
    └── VLM Observe & Verify ◀── Revision Snapshots ◀── 4-Queue ARQ Workers
                                                         ├── q:io_cloud (CloudIOWorkerSettings · Cloud/BYOK)
                                                         ├── q:local_cv (LocalCVWorkerSettings · CPU/ONNX)
                                                         ├── q:batch_item (BatchItemWorkerSettings · Batch/ZIP)
                                                         ├── q:control (ControlWorkerSettings · Cron/Verify)
                                                         └── Cache Redis (allkeys-lru) ──▶ SSE Pub/Sub Live Stream
```

---

## Screenshots

| Dark Pro Workspace | Agent Plan Review & Execution Trace |
| :---: | :---: |
| ![Studio Dark Editor](docs/testing/screenshots/01-editor-uploaded.png) | ![Agent Plan Review](docs/testing/screenshots/agent-modes-plan.png) |

---

## Quick Start

### 1. Docker Compose (Recommended)

```bash
cp .env.example .env
just up          # Start PostgreSQL 17 + PgBouncer, dual Redis 7, migrations, multi-worker API, 4-queue isolated ARQ workers, and web
just ps          # Inspect service health
# Optional: also start the observability stack (Prometheus :9090 + Grafana :3001)
docker compose --profile app --profile monitoring up -d
```

> To enable the one-click demo account button on `/login` for local demos, set `DEMO_LOGIN_ENABLED=true` in `.env` (disabled by default).

### 2. Local Development

```bash
just infra-up    # Start PostgreSQL 17, PgBouncer, and dual Redis 7 (queue + cache/PubSub)
just dev-backend # Start FastAPI (:8000)
# In a new terminal, start the local single-process worker (containers use 4 isolated queue workers):
cd backend && uv run arq app.worker.worker.WorkerSettings
# In a new terminal, start the frontend dev server (:5173):
just dev-frontend
```

### 3. Quality Gates & Offline Evaluation

```bash
just verify      # Ruff + Pyright + Biome + TypeScript + backend/frontend tests + offline eval
just eval        # Run offline agent behavior evaluation (writes JSON/Markdown reports)
just smoke       # Model-free end-to-end smoke test (register -> session -> generate -> plan -> export)
```

---

## Documentation

- **System Architecture**: [`ARCHITECTURE.md`](ARCHITECTURE.md) · [`CONSTITUTION.md`](CONSTITUTION.md)
- **Live Agent Evaluation & Record/Replay**: [`docs/live-agent-evaluation.md`](docs/live-agent-evaluation.md)
- **MCP Server Integration**: [`docs/mcp-server.md`](docs/mcp-server.md)
- **Provider Profiles & Deployment**: [`docs/provider-profiles.md`](docs/provider-profiles.md) · [`docs/deployment.md`](docs/deployment.md)
- **100x Scaling, Load Testing & Observability Plan**: [`docs/testing/scale-100x-plan.md`](docs/testing/scale-100x-plan.md) (launch Prometheus `:9090` & Grafana `:3001` dashboards via `docker compose --profile app --profile monitoring up -d`)

---

## Contributing

Contributions are welcome! Please read [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) for local setup, the OpenSpec proposal workflow, and quality gate requirements. To report a security vulnerability privately, see [`SECURITY.md`](SECURITY.md).

## License

This project is licensed under the [MIT License](LICENSE).
