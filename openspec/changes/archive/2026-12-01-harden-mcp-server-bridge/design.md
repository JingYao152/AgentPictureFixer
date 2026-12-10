# Technical Design: Harden MCP Server Bridge

## 1. Optimistic Concurrency for `ASYNC_WORKER` Tools
In `backend/app/mcp/server.py:657-706`:
- Parse `base_revision_id = uuid.UUID(str(raw_base)) if raw_base else session.current_revision_id` **before** branching on `spec.execution_mode == "ASYNC_WORKER"`.
- Check `if base_revision_id != session.current_revision_id: raise RevisionConflictError(base_revision_id, session.current_revision_id)` unconditionally for both `SYNC_DOCUMENT` and `ASYNC_WORKER` tools.
- Pass `base_revision_id` (or store it alongside `effective` / `ToolRun.input_params` without breaking `spec.validate_params(params)`) so worker execution knows the client's expected base revision.

## 2. Catching `RevisionMissingError`
In `backend/app/mcp/server.py`:
- Import `RevisionMissingError` from `app.services.revision_svc`.
- Add `except RevisionMissingError as exc: return _error_result("session.revision_missing", str(exc))` in `_handle_call_tool` (`:805-833`) before `except KeyError`.

## 3. `ReplaceTextRegionParams` Schema Alignment
In `backend/app/tools/defs.py:388-416`:
- Add `model_config = ConfigDict(extra="forbid")`.
- Change `mask_asset_id: str | None = Field(default=None, ...)` to `mask_asset_id: uuid.UUID | None = Field(default=None, ...)` to match `EraseSelectionParams` and `ReplaceSelectionParams`.
- Strip and validate `font_family` when provided (`if v is not None and not v.strip(): raise ValueError(...)`), preventing whitespace-only values from defeating `worker.py:2114`'s `or "Inter"` fallback.
- Regenerate `backend/openapi.json` and `frontend/src/api/generated` via `just gen-api` to preserve contract-first parity.

## 4. MCP `export_session` & `_document_summary` Parity
- Include `"branch_name": active_revision.branch_name` in `_document_summary` (`server.py:337-345`).
- Extend `_HELPER_TOOLS` `export_session` schema (`server.py:145-169`) to support:
  - `format`: `["png", "jpeg", "webp", "psd"]`
  - Optional `preset_id`, `target_width`, `target_height`, `fit_mode`, `ai_upscale` validated via `SingleExportRequest` (reusing the same preset/dimension/upscale/pixel-guard logic as `backend/app/api/export.py`).
