# mcp-server-bridge Specification Delta

## MODIFIED Requirements

### Requirement: Cached PAT Authentication and Standalone DNS-Rebinding-Protected ASGI
`PatAuthASGI` SHALL consult Cache Redis (`auth:pat:{token_hash}`) before its in-process fallback cache so that PAT revocation via `DELETE /api/auth/tokens/{token_id}` (`token_svc.invalidate_pat_cache`) takes effect immediately without waiting for the 60-second local TTL. Cached Redis entries MUST accept both raw user UUID strings and JSON payloads (`{"token_id": ..., "user_id": ...}`) written by `token_svc.authenticate_token`, and `_PAT_LOCAL_CACHE` SHALL only serve as a fallback when Cache Redis is unreachable.

#### Scenario: Revoking a previously cached PAT immediately returns 401 on Streamable HTTP
- **WHEN** an MCP client authenticates with a valid PAT (populating Redis and local caches) and the user subsequently revokes that PAT via `DELETE /api/auth/tokens/{token_id}` (deleting `auth:pat:{token_hash}` in Redis)
- **THEN** the very next `POST /mcp` request using that PAT MUST observe the Redis cache miss, evict any stale in-process entry, re-verify against PostgreSQL, and return HTTP `401` (`auth.invalid_token`).

### Requirement: Session Inspection, Wait, and Export MCP Tools
`wait_for_run` SHALL return the resulting `new_revision_id` from `ToolRun.output_revision_id` when populated, falling back to `ToolRun.result_data["new_revision_id"]` when the worker records the committed revision ID inside `result_data`.

#### Scenario: Worker stores new_revision_id in result_data
- **WHEN** an async `ToolRun` settles as `succeeded` with `output_revision_id=None` and `result_data={"new_revision_id": "<uuid>", ...}`
- **THEN** `wait_for_run` MUST return `"new_revision_id": "<uuid>"` in its structured payload.

## ADDED Requirements

### Requirement: Environment-Gated Live Streamable HTTP MCP E2E Acceptance
The backend test suite SHALL include an `@pytest.mark.e2e` test module (`backend/tests/e2e/test_live_mcp_workflow.py`) gated by `E2E=1` that verifies the full Streamable HTTP `/mcp` studio workflow against the live API, ARQ worker, remote CV, and cloud providers with real generation budget capped at `<= 2`, validating PAT auth/revocation, 29-tool + 5-helper MCP discovery, sync optimistic concurrency, async `decompose_layers(include_text=True)` real provenance and OCR/subject layers, and PNG + layered PSD export integrity, followed by full `purge_live_user` cleanup.
