# Proposal: Remote SAM Inference Offloading & Vite Dev ONNX Runtime Fix

## Why
Running quantized SAM ONNX encoder (`rembg` + `onnxruntime` + `scipy` + `numba`) inside the local macOS development API and ARQ worker processes consumes 700 MB–1.1 GB of unified memory per process. Meanwhile, a dedicated LAN compute server (`xlpr8`, 503 GiB RAM, 48 CPU threads) is reachable at 6 ms RTT. In addition, running `vite dev` (`pnpm dev`) without excluding `onnxruntime-web` from Vite's esbuild dependency pre-bundler causes `/node_modules/.vite/deps/ort-wasm-simd-threaded.jsep.wasm` to fall back to SPA `text/html`, silently forcing browser WebGPU hover segmentation into server-click fallback mode during development.

## What Changes
1. **Remote SAM Inference Support (`SAM_REMOTE_URL` / `SAM_REMOTE_API_KEY`)**:
   - Add `sam_remote_url`, `sam_remote_api_key`, and `sam_remote_timeout_seconds` to `Settings` (`backend/app/core/config.py`).
   - Update `sam_embedding_svc.py` so that when `settings.sam_remote_url` is configured, `get_or_compute_sam_embedding` delegates image embedding computation over async `httpx` (`POST {sam_remote_url}/v1/sam/embedding`), validates the returned `float16 + gzip` tensor contract, and caches the binary v2 blob in Redis without importing or loading local `onnxruntime`/`rembg` in local RAM.
   - Update `GET /api/sessions/segmentation/decoder-model` (`backend/app/api/segmentation.py`) to optionally proxy `{sam_remote_url}/v1/sam/decoder-model` when neither `sam_decoder_cdn_url` nor a local `.onnx` file is present.
2. **Standalone Remote SAM Microservice (`scripts/remote_sam_service.py`)**:
   - Ship a self-contained FastAPI + ONNX Runtime inference microservice exposing `/health`, `/v1/sam/embedding`, `/v1/sam/decoder-model`, and `OpenAICompatibleAdapter`-compatible `/images/segment` and `/images/remove-background`.
3. **Vite Dev `onnxruntime-web` WASM Resolution & `Justfile` `dev-worker`**:
   - Add `optimizeDeps: { exclude: ["onnxruntime-web"] }` to `frontend/vite.config.ts` so `pnpm dev` loads `.wasm`/WebGPU assets cleanly without SPA HTML fallback.
   - Add `dev-worker` recipe to `Justfile` and document `SAM_REMOTE_URL` in `.env.example` and `docs/deployment.md`.

## Impact
- Zero breaking changes to OpenAPI schemas or existing `LayerDocument` / `ToolSpec` contracts.
- Local macOS backend & worker run with core lightweight dependencies (`uv run` without `--extra cv`), saving ~800 MB–1.1 GB local RAM while retaining full browser WebGPU 0ms hover contour previews.
