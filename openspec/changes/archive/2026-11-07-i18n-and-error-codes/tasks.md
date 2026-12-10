## 1. Backend error contract

- [x] 1.1 Create `backend/app/core/errors.py` with `ErrorCode(StrEnum)` and `AppError(HTTPException)` carrying `error_code` and `params`; verify with a unit test that constructs an `AppError` and asserts its status, code, detail, and params
- [x] 1.2 Register an `AppError` handler and a `RequestValidationError` handler in `backend/app/main.py`; verify with tests asserting an `AppError` response body is exactly `{detail, error_code, params}` and a schema-violating request returns 422 with `error_code: "request.validation_failed"`
- [x] 1.3 Add `ApiError` in `backend/app/schemas/errors.py` and a shared `ERROR_RESPONSES` mapping attached at `APIRouter(...)` construction; verify the generated `openapi.json` documents the envelope on every operation
- [x] 1.4 Convert every `HTTPException` raise in `backend/app/api/{auth,sessions,assets,export,plans,events,segmentation}.py` to `AppError` with a catalogue code, moving variable values out of `detail` into named `params`; verify `cd backend && uv run pytest` passes
- [x] 1.5 Add a catalogue-coverage test asserting every code emitted by the endpoint tests exists in `ErrorCode` and every declared code is emitted by at least one test; verify `cd backend && uv run pytest tests/test_error_codes.py` passes

## 2. Asynchronous failure codes

- [x] 2.1 Add Alembic revision `0004` adding nullable `error_code` (`String(64)`) and `error_params` (`JSONB`) to `tool_runs`, and map them on the `ToolRun` model; verify `cd backend && uv run alembic upgrade head` succeeds
- [x] 2.2 Set `error_code` and `error_params` in the worker's failure path instead of only the generic English sentence; verify `cd backend && uv run pytest tests/test_worker.py` passes with the code persisted
- [x] 2.3 Include `error_code` and `params` in both the live SSE `error` event and the reconnect snapshot; verify `cd backend && uv run pytest tests/test_events.py` asserts both payloads carry the same code

## 3. Contract regeneration

- [x] 3.1 Run `just gen-api` and confirm `backend/openapi.json` gains the `ApiError` schema and `frontend/src/api/generated/types.gen.ts` exposes it; verify `cd frontend && pnpm tsc --noEmit` passes

## 4. Frontend i18n foundation

- [x] 4.1 Add `i18next` and `react-i18next` to `frontend/package.json` and create `frontend/src/i18n/index.ts` initialising both locales synchronously from bundled resources; verify `pnpm tsc --noEmit`
- [x] 4.2 Add `language: "zh-CN" | "en"` to `usePreferencesStore`, resolved once from the stored preference, then `navigator.languages`, then `en`; verify a store test covers stored preference, Chinese browser, and non-Chinese browser
- [x] 4.3 Add a sync hook that applies the store language through `i18next.changeLanguage` and `document.documentElement.lang`, and extend the pre-paint script in `frontend/index.html` to set the same attribute; verify a test asserts `lang` after a language change
- [x] 4.4 Create `frontend/src/i18n/locales/en.json` and `zh-CN.json` with the surface namespaces and add a test asserting identical key sets and no empty values; verify `pnpm test` fails when a key is removed from one catalogue
- [x] 4.5 Add a language control to `frontend/src/pages/settings/SettingsPage.tsx` beside the appearance control; verify a Testing Library test that selecting a language updates the store and re-renders copy

## 5. String migration

- [x] 5.1 Convert authentication surfaces (`AuthPage`, `OtpInput`, `SSOButtons`, guards) to `t()`; verify no literal user-facing strings remain and existing tests pass
- [x] 5.2 Convert workspace surfaces (`WorkspacePage`, `SessionCard`, `UploadDropzone`) to `t()`; verify no literal user-facing strings remain and existing tests pass
- [x] 5.3 Convert editor surfaces (`StudioEditorPage`, `Toolbox`, `TopNav`, `BottomNav`/`BottomBar`, `Inspector`, `AgentBar`, `PlanReviewCard`, `CandidateDrawer`, `ExportModal`, `ScrubberSlider`) to `t()`; verify no literal user-facing strings remain and existing tests pass
- [x] 5.4 Convert settings and remaining shared UI to `t()`; verify no literal user-facing strings remain and existing tests pass
- [x] 5.5 Pin the test locale to `en` in `frontend/src/test/setup.ts` so existing assertions stay meaningful; verify `pnpm test` passes unchanged

## 6. Error resolution

- [x] 6.1 Implement `frontend/src/i18n/errorMessage.ts` resolving a known `error_code` plus `params` to a translated message, falling back to the server `detail`, then to a generic message; verify unit tests cover all three branches
- [x] 6.2 Replace every hardcoded `setMessage("…")` and inline error string with the resolver; verify a repository grep finds no literal error copy outside the catalogues
- [x] 6.3 Add `zh-CN` entries for every catalogue code in `errors.*`; verify the key-parity test and a test that every backend `ErrorCode` has a translation

## 7. Verification

- [x] 7.1 Run `cd backend && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest` and confirm all pass
- [x] 7.2 Run `cd frontend && ./node_modules/.bin/biome check . && pnpm tsc --noEmit && pnpm test && pnpm build` and confirm all pass
- [x] 7.3 Manually audit all four surfaces in both locales, including an authentication failure, a session-not-found error, and an asynchronous task failure; verify localized text, no key leakage, and no language flash on reload
