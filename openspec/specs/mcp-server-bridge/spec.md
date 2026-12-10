# mcp-server-bridge Specification

## Purpose

Exposes the studio's typed editing tools, session inspection, async job waiting, and export capabilities over the Model Context Protocol (MCP) so external coding and desktop agents can drive multi-layer edits safely.

## Requirements

### Requirement: MCP Tool Exposure from ToolRegistry
The system SHALL provide an MCP server supporting `stdio` and Streamable HTTP transports that exposes every registered `ToolSpec` in `ToolRegistry` with its Pydantic JSON schema, executing `SYNC_DOCUMENT` tools in-process and enqueuing `ASYNC_WORKER` tools via the existing job queue.

#### Scenario: External MCP client lists and invokes a sync tool
- **WHEN** an authenticated MCP client calls `tools/list` and invokes `adjust_color` on an owned session
- **THEN** the MCP server MUST validate parameters against `ToolRegistry`, commit a new `Revision`, and return the updated revision ID and layer summary.

#### Scenario: External MCP client invokes an async tool
- **WHEN** an authenticated MCP client invokes `remove_background` on an owned session
- **THEN** the MCP server MUST enqueue a `ToolRun` and return the `tool_run_id` and `queued` status without blocking the tool call indefinitely.

### Requirement: Session Inspection, Wait, and Export MCP Tools
The MCP server SHALL expose `list_sessions`, `get_session_canvas` (including `branch_name` and optional bounded thumbnail), `get_selection`, `wait_for_run` (backed by Redis Pub/Sub event wakeup instead of 0.5s DB polling), and `export_session` (supporting `png`, `jpeg`, `webp`, `psd`, commercial `preset_id`, paired `target_width`/`target_height`, `fit_mode`, and `ai_upscale`, using transaction-decoupled batched asset loading).

#### Scenario: Inspect canvas and wait for async completion
- **WHEN** an MCP client calls `get_session_canvas` followed by `wait_for_run` for a queued `ToolRun`
- **THEN** `get_session_canvas` MUST include the active revision's `branch_name` and `wait_for_run` MUST wake via Redis Pub/Sub and return the terminal status, resulting `new_revision_id`, and provider provenance once the worker finishes.

#### Scenario: Export session via MCP with commercial preset or PSD format
- **WHEN** an MCP client invokes `export_session` with `preset_id="taobao_main"` or `format="psd"`
- **THEN** the MCP server MUST batch-load asset storage keys, commit the DB session prior to concurrent storage reads, validate parameters against the shared export contract, render and store the resulting asset, and return the downloadable asset reference.

### Requirement: MCP Authentication and Optimistic Concurrency
Every MCP write operation (`SYNC_DOCUMENT` and `ASYNC_WORKER`) SHALL authenticate the caller (60s-cached PAT on Streamable HTTP with throttled `last_used_at` and DNS rebinding protection, or configured user on local `stdio`), enforce session ownership, honor `base_revision_id` optimistic concurrency, and return structured MCP tool errors for revision conflicts and missing target revisions.

#### Scenario: Stale base revision rejected over MCP
- **WHEN** an MCP client invokes either a `SYNC_DOCUMENT` tool or an `ASYNC_WORKER` tool (e.g., `remove_background`) with an outdated `base_revision_id`
- **THEN** the MCP server MUST return a structured `session.revision_conflict` error without mutating the document or enqueueing a `ToolRun`.

#### Scenario: Missing revision number on revert_revision returns structured MCP error
- **WHEN** an MCP client invokes `revert_revision` with a `target_revision_number` that does not exist in the session
- **THEN** the MCP server MUST catch `RevisionMissingError` and return a structured `session.revision_missing` tool error instead of an unhandled exception.

#### Scenario: Invalid or missing PAT returns 401 without polluting auth cache
- **WHEN** an unauthenticated or invalid Bearer token is sent to the Streamable HTTP MCP endpoint
- **THEN** `PatAuthASGI` MUST return HTTP `401` (`auth.required` or `auth.invalid_token`) and MUST NOT cache negative identities as valid users.

### Requirement: Transaction-Decoupled Batched Asset Loading
In `backend/app/mcp/server.py`, `_load_asset_bytes` SHALL collect all unique `asset_id` and `mask_asset_id` UUIDs, fetch `storage_key` and `user_id` via one batched `WHERE id IN (...)` query, immediately call `await db.commit()` to release the DB connection, and read object storage concurrently via `asyncio.gather` bounded by `asyncio.Semaphore(8)`.

#### Scenario: Multi-layer document loads assets with one SQL query and bounded concurrency
- **WHEN** `_load_asset_bytes` loads a document referencing 12 distinct assets
- **THEN** it MUST execute a single batched `WHERE id IN (...)` query, commit the DB session before any `storage.read_file_bytes` call starts, and execute at most 8 storage reads concurrently via `asyncio.Semaphore(8)`.

#### Scenario: Unauthorized asset references are filtered out before storage I/O
- **WHEN** a document references an asset UUID owned by a different user
- **THEN** `_load_asset_bytes` MUST exclude that asset after the batched query and MUST NOT read its bytes from storage.

### Requirement: Event-Driven Run Waiting via Redis Pub/Sub
`_wait_for_run` in `backend/app/mcp/server.py` SHALL subscribe to `session:{session_id}:events` over Redis Pub/Sub instead of polling Postgres every 0.5s, execute one post-subscribe DB check to close the race window, wake on terminal events (`step_completed`, `error`, `cancelled`) to read final state once, fall back to coarse backoff (`>= 2.0s`) if Redis is unavailable, and clean up Pub/Sub in `finally`.

#### Scenario: Run completion wakes waiter immediately via Redis Pub/Sub without DB polling
- **WHEN** an MCP client calls `wait_for_run` for a `queued` or `running` `ToolRun` and the worker publishes a terminal event on `session:{session_id}:events`
- **THEN** `_wait_for_run` MUST wake from Pub/Sub without issuing periodic 0.5s SQL polls, read the final `ToolRun` state once, and return `timed_out: false` with the terminal status and `new_revision_id`.

#### Scenario: Run completing during subscription setup is not missed
- **WHEN** a `ToolRun` transitions to `succeeded` between the initial ownership lookup and Redis Pub/Sub subscription
- **THEN** the immediate post-subscribe DB check MUST detect the terminal state and return immediately without waiting until `timeout_seconds`.

#### Scenario: Redis Pub/Sub outage degrades gracefully without crashing
- **WHEN** Redis Pub/Sub connection fails during `_wait_for_run`
- **THEN** `_wait_for_run` MUST fall back to coarse backoff polling until the run settles or `timeout_seconds` elapses, returning the standard `wait_for_run` contract.

### Requirement: Cached PAT Authentication and Standalone DNS-Rebinding-Protected ASGI
`PatAuthASGI` SHALL cache validated PAT identities by SHA-256 token hash for 60s in-process and in Redis (`auth:pat:{token_hash}`) and throttle `last_used_at` DB updates to at most once per 300s (`auth:pat_touch:{token_hash}`). `backend/app/mcp/server.py` SHALL expose a standalone ASGI entrypoint (`create_mcp_asgi_app` / `mcp_standalone_app`) with `TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=...)`.

#### Scenario: Repeated PAT requests hit 60-second auth cache and throttle last_used_at writes
- **WHEN** an authenticated MCP client sends 20 Streamable HTTP requests within 60 seconds using the same valid PAT
- **THEN** Postgres `authenticate_token` MUST be queried at most once (on initial cache miss), `last_used_at` MUST be updated at most once within 300 seconds, and no plaintext PAT may be stored in Redis or logs.

#### Scenario: DNS rebinding Host header is rejected by TransportSecuritySettings
- **WHEN** an HTTP request arrives at the Streamable HTTP MCP ASGI app with an untrusted `Host` header outside `allowed_hosts`
- **THEN** `TransportSecuritySettings` DNS rebinding protection MUST reject the request before executing any MCP tool handler.

#### Scenario: Standalone MCP ASGI app can be mounted or served independently
- **WHEN** an operator starts Uvicorn targeting `app.mcp.server:mcp_standalone_app`
- **THEN** the ASGI application MUST serve Streamable HTTP MCP traffic with `PatAuthASGI` and DNS rebinding protection enabled independently of the main FastAPI router.
