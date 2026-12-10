## MODIFIED Requirements

### Requirement: Session Inspection, Wait, and Export MCP Tools
The MCP server SHALL expose `list_sessions`, `get_session_canvas` (including `branch_name` and optional bounded thumbnail), `get_selection`, `wait_for_run`, and `export_session` (supporting `png`, `jpeg`, `webp`, and `psd`, optional commercial `preset_id`, paired `target_width`/`target_height`, `fit_mode`, and `ai_upscale`).

#### Scenario: Inspect canvas and wait for async completion
- **WHEN** an MCP client calls `get_session_canvas` followed by `wait_for_run` for a queued `ToolRun`
- **THEN** `get_session_canvas` MUST include the active revision's `branch_name` and `wait_for_run` MUST return the terminal status, resulting `new_revision_id`, and provider provenance once the worker finishes.

#### Scenario: Export session via MCP with commercial preset or PSD format
- **WHEN** an MCP client invokes `export_session` with `preset_id="taobao_main"` or `format="psd"`
- **THEN** the MCP server MUST validate the parameters against the shared export contract, render and store the resulting asset, and return the downloadable asset reference.

### Requirement: MCP Authentication and Optimistic Concurrency
Every MCP write operation (both `SYNC_DOCUMENT` and `ASYNC_WORKER`) SHALL authenticate the caller (PAT on HTTP or configured user identity on local `stdio`), enforce session ownership, honor `base_revision_id` optimistic concurrency, and return structured MCP tool errors for revision conflicts and missing target revisions.

#### Scenario: Stale base revision rejected over MCP
- **WHEN** an MCP client invokes either a `SYNC_DOCUMENT` tool or an `ASYNC_WORKER` tool (e.g., `remove_background`) with an outdated `base_revision_id`
- **THEN** the MCP server MUST return a structured `session.revision_conflict` error without mutating the document or enqueueing a `ToolRun`.

#### Scenario: Missing revision number on revert_revision returns structured MCP error
- **WHEN** an MCP client invokes `revert_revision` with a `target_revision_number` that does not exist in the session
- **THEN** the MCP server MUST catch `RevisionMissingError` and return a structured `session.revision_missing` tool error instead of an unhandled exception.
