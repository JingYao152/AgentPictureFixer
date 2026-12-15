# Changelog

All notable changes to **AI Photo Studio (AgentPictureFixer)** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.0] - 2026-12-15

### Added

#### Remote Pure-CPU ONNX Inference Offloading (`SAM_REMOTE_URL` / `remote-sam`)
- **Remote SAM Embedding & Vision Offloading (`scripts/remote_sam_service.py`)**: offloads SAM ONNX image embedding (`POST /v1/sam/embedding`), point segmentation, `u2net.onnx` background removal, and pure-CPU tiled Real-ESRGAN ONNX super-resolution (`realesr-general-x4v3.onnx` via `POST /images/upscale` with 4 px tile alignment, 16 MiP output ceiling, RGBA transparency preservation, and fail-fast `503` on missing weights) to a remote CPU host with 0 MiB GPU VRAM.
- **Automatic `remote-sam` Registration & Cross-Provider Layer Decomposition**: setting `SAM_REMOTE_URL` automatically registers `remote-sam` (`priority=15`, `protocol="openai"`) for `segment`, `remove_background`, and `upscale` without installing `--extra cv`; `CloudAPIProvider` composes `decompose_layers` across `remote-sam` (`remove_background`) + `dashscope` (`inpaint`) when no single adapter declares `decompose_layers`.

#### NVIDIA NIM Next-Gen Endpoints & Hosted CV OCR
- **NVIDIA NIM FLUX.2 / FLUX-3 Generation & Hosted OCR (`NvidiaGenAIAdapter`)**: migrated off EOL `flux.1-*` (410 Gone) to `black-forest-labs/flux.2-klein-4b` and `black-forest-labs/flux-3-image-klein` (omitting upstream-forbidden `seed`/`steps` fields and aligning decoded outputs to requested dimensions), and added hosted `/cv/nvidia/nemotron-ocr-v1` (plus `baidu/paddleocr`) polygon OCR support.
- **Explicit OCR Coordinate-Space Contract & FAL OCR Endpoint Fix (`ocr_svc.py`, `adapters.py`)**: separated normalized polygon coordinates (NVIDIA NIM) from pixel `quad_boxes` (FAL), and updated `DEFAULT_FAL_TASK_MODELS[VisionTask.OCR]` to `fal-ai/florence-2-large/ocr-with-region`.

#### DashScope Relight, Multi-Reference Hardening & Live Evaluation Snapshots
- **DashScope `relight` & Multi-Reference Dimension Alignment (`DashScopeAdapter`)**: added `VisionTask.RELIGHT` to `budget` and BYOK `dashscope` configs, and aligned `generate()` outputs via `LANCZOS` whenever `reference_images` or `<512` / `>2048` `_fit_size` clamping produces upstream dimensions differing from the requested `(width, height)` (keeping exact-match bytes zero-reencode).
- **Live Complex Edit-Chain & Agent Eval Snapshots**: added `backend/tests/e2e/test_live_qwen_complex_chains.py` (dual-reference poster generation, reference-conditioned inpainting, and 4-step stateful Worker edit chains) and recorded `qwen-token-plan/qwen3.8-flash` live evaluation snapshots & `baseline.json` for permanent offline replay.

### Fixed
- **DashScope Error & Transient Retry Mapping**: ignored empty/null `code` fields on HTTP 200 payloads, mapped `Throttling*` / `*RateQuota*` / `LimitRequests` / `TooManyRequests` across `_request`, `submit_async`, and `poll_async` to retryable `AdapterError(RATE_LIMITED)`, added HTTP 401/403 credential mapping in `poll_async`, and marked `_download()` timeouts, HTTP `429`, and HTTP `>= 500` responses as retryable.
- **Prompt-Only `remote-sam` Grounding & BYOK Edit Model Preservation**: signaled `PromptUnsupportedError` on prompt-only `remote-sam` segmentation (unlocking Worker VLM `ground_region` -> remote SAM point fallback), fixed `CloudAPIProvider.for_user` overwriting `dashscope_edit_model` with `dashscope_generate_model`, fixed Vite dev `.wasm` serving for browser SAM-2 preview, and isolated local `.env` `SAM_REMOTE_URL` from offline unit tests.

## [0.1.0] - 2026-12-13

Initial open-source release of **AI Photo Studio (AgentPictureFixer)** under the MIT License.

### Added

#### 29-Tool Hybrid Execution Engine
- **17 synchronous in-process document tools (`SYNC_DOCUMENT`, <20 ms)**: crop, flip, rotate, scale, move, opacity/blend mode, layer visibility/reorder/delete/masking, text layer editing, undo/redo, and 11-parameter real-time color adjustments mutating `LayerDocument` JSONB directly.
- **12 asynchronous vision tools (`ASYNC_WORKER`)**: text-to-image generation, BiRefNet background removal, semantic layer decomposition, object extraction to layer (`extract_object_to_layer`), RapidOCR text extraction, text region replacement (`replace_text_region`), click-to-segment (SAM-2), inpainting/object removal, background replacement, relighting, outpainting, and upscaling executed via ARQ workers with live Redis Pub/Sub -> SSE progress streaming.
- **Pluggable `BaseVisionProvider` registry**: unified provider abstraction supporting cloud models, BYOK user credentials, and zero-cost deterministic `mock` mode for CI/E2E verification.

#### Three-Mode Controllable AI Agent & VLM Verify Loop
- **Deterministic Mode Router**: automatically routes instructions across `Clarify` (ambiguity resolution), `ReAct` (iterative observe-and-edit loop with duplicate-action suppression and async tool handoff), and `Plan-And-Execute` (DAG dependency validation, human-in-the-loop approval, single-step retry, and crash recovery reconciliation).
- **VLM Canvas Observation & Verify Loop**: captures canvas revision snapshots for visual inspection and automated post-execution verification (`verify_plan_job`).
- **Offline & Live Evaluation Harness**: `eval`, `eval-live`, `eval-baseline`, `eval-record`, and `eval-replay` workflows for reproducible agent behavior regression testing.

#### Pro Canvas Studio & Browser-Side SAM-2 ONNX Preview
- **Apple HIG Dual-Theme Workspace**: dark/light themes, floating glass islands, `⌘K` Studio command palette, layer drag-reorder with thumbnails, press-to-compare and split-screen comparison views, and built-in demo starter projects.
- **WebGL2 Non-Destructive Rendering**: 11-parameter real-time color grading pipeline on offscreen WebGL2 Canvas bridged into Konva, plus curated style presets.
- **Client-Side SAM-2 ONNX Preview**: `onnxruntime-web` decoder with automatic WebGPU -> WASM fallback, lazy-loaded bundle guard (`pnpm check:bundle`), Redis-cached image embeddings, and nginx `.wasm`/`.onnx` immutable static delivery with strict `=404` non-fallback.

#### PSD Interoperability, Brand Kit & Batch Marketing Pipeline (`/batch`)
- **Layered PSD Import & Export**: non-destructive multi-layer PSD round-trip via `psd-tools` and `pytoshop` alongside `pyvips` high-fidelity composite rendering.
- **Marketing Templates & Brand Kit**: 8 built-in marketing templates across 4 categories (`ecommerce_hero`, `lifestyle_scene`, `model_showcase`, `promo_poster`) plus custom template CRUD (`1:1`, `4:5`, `9:16`) and brand asset presets.
- **Batch Studio (`/batch`)**: upload up to 20 images per batch, apply template pipelines with isolated `q:batch_item` fan-out workers, track per-item SSE progress, and export packaged ZIP archives with `manifest.json`.

#### Open Ecosystem, MCP Server & BYOK Security
- **MCP Server Bridge**: built-in stdio and HTTP Model Context Protocol server authenticated via Personal Access Tokens (PAT) for direct integration with Claude Code, Cursor, and other MCP clients.
- **Encrypted BYOK Provider Settings**: per-user encrypted storage of custom vision/LLM provider API keys (`cryptography`) with zero secret baking in container images.
- **Concurrency & Revision Safety**: `SELECT ... FOR UPDATE` job claiming, `base_revision_id` optimistic concurrency control, frontend single-flight autosave, and cross-tab version conflict merging.
- **Usage & Cost Dashboard (`/usage`)**: per-user aggregation of AI invocations, success rates, queue quotas, storage usage, and estimated cost.

#### 100x Scaling Architecture (Waves 1–3) & Observability
- **Wave 1 (DB, Storage & Worker Isolation)**: PgBouncer transaction pooling (`DB_PGBOUNCER_MODE=true`), dual Redis split (persistent Queue Redis with AOF/`noeviction` + volatile Cache Redis with `allkeys-lru`), `libjemalloc2` memory tuning, and 4-queue ARQ worker isolation (`q:io_cloud`, `q:local_cv`, `q:batch_item`, `q:control`) with backward-compatible unified `WorkerSettings` for local dev.
- **Wave 2 (API Gateway & SSE Fan-Out)**: multi-worker Uvicorn with `--limit-concurrency`, `--timeout-graceful-shutdown 15`, `--proxy-headers`, Nginx keepalive upstream + regex SSE unbuffered routing with per-IP `limit_conn` and OTP `limit_req`, plus `/api/health/live` and `/api/health/ready` dependency probes.
- **Wave 3 (Observability & Loadtest SLO Gate)**: 21 `apf_*` Golden-Signal metrics with fail-closed `/metrics` scraping, Prometheus scrape & alert rules (`monitoring/prometheus/prometheus.yml`, `alerts.yml`), pre-provisioned Grafana 100x dashboard (`agent-picture-fixer-100x.json`), k6/Python loadtest & chaos scenarios (`scripts/loadtest/`), unified live + dry-run suite orchestrator (`run_suite.py`) with strict chaos safety gates, automated SLO gate verifier (`slo_gate.py`), and aligned 100x Docker Compose / monitoring deployment documentation (`docs/deployment.md`, `README.md`, `README.en.md`).

### Fixed
- **Release readiness 4-queue ARQ heartbeat verification (`scripts/release-readiness-check.py`)**: added `--worker-topology` (`auto` | `split` | `unified`, env `READINESS_WORKER_TOPOLOGY`) to verify all 4 split worker heartbeat keys (`q:io_cloud:health-check`, `q:local_cv:health-check`, `q:batch_item:health-check`, `q:control:health-check`) without false positives on partial worker outages while preserving `arq:queue:health-check` fallback for unified single-process development.
- **Ubuntu 24.04 `libvips 8.15.1` compatibility, unified dev worker 4-queue relay & Playwright E2E stability**: replaced `libvips 8.16+`-only `maxpair`/`minpair` in `render_svc.py` with `ifthenelse` helpers, eliminated 8-bit boolean mask overflow (`uchar * 255` -> `int`) in `mock_provider.py` alongside explicit `srgb` + `uchar` PNG output normalization in `image_svc.py` and `render_svc.py`, added an atomic Lua 4-queue relay to unified `WorkerSettings` for single-process local dev and Playwright E2E, aligned Inspector ARIA `role="tab"` locators with pre-navigation SSE interception and autosave synchronization across Playwright E2E suites, and aligned OpenAPI schema drift trailing-newline checks in CI and `Justfile`.

[0.2.0]: https://github.com/JingYao152/AgentPictureFixer/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/JingYao152/AgentPictureFixer/releases/tag/v0.1.0
