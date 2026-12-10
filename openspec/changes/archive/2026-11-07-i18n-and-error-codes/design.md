## Context

See `proposal.md` — Why for motivation.

Current state that shapes the approach:

- **Backend errors**: seven router modules raise plain `HTTPException(detail=...)` with roughly 40 distinct English strings, some embedding values (`"Invalid verification code. {n} attempt(s) remaining."`). There is no exception handler and no error schema in `backend/app/schemas/`. FastAPI derives `openapi.json` from Pydantic models; `pnpm gen:api` turns that into the TypeScript SDK.
- **Async failures**: `tool_runs.error_message` is free-text `Text`; the worker writes a generic English sentence on failure, publishes a Redis event, and the SSE endpoint replays the same row as a reconnect snapshot.
- **Frontend**: no i18n library. Copy is inline in components; `StudioEditorPage.tsx` additionally carries hardcoded Chinese messages while the rest of the UI is English. `usePreferencesStore` already persists `theme` under `studio.preferences` with a pre-paint script in `index.html`.
- **Generated client**: `@hey-api/client-fetch@0.13` collapses response types, so call sites already cast; new error types are consumed as raw JSON, not through the generated generic.

## Goals / Non-Goals

**Goals:**

- One error envelope, one client-side resolution path, and a code catalogue enforced by tests.
- Every user-facing string in the four surfaces resolves from a catalogue; switching language is instant and survives reload.
- Language resolution happens before first paint.

**Non-Goals:**

- Storing the language preference server-side or syncing it across devices.
- Translating agent output, LLM plan steps, tool descriptions, or transactional email bodies.
- Plural/gender complexity beyond what two locales need; adding a third locale.
- Reworking the hey-api response-type collapse (tracked separately).

## Decisions

### D1. `react-i18next` with bundled resources and synchronous initialisation

Resources for both locales are imported statically and passed to `i18next.init({ resources, lng, initImmediate: false })`, so the first render already has the correct language and nothing suspends. No backend resource loading, no `i18next-http-backend`.

Alternatives rejected: a hand-rolled typed dictionary (would have to reimplement interpolation and English plural selection, and loses `t()` ergonomics); `react-intl` (heavier ICU machinery than two locales justify).

### D2. Language lives in the existing preferences store

`usePreferencesStore` gains `language: "zh-CN" | "en"`, persisted alongside `theme`. Initial value is resolved once at store creation from `studio.preferences` → `navigator.languages` → `"en"`. A subscriber pushes the value into `i18next.changeLanguage()` and sets `document.documentElement.lang`.

Rejected: `i18next-browser-languagedetector` — it would keep a second, competing copy of the preference (localStorage under a different key) and disagree with the store after a language change. One persisted source, same as the theme decision.

### D3. The pre-paint script also sets `lang`

`index.html` already resolves the theme before the module bundle runs. It gains the same resolution for `document.documentElement.lang`, so the attribute is correct on the first paint rather than only after React mounts. The HTML shell contains no visible copy, so this is about correctness of metadata, not about avoiding a text flash — D1 already covers that.

### D4. Catalogue layout and drift guard

Catalogues live in `frontend/src/i18n/locales/{en,zh-CN}.json` with nested keys namespaced by surface (`auth.*`, `workspace.*`, `editor.*`, `settings.*`, `errors.*`). `en` is the source of truth. A Vitest test asserts both catalogues expose an identical key set and no empty values, so a missing translation fails CI rather than silently rendering a key.

Error messages use the code itself as the key path (`errors.auth.invalid_credentials`), which keeps the code → message mapping declarative instead of a second hand-maintained table.

### D5. `AppError` subclass of `HTTPException`, resolved by a registered handler

`backend/app/core/errors.py` defines `ErrorCode(StrEnum)` and:

```python
class AppError(HTTPException):
    def __init__(self, status_code, error_code, detail, params=None): ...
```

A handler registered for `AppError` emits `{"detail": str, "error_code": str, "params": dict}`. Starlette resolves handlers by walking the exception's MRO, so this handler wins over the default `HTTPException` one without disturbing framework-raised errors.

Rejected: passing a dict as `HTTPException.detail` (would nest the body under `detail`, breaking the documented shape); removing `detail` (breaking, and loses the developer fallback the proposal commits to).

`RequestValidationError` gets its own handler returning status 422 with `error_code: "request.validation_failed"`, an empty `params`, and FastAPI's original list under `detail`. The `detail` type therefore differs between validation errors (list) and application errors (string); clients never render the validation list.

### D6. `ApiError` schema is the documented contract; routers attach it

`backend/app/schemas/errors.py` declares `ApiError(detail: str, error_code: str, params: dict[str, Any])`. A shared `ERROR_RESPONSES` mapping is passed to `APIRouter(responses=...)` so `openapi.json` documents the envelope on every operation. This is documentation only — the runtime body is produced by the handler.

### D7. Async failures get two nullable columns

`tool_runs` gains `error_code: String(64) | None` and `error_params: JSONB | None` via Alembic revision `0004`. The worker sets them where it currently writes `error_message`; the SSE live event and the reconnect snapshot both emit `error_code` and `params`. Nullable, no backfill, no downtime.

Rejected: repurposing `result_data` (muddles success and failure payloads); encoding the code inside `error_message` (unparseable prose, defeats the purpose).

### D8. One frontend error resolver

`frontend/src/i18n/errorMessage.ts` exposes `resolveErrorMessage(error, t)`: read `error_code` and `params` from the API error body → `t("errors.<code>", params)`; if the code is unknown → the server `detail`; if there is no body → `t("errors.generic")`. Every current `setMessage("…")` call site routes through it.

### D9. Settings-only language control

The language control sits in the settings page next to the appearance control. The editor top navigation keeps only the theme toggle; it is already dense, and language is a set-once preference.

## Risks / Trade-offs

- **Catalogue drift as features land** → identical-key-set test plus a no-empty-value assertion; `en` first, `zh-CN` required by the same test.
- **`error_code` coverage gaps** → a backend test drives the endpoints and asserts every emitted code exists in `ErrorCode` and every declared code is reachable; unconverted `HTTPException` raises surface as missing codes.
- **Large diff across ~30 frontend files** → mechanical conversion, ordered by surface; the existing test suite must stay green with the test locale pinned to `en`.
- **`detail` type differs for 422** → documented in D5; the client ignores 422 `detail`.
- **Bundle growth (~40 KB gzip)** → accepted; only two locales, both statically bundled, no dynamic loading.
- **Language flash on slow devices** → synchronous i18next init removes the async gap; the pre-paint script keeps `lang` correct.
- **Migration on `tool_runs`** → nullable columns only; deploy backend before frontend.

## Migration Plan

1. Backend: add `AppError`/`ErrorCode`, convert raises, add `ApiError` schema and validation handler, run ruff/pyright/pytest.
2. Add the `tool_runs` migration and worker error codes; verify SSE payloads.
3. Regenerate `openapi.json` and the frontend SDK (`pnpm gen:api`).
4. Frontend: i18next setup and catalogues first, then per-surface conversion, then the error resolver.
5. Rollback is a normal revert; no data migration is required because both new columns are nullable and unused by the backend's own reads.

## Open Questions

None that would change the specs, the approach, or the task breakdown.
