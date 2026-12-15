# Change Proposal: Verify Live Streamable HTTP MCP Studio Workflow & Fix Live Auth/Wait Parity

## Why

The Streamable HTTP `/mcp` bridge in `backend/app/mcp/server.py` has unit test coverage with mocked database/Redis doubles, but lacked an environment-gated live E2E acceptance suite exercising the real local service stack (`:8000` API + `apf-worker-lite` + PostgreSQL + Redis + `xlpr8:18791` remote CV + NVIDIA NIM OCR + DashScope).

Live Streamable HTTP `/mcp` probing against the running stack (`main @ 42689d3`) also uncovered two real contract defects in `backend/app/mcp/server.py`:
1. **P0 PAT Revocation Cache Bypass**: `_authenticate_pat_cached` checked the in-process `_PAT_LOCAL_CACHE` (60s TTL) *before* Redis `auth:pat:{token_hash}`. Because `DELETE /api/auth/tokens/{token_id}` calls `token_svc.invalidate_pat_cache(token_hash)` (which deletes the Redis key without touching `_PAT_LOCAL_CACHE`), a revoked PAT continued authenticating on `/mcp` with HTTP `200` for up to 60 seconds. Additionally, `_authenticate_pat_cached` only parsed raw UUID strings from `auth:pat:{token_hash}`, whereas `token_svc.authenticate_token` writes JSON `{"token_id": ..., "user_id": ...}` to the same key.
2. **P1 `wait_for_run` Missing `new_revision_id`**: `_format_terminal_run_payload` only read `run.output_revision_id`, which is left `None` by the ARQ worker (all async tool handlers store `"new_revision_id"` inside `run.result_data`). As a result, live `wait_for_run` calls over MCP returned `"new_revision_id": null` even after a successful revision commit.

## What Changes

- **Live MCP E2E Acceptance Suite (`backend/tests/e2e/test_live_mcp_workflow.py`)**:
  - Add an `@pytest.mark.e2e` suite gated by `E2E=1` (strictly capped at `<= 2` real image generation calls) that exercises the complete Streamable HTTP `/mcp` lifecycle against `http://127.0.0.1:8000`:
    - Disposable user registration + `POST /api/auth/tokens` PAT issuance + `401` verification for missing/invalid/revoked PATs.
    - Standard JSON-RPC handshake (`initialize` -> `notifications/initialized` -> `tools/list`) asserting all 29 registered `ToolSpec` editing tools plus 5 MCP helper tools (34 total) expose complete schemas (`session_id` required, `base_revision_id` present).
    - Synthetic e-commerce product poster upload (foreground product subject + crisp `"SUMMER SALE"` headline) and MCP-driven editing loop: sync `adjust_color` with `base_revision_id` optimistic concurrency (`<20ms` `LayerDocument` mutation + `session.revision_conflict` on stale revision), async `decompose_layers(include_text=True)` waited via `wait_for_run` asserting non-mock real provenance plus editable OCR text and subject layers, and `export_session` for both composite PNG and layered PSD (`8BPS` header) with full teardown via `purge_live_user`.
- **MCP Auth & Wait Parity Fixes (`backend/app/mcp/server.py` + `backend/tests/test_mcp_server.py`)**:
  - Query Redis `auth:pat:{token_hash}` *before* `_PAT_LOCAL_CACHE` (parsing both raw UUID strings and `token_svc` JSON payloads), evicting `_PAT_LOCAL_CACHE` on Redis miss so `DELETE /api/auth/tokens/{token_id}` takes effect immediately across processes while retaining `_PAT_LOCAL_CACHE` as a Redis-outage fallback.
  - Fall back to `run.result_data["new_revision_id"]` in `_format_terminal_run_payload` when `run.output_revision_id` is `None`.
  - Add offline unit tests covering both fixes in `backend/tests/test_mcp_server.py`.
- **Documentation (`docs/mcp-server.md`)**:
  - Add tested GemBridge and Claude Code Streamable HTTP integration examples (zero real tokens), document the 34 exposed tools (29 editing + 5 helper) and `Accept: application/json, text/event-stream` header, and document running the live E2E acceptance suite.

## Impact

- Affected capabilities: `mcp-server-bridge`.
- Affected files (strictly within Task C exclusive scope):
  - `backend/tests/e2e/test_live_mcp_workflow.py` (new)
  - `backend/app/mcp/server.py`
  - `backend/tests/test_mcp_server.py`
  - `docs/mcp-server.md`
  - `openspec/changes/verify-mcp-live-studio-workflow/**`
