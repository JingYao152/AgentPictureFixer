## Why

The frontend ships English UI copy with a handful of hardcoded Chinese strings, so the product has no consistent language story. Errors compound the problem: the backend returns only an English `detail` string, and each frontend call site invents its own message, so error text cannot be localized and drifts from the actual failure.

## What Changes

- Add `zh-CN` and `en` locales to the frontend via `react-i18next`, covering every user-facing string in authentication, workspace, editor, and settings.
- Detect the initial language from the browser (`navigator.languages`), defaulting to `en`; an explicit choice is persisted locally in `studio.preferences` and never synced to the backend.
- Add a language control to the settings page alongside the existing appearance control.
- Introduce a stable `error_code` on backend error responses, plus named `params`, while keeping the existing English `detail` as the developer fallback.
- Route all frontend error rendering through one resolver: known `error_code` → localized message with parameters, unknown code → server `detail`, no payload → generic localized text.

## Capabilities

### New Capabilities

- `localization`: language selection, persistence, initial detection, and the requirement that every user-facing string resolve through the translation catalogue.
- `error-contract`: the shape and stability guarantees of API error responses (`error_code`, `params`, preserved `detail`) and how clients resolve them to human-readable text.

### Modified Capabilities

None. Existing capabilities describe behavior, not error payload shape; the new `error-contract` capability owns that contract.

## Impact

- Backend: new error type and code catalogue under `backend/app/core/`, replacing `HTTPException` raises across `backend/app/api/{auth,sessions,assets,export,plans,events,segmentation}.py`; `backend/openapi.json` regenerated; backend tests extended to assert `error_code`.
- Frontend: `i18next` + `react-i18next` added; new `frontend/src/i18n/` (config, `en`/`zh-CN` catalogues, error resolver); `usePreferencesStore` gains a persisted `language`; roughly 30 components and pages switch from literal copy to `t()`.
- Generated SDK: error response types change and `src/api/generated/` must be regenerated.
- Not included: translating agent-generated content, LLM plan steps, or transactional email bodies; server-side storage of the language preference.
