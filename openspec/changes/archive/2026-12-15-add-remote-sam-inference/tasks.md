# Tasks: add-remote-sam-inference

- [x] 1. Ship standalone remote SAM ONNX inference microservice `scripts/remote_sam_service.py` and deploy on `xlpr8` (`172.16.170.135:18791` with Bearer auth).
  - Verify: `curl -fsS http://172.16.170.135:18791/health` returns `"status":"ok"` with `"encoder_loaded":true` and `"decoder_loaded":true`.
- [x] 2. Add `sam_remote_url`, `sam_remote_api_key`, and `sam_remote_timeout_seconds` to `Settings` (`backend/app/core/config.py`), delegate `/segment-embedding` to `{sam_remote_url}/v1/sam/embedding` in `backend/app/services/sam_embedding_svc.py`, and add remote decoder proxy fallback in `backend/app/api/segmentation.py`.
  - Verify: `cd backend && uv run ruff check . && uv run pyright && uv run pytest tests/test_sam_embedding.py tests/test_segmentation.py -q`.
- [x] 3. Exclude `onnxruntime-web` from Vite dev esbuild pre-bundling (`optimizeDeps.exclude` in `frontend/vite.config.ts`) and add `dev-worker` to `Justfile` plus `SAM_REMOTE_URL` documentation in `.env.example` and `docs/deployment.md`.
  - Verify: `cd frontend && pnpm exec biome check src && pnpm typecheck && pnpm test && pnpm build && pnpm check:bundle`.
- [x] 4. Run full backend & frontend quality gates and independent read-only Subagent P0/P1/P2 review, then verify live Mac -> `xlpr8` SAM WebGPU hover preview with zero local `rembg`/`onnxruntime` loaded in Mac RAM.
  - Verify: `cd backend && uv run pytest -q` and live HTTP `/api/sessions/{id}/segment-embedding` + `/api/sessions/segmentation/decoder-model` return `200 OK`.
