# Design: Harden Nginx WASM Delivery & Full-Stack E2E Verification

## 1. Nginx Static WASM & Compression (`frontend/nginx.conf`)

- Add `gzip on;`, `gzip_vary on;`, `gzip_min_length 1024;`, and `gzip_types text/plain text/css application/json application/javascript text/xml application/xml image/svg+xml application/wasm;` inside the `server` block.
- Change `location /api/` to `location ^~ /api/` so API paths with file-like extensions cannot be intercepted by the static regex, and set `gzip off;` explicitly inside `location ^~ /api/` alongside `proxy_buffering off;` so SSE streams are never buffered by compression.
- Extend the immutable static asset location regex to include `wasm`:
  `location ~* \.(?:css|js|mjs|wasm|png|jpe?g|gif|svg|webp|ico|woff2?)$`
- Replace `expires 30d;` + `add_header Cache-Control "public, immutable";` with a single `add_header Cache-Control "public, max-age=2592000, immutable";` to avoid duplicate `Cache-Control` headers, while keeping `try_files $uri =404;` so missing `.wasm` paths never fall back to `index.html`.
- **COOP/COEP decision**: Intentionally omit `Cross-Origin-Opener-Policy` / `Cross-Origin-Embedder-Policy` headers so OAuth popups and external avatar URLs remain unaffected; `onnxruntime-web` 1.31 automatically falls back to single-threaded WASM when `SharedArrayBuffer` is unavailable.

## 2. E2E Harness & Commercial Suite Fixes

- `frontend/e2e/stack.ts`: fall back to `process.env.PLAYWRIGHT_BASE_URL` when `E2E_FRONTEND_URL` is unset so running Playwright against Docker web (`http://127.0.0.1:3000`) does not silently skip.
- `frontend/e2e/commercial-features.spec.ts`:
  - Fix launch modal submit button regex to `/生成并进入编辑器|Generate & Open Editor/` (matching `en.json` and `zh-CN.json`).
  - Align English fallback regexes (`Use Template`, `2 / 20 images`, `Download ZIP`, `Workspace`, `/7 days/i`, `/90 days/i`) and increase batch export button wait timeout to `60_000` ms.

## 3. Full-Stack Migration & E2E Acceptance

- Build and start the Docker stack (`just up`) or local stack, verify `alembic upgrade head` reaches `0012_user_marketing_templates`, verify live nginx `.wasm` headers & `404` behavior via `curl`, and execute `just smoke`, `test_commercial_features_e2e.py`, and `commercial-features.spec.ts` confirming `passed` (not `skipped`).
