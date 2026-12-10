## Purpose

Exposes the studio's typed editing tools, session inspection, async job waiting, and export capabilities over the Model Context Protocol (MCP) so external coding and desktop agents can drive multi-layer edits safely.

## ADDED Requirements

### Requirement: MCP Tool Exposure from ToolRegistry
The system SHALL provide an MCP server supporting `stdio` and Streamable HTTP transports that exposes every registered `ToolSpec` in `ToolRegistry` with its Pydantic JSON schema, executing `SYNC_DOCUMENT` tools in-process and enqueuing `ASYNC_WORKER` tools via the existing job queue.

#### Scenario: External MCP client lists and invokes a sync tool
- **WHEN** an authenticated MCP client calls `tools/list` and invokes `adjust_color` on an owned session
- **THEN** the MCP server MUST validate parameters against `ToolRegistry`, commit a new `Revision`, and return the updated revision ID and layer summary.

#### Scenario: External MCP client invokes an async tool
- **WHEN** an authenticated MCP client invokes `remove_background` on an owned session
- **THEN** the MCP server MUST enqueue a `ToolRun` and return the `tool_run_id` and `queued` status without blocking the tool call indefinitely.

### Requirement: Session Inspection, Wait, and Export MCP Tools
The MCP server SHALL expose session lifecycle and inspection tools: `list_sessions`, `get_session_canvas` (returning `LayerDocument` summary and optional bounded thumbnail), `get_selection`, `wait_for_run` (polling until terminal status or timeout), and `export_session` (returning a downloadable asset reference or encoded output).

#### Scenario: Inspect canvas and wait for async completion
- **WHEN** an MCP client calls `get_session_canvas` followed by `wait_for_run` for a queued `ToolRun`
- **THEN** `wait_for_run` MUST return the terminal status, resulting `new_revision_id`, and provider provenance once the worker finishes.

### Requirement: MCP Authentication and Optimistic Concurrency
Every MCP write operation SHALL authenticate the caller (via Personal Access Token on HTTP or configured user identity on local `stdio`), enforce session ownership, and honor `base_revision_id` optimistic concurrency so concurrent Web editor edits are never silently overwritten.

#### Scenario: Stale base revision rejected over MCP
- **WHEN** an MCP client invokes a mutating tool with an outdated `base_revision_id`
- **THEN** the MCP server MUST return a structured revision-conflict error without mutating the session document.
