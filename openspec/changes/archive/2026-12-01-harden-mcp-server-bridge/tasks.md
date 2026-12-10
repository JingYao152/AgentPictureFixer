# Tasks: Harden MCP Server Bridge

## 1. MCP Concurrency & Error Contract Fixes
- [x] 1.1 Validate `base_revision_id` against `session.current_revision_id` before enqueueing `ASYNC_WORKER` jobs in `backend/app/mcp/server.py` (raising `RevisionConflictError` on mismatch) and propagate base revision metadata. Verify: `cd backend && uv run pytest tests/test_mcp_server.py -k "base_revision or conflict" -q`
- [x] 1.2 Catch `RevisionMissingError` in `_handle_call_tool` (`backend/app/mcp/server.py`) and return `_error_result("session.revision_missing", str(exc))`. Verify: `cd backend && uv run pytest tests/test_mcp_server.py -k "revert" -q`

## 2. Tool Schema Alignment & MCP Capability Parity
- [x] 2.1 Update `ReplaceTextRegionParams` in `backend/app/tools/defs.py` to add `model_config = ConfigDict(extra="forbid")`, type `mask_asset_id: uuid.UUID | None`, and reject whitespace-only `font_family`. Verify: `cd backend && uv run pytest tests/test_replace_text_region.py -q`
- [x] 2.2 Include `branch_name` in `_document_summary` and extend MCP `export_session` in `backend/app/mcp/server.py` to support `psd`, `preset_id`, `target_width`/`target_height`, `fit_mode`, and `ai_upscale` via the shared export service. Verify: `cd backend && uv run pytest tests/test_mcp_server.py -k "export or summary" -q`
- [x] 2.3 Regenerate OpenAPI schema and frontend TS SDK if schema changed, and verify zero OpenAPI drift. Verify: `just gen-api && cd backend && uv run python -c "import json; from app.main import app; assert open('openapi.json').read() == json.dumps(app.openapi(), indent=2)"`

## 3. Full Verification
- [x] 3.1 Run backend lint, strict typecheck, and MCP/tool test suites. Verify: `cd backend && uv run ruff check . && uv run pyright && uv run pytest tests/test_mcp_server.py tests/test_replace_text_region.py -q`
