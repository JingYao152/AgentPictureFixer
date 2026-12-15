# Tasks: Verify Live Streamable HTTP MCP Studio Workflow

## 1. OpenSpec & Design Alignment
- [x] 1.1 Create proposal, tasks checklist, and `mcp-server-bridge` spec delta under `openspec/changes/verify-mcp-live-studio-workflow/`.

## 2. Live-Discovered MCP Server Fixes & Offline Unit Tests
- [x] 2.1 Fix `_authenticate_pat_cached` in `backend/app/mcp/server.py` so Cache Redis (`auth:pat:{token_hash}`) is consulted before `_PAT_LOCAL_CACHE` (supporting both UUID string and `token_svc` JSON formats) and Redis misses evict `_PAT_LOCAL_CACHE`, guaranteeing immediate PAT revocation across API and MCP endpoints.
- [x] 2.2 Fix `_format_terminal_run_payload` in `backend/app/mcp/server.py` to resolve `new_revision_id` from `run.result_data["new_revision_id"]` when `run.output_revision_id` is `None`.
- [x] 2.3 Add offline unit tests in `backend/tests/test_mcp_server.py` verifying immediate PAT revocation after Redis key eviction (without calling `mcp_server.invalidate_pat_cache`) and `wait_for_run` `new_revision_id` fallback from `result_data`.

## 3. Environment-Gated Live MCP E2E Acceptance Suite
- [x] 3.1 Implement `backend/tests/e2e/test_live_mcp_workflow.py` (`@pytest.mark.e2e`, `E2E=1` gated, generation budget `<= 2`) covering PAT lifecycle (`401` unauthenticated/invalid/revoked), Streamable HTTP JSON-RPC handshake (`initialize` -> `tools/list` verifying all 29 registered editing tools + 5 helpers = 34 tools), synthetic e-commerce poster upload, sync `adjust_color` optimistic concurrency (`<20ms` `LayerDocument` mutation + stale `session.revision_conflict`), async `decompose_layers(include_text=True)` via `wait_for_run` with real non-mock provenance and OCR text + subject layers, and PNG + layered PSD export byte validation with full `purge_live_user` cleanup.
- [x] 3.2 Run `E2E=1 pytest -m e2e tests/e2e/test_live_mcp_workflow.py -v -s` against the live local stack (`:8000` + `apf-worker-lite` + `xlpr8:18791` + NIM/DashScope) and record handshake and export metrics.

## 4. Documentation & Quality Gates
- [x] 4.1 Update `docs/mcp-server.md` with verified GemBridge / Claude Code Streamable HTTP integration examples (zero real tokens) and live E2E instructions.
- [x] 4.2 Run `ruff format --check`, `ruff check .`, `pyright` (0 errors), full offline `pytest`, and independent read-only code review (`VERDICT: ZERO_P0_P1`).
