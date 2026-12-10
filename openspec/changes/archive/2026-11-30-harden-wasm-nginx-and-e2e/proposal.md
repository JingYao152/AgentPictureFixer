# Proposal: Harden Nginx WASM Delivery & Full-Stack E2E Verification (`harden-wasm-nginx-and-e2e`)

## Why

Introducing `onnxruntime-web` (`wire-browser-sam2-onnx-runtime`) causes `vite build` to emit a ~29 MB `ort-wasm-*.wasm` runtime asset alongside JS chunks, yet `frontend/nginx.conf` neither includes `.wasm` in its immutable static asset rule nor enables gzip compression for WASM/JS/CSS payloads. In addition, the latest migrations (`0011_batch_jobs`, `0012_user_marketing_templates`) and the new commercial E2E suites (`test_commercial_features_e2e.py`, `commercial-features.spec.ts`) need a real full-stack container/local verification pass to confirm end-to-end runtime stability.

## What Changes

- Update `frontend/nginx.conf`:
  - Include `wasm` in the immutable static asset regex (`\.(?:css|js|mjs|wasm|png|jpe?g|gif|svg|webp|ico|woff2?)$`) so missing `.wasm` files return `404` instead of SPA `index.html` and valid `.wasm` assets receive 30-day immutable caching.
  - Enable `gzip on;` with `application/wasm`, `application/javascript`, `text/css`, `application/json`, and `image/svg+xml` so the ~29 MB WASM binary transfers at ~7 MB over HTTP.
- Execute full-stack migration and end-to-end acceptance against the live Postgres 17 + Redis 7 + ARQ Worker + FastAPI + Frontend stack:
  - Verify `alembic upgrade head` applies through `0012_user_marketing_templates` cleanly.
  - Run `just smoke`, `E2E=1 uv run pytest -m e2e tests/e2e/test_commercial_features_e2e.py`, and `pnpm exec playwright test e2e/commercial-features.spec.ts` (fixing any real-stack issues uncovered during execution).

## Capabilities

### New Capabilities

<!-- None: extends existing `deployment` capability. -->

### Modified Capabilities

- `deployment`: Require the production nginx web container to serve `.wasm` assets with immutable caching, `404` on missing files (no SPA HTML fallback), and gzip compression enabled for WASM/static text assets.

## Impact

- **Deployment / Web**: `frontend/nginx.conf`.
- **Verification**: Real-stack execution of Alembic migrations, backend E2E (`test_commercial_features_e2e.py`), and Playwright E2E (`commercial-features.spec.ts`).
- **LayerDocument / ToolSpec**: Unchanged.
