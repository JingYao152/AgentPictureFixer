# Change Proposal: Harden MCP Server Bridge Concurrency, Error Contract, and Tool Parity

## Why
Audit of `backend/app/mcp/server.py` and newly added `ToolSpec` definitions revealed two P0 contract defects in the MCP server plus schema/capability drift:
1. `dispatch_tool` (`backend/app/mcp/server.py:191-198, 659-700`) advertises `base_revision_id` on every tool schema and pops it from arguments, but silently ignores it on the `ASYNC_WORKER` branch, allowing stale MCP clients to enqueue async edits over newer Web editor revisions in violation of `openspec/specs/mcp-server-bridge/spec.md:27-32`.
2. Calling `revert_revision` over MCP with a nonexistent `target_revision_number` raises `RevisionMissingError(LookupError)` (`server.py:708-714`), which is not caught by `_handle_call_tool` (`server.py:805-833`), leaking an unhandled exception instead of a structured MCP error.
3. `ReplaceTextRegionParams` (`backend/app/tools/defs.py:388-416`) is the only tool schema missing `model_config = ConfigDict(extra="forbid")`, types `mask_asset_id` as `str | None` instead of `uuid.UUID | None`, and accepts whitespace-only `font_family`.
4. MCP helper tools lag behind 2026-12-01 capabilities: `export_session` only supports `png|jpeg|webp` + `scale` (missing `psd`, commercial `preset_id`, `target_width`/`target_height`, `fit_mode`, and `ai_upscale`), and `_document_summary` omits `branch_name`.

## What Changes
- **Async Optimistic Concurrency (`mcp-server-bridge`)**: Validate `base_revision_id` against `session.current_revision_id` (raising `RevisionConflictError` on mismatch) before enqueueing `ASYNC_WORKER` jobs in `backend/app/mcp/server.py`, and persist `base_revision_id` in the job's execution metadata/input context.
- **Structured Missing-Revision Error (`mcp-server-bridge`)**: Catch `RevisionMissingError` in `_handle_call_tool` and return `_error_result("session.revision_missing", str(exc))`.
- **MCP Export & Canvas Summary Parity (`mcp-server-bridge`)**: Include `branch_name` in `_document_summary` and extend `export_session` to accept `psd` and commercial export parameters (`preset_id`, `target_width`, `target_height`, `fit_mode`, `ai_upscale`) reusing the shared export pipeline.
- **Tool Schema Consistency (`tool-registry-and-dag-planner`)**: Add `model_config = ConfigDict(extra="forbid")`, type `mask_asset_id: uuid.UUID | None`, and reject whitespace-only `font_family` on `ReplaceTextRegionParams`, then regenerate OpenAPI and TypeScript SDK.

## Impact
- Affected capabilities: `mcp-server-bridge`, `tool-registry-and-dag-planner`.
- Affected code: `backend/app/mcp/server.py`, `backend/app/tools/defs.py`, `backend/openapi.json`, `frontend/src/api/generated/`, `backend/tests/test_mcp_server.py`.
