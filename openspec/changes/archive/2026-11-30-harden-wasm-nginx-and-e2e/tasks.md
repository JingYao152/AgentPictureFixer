# Tasks: Harden Nginx WASM Delivery & Full-Stack E2E Verification

## 1. Nginx WASM & Compression Hardening

- [x] 1.1 Update `frontend/nginx.conf` (`^~ /api/` with `gzip off;`, `.wasm` in static regex, single merged `Cache-Control` header, and `gzip_types` including `application/wasm`) and validate syntax with `nginx -t`.
- [x] 1.2 Fix `frontend/e2e/stack.ts` (`PLAYWRIGHT_BASE_URL` fallback), `frontend/e2e/commercial-features.spec.ts` (button/i18n regexes, `[multiple]` selector, and post-login console check), and `backend/app/api/batch.py` (async `MissingGreenlet` fix on `POST /api/batch-jobs`).

## 2. Full-Stack Migration, Nginx Header & E2E Acceptance

- [x] 2.1 Verify Alembic head (`0012_user_marketing_templates`) and live nginx `.wasm` headers (`Content-Type: application/wasm`, `Content-Encoding: gzip`, `Cache-Control: public, max-age=2592000, immutable`) + missing `.wasm` `404`.
- [x] 2.2 Run backend commercial E2E suite against the running stack (`4 passed`).
- [x] 2.3 Run Playwright commercial E2E against the running stack (`1 passed`).
- [x] 2.4 Validate `openspec validate harden-wasm-nginx-and-e2e` and backend/frontend lint & type checks.
