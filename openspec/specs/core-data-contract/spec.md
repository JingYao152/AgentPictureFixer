# core-data-contract Specification

## Purpose

Defines the non-destructive multi-layer canvas document contract (`LayerDocument`), the relational entity models in PostgreSQL 17, and asynchronous database persistence management for the AI Photo Studio.

## Requirements

### Requirement: Non-Destructive Multi-Layer Document Schema
The system SHALL provide a validated Pydantic schema hierarchy for `LayerDocument` specifying canvas width and height, active layer identifier, and an ordered array of `LayerNode` elements. Each `LayerNode` SHALL declare layer kind (`raster` or `text`), transform parameters (`x`, `y`, `scale_x`, `scale_y`, `rotation`, `flip_x`, `flip_y`, `crop`), `blend_mode` (`normal`, `multiply`, `screen`, `overlay`, or `soft_light`, defaulting to `normal`), optional `mask_asset_id` and `mask_inverted` (defaulting to `false`), and 11 bounded color adjustments (`exposure`, `contrast`, `highlights`, `shadows`, `temperature`, `tint`, `saturation`, `vibrance`, `clarity`, `vignette` within [-1.0, 1.0], and `sharpen` within [0.0, 1.0]). A `text` layer SHALL declare `text_content`, a non-empty `font_family`, a `font_size` within [1, 1000], and a `font_color` expressed as a hex or rgba color. A `raster` layer MAY declare an `asset_id`; a text layer MUST NOT require one. Each `LayerNode` MAY declare `source_hash`, a stable digest of the source material used to create a derived layer, including an extracted object or an OCR-generated text layer; it MUST round-trip through serialization unchanged and MUST be ignored when absent. OCR-generated text layers SHALL satisfy the same text-layer requirements and SHALL declare canvas-relative positions and a positive font size derived from the recognized box height.

#### Scenario: Valid LayerDocument validation and serialization
- **WHEN** a valid JSON object matching the LayerDocument schema is validated
- **THEN** the system MUST instantiate a strongly typed `LayerDocument` and serialize it back to identical JSON structure without data loss.

#### Scenario: Out-of-bounds parameter rejection
- **WHEN** a `ColorAdjustments` parameter exceeds the specified range (such as `exposure > 1.0` or `sharpen < 0.0`), an unsupported `blend_mode` is supplied, or canvas dimensions are non-positive
- **THEN** the system MUST raise a validation error and reject the document state.

#### Scenario: Extracted layer provenance round-trip
- **WHEN** a `LayerNode` carries a `source_hash`
- **THEN** serialization and deserialization MUST preserve the value, and documents created before this field existed MUST remain valid without it.

#### Scenario: Blend mode and mask fields round-trip with legacy defaults
- **WHEN** a `LayerNode` carries `blend_mode="overlay"`, `mask_asset_id`, and `mask_inverted=true`
- **THEN** serialization and deserialization MUST preserve all three fields, and legacy documents omitting them MUST default to `normal`, `null`, and `false`.

#### Scenario: OCR text layer round-trip
- **WHEN** an OCR-generated text layer carrying content, font family, font size, font color, canvas position, and `source_hash` is serialized and deserialized
- **THEN** every text attribute, position, and the provenance hash MUST be preserved exactly.

#### Scenario: Text layer round-trip
- **WHEN** a text layer with content, font family, font size, and font color is serialized and deserialized
- **THEN** every text attribute MUST be preserved exactly.

#### Scenario: Invalid text attributes rejected
- **WHEN** a text layer declares an empty font family, a font size outside [1, 1000], or an unparsable font color
- **THEN** the system MUST raise a validation error and reject the document state.

### Requirement: Core Relational Database Entities
The system SHALL provide SQLAlchemy 2.0 ORM models using `Mapped[...]` type annotations for 7 core PostgreSQL 17 tables: `users`, `assets`, `edit_sessions`, `revisions`, `execution_plans`, `tool_runs`, and `agent_messages`.
1. `users`: Stores user credentials (`id`, `email`, `password_hash`, `created_at`).
2. `assets`: Stores file metadata (`id`, `user_id`, `storage_key`, `mime_type`, `width`, `height`, `file_size`, `has_alpha`, `blurhash`, `created_at`).
3. `edit_sessions`: Stores session root state (`id`, `user_id`, `title`, `source_asset_id`, `current_revision_id`, `candidate_asset_ids`, timestamps) with composite index `ix_edit_sessions_user_updated_desc` on `(user_id, updated_at DESC)`.
4. `revisions`: Stores immutable history nodes (`id`, `session_id`, `revision_number`, `parent_revision_id`, `branch_name`, `is_branch_root`, `document` JSONB, `preview_asset_id`, `action_summary`, `created_at`), explicitly declaring `UniqueConstraint("session_id", "revision_number", name="uq_revisions_session_revision_number")` and `ix_revisions_session_branch` without a redundant single-column `session_id` index.
5. `execution_plans`: Stores Agent DAG plans (`id`, `session_id`, `base_revision_id`, `started_revision_id`, `completed_revision_id`, `user_prompt`, `status`, `verify_status`, `verify_round`, `dag_steps` JSONB, `error_message`, `created_at`) with composite index `ix_execution_plans_session_created_id_desc` on `(session_id, created_at DESC, id DESC)`.
6. `tool_runs`: Stores step execution records (`id` matching ARQ `job_id`, `plan_id`, `session_id`, denormalized `user_id`, `tool_name`, `input_params` JSONB, `status`, `progress`, `output_revision_id`, `result_data` JSONB, denormalized `estimated_cost`, `duration_ms`, `provider_source`, `error_message`, timestamps) with partial index `ix_tool_runs_session_active_created` on `(session_id, created_at) WHERE status IN ('queued', 'running')` and composite index `ix_tool_runs_user_created_desc` on `(user_id, created_at DESC)`.
7. `agent_messages`: Stores ordered conversational turns (`id`, `session_id`, `role`, `content`, `plan_id`, `revision_id`, `meta` JSONB, `created_at`) indexed by `(session_id, created_at)`.
8. `batch_jobs` and `batch_job_items`: Declare `ix_batch_jobs_user_created_desc` on `(user_id, created_at DESC)`, partial index `ix_batch_jobs_user_active` on `(user_id) WHERE status IN ('queued', 'running')`, and unique composite index `uq_batch_job_items_job_item_index` on `(batch_job_id, item_index)`.

#### Scenario: Revision version tree traversal
- **WHEN** querying revisions for a session
- **THEN** each revision MUST correctly reference its `parent_revision_id` to enable branching undo/redo history trees, and store the full `LayerDocument` JSONB state.

#### Scenario: Asset blurhash and progressive loading support
- **WHEN** an asset record is created or queried
- **THEN** the `blurhash` field MUST be persisted as a nullable string representing the low-resolution blur placeholder.

#### Scenario: Agent message links to plan and revision
- **WHEN** an `AgentMessage` is persisted for a turn that created a plan or modified the canvas
- **THEN** `plan_id` and `revision_id` MUST reference the corresponding `execution_plans` and `revisions` rows with `ON DELETE SET NULL` semantics.

#### Scenario: Revision ORM constraint matches Alembic schema without drift
- **WHEN** SQLAlchemy metadata for `Revision` is inspected or compared against PostgreSQL 17 after `alembic upgrade head`
- **THEN** `Revision.__table__.constraints` MUST include `uq_revisions_session_revision_number` on `(session_id, revision_number)` and MUST NOT declare a redundant single-column index on `session_id`.

#### Scenario: ToolRun persists denormalized analytics columns
- **WHEN** a `ToolRun` row is inserted or updated for an owned `EditSession` with trace cost, duration, and provider source
- **THEN** `user_id`, `estimated_cost`, `duration_ms`, and `provider_source` MUST be populated on `tool_runs` so analytics queries do not require joining `edit_sessions` or scanning JSONB payloads.

### Requirement: Asynchronous Database Session Lifecycle
The backend SHALL manage database connectivity via SQLAlchemy 2.0 `create_async_engine` using `asyncpg` drivers and provide an async session dependency with automatic transaction commit on success and rollback on exceptions.

#### Scenario: Async session dependency injection
- **WHEN** a FastAPI endpoint or service requests a database session
- **THEN** the engine MUST yield an `AsyncSession`, commit changes upon clean completion, and roll back uncommitted changes if an unhandled exception occurs.

### Requirement: Database Migrations Management
The system SHALL maintain schema versioning via Alembic configured for asynchronous execution, providing migrations that define tables, primary keys, foreign keys with appropriate cascade rules, and indexes on foreign keys and hot query paths. Production index migrations on high-write tables SHALL execute `CREATE INDEX CONCURRENTLY` and `DROP INDEX CONCURRENTLY` inside `op.get_context().autocommit_block()` so index creation and rollback do not hold write locks.

#### Scenario: Running migration upgrades
- **WHEN** `alembic upgrade head` is executed against a PostgreSQL 17 instance
- **THEN** all core tables, constraints, and indexes MUST be created cleanly without schema drift, and migration `0016_scale_indexes_and_tool_run_denorm` MUST backfill `tool_runs` denormalized columns, create all 6 composite/partial index groups via `CREATE INDEX CONCURRENTLY` inside `autocommit_block()`, and drop redundant `ix_revisions_session_id` concurrently.

### Requirement: Revision writes use optimistic concurrency
Every document-mutating revision write, including user session updates, worker completions, and synchronous plan steps, SHALL name the base revision from which it was derived. The system MUST apply the write only when the session's current revision still equals that base. When the base no longer matches, the system MUST NOT modify the session document, MUST NOT create a revision, and MUST report the current revision to the caller. The `revisions` table SHALL enforce uniqueness of `(session_id, revision_number)`.

#### Scenario: Stale writer is rejected
- **WHEN** two writers both derive from revision R0 and the first creates R1
- **THEN** the second write MUST be rejected without creating a revision, and the response MUST identify R1 as the current revision

#### Scenario: Worker completion does not overwrite a newer revision
- **WHEN** a worker task derived from R0 finishes after the session has advanced to R1
- **THEN** the worker MUST leave the session at R1, MUST NOT persist its document snapshot, and MUST report a revision conflict

#### Scenario: Duplicate revision number is rejected
- **WHEN** a revision insert would duplicate an existing revision number within the same session
- **THEN** the database constraint MUST reject the insert and the existing document MUST remain unchanged

#### Scenario: Matching base is accepted
- **WHEN** a writer submits from the session's current revision and the session has not advanced
- **THEN** the system MUST create exactly one new revision and advance the session to it

### Requirement: Database connections are not held across streams or external calls

A request-scoped database session SHALL NOT remain checked out for the lifetime of a streaming response or an external service call. The SSE endpoint MUST query its snapshot with a short-lived session and MUST release it before streaming. Endpoints that call an LLM, a vision provider, or a renderer SHALL commit or close their transaction before the external call and MUST use a fresh transaction for subsequent writes. Synchronous CPU-bound work invoked from an async request or worker SHALL run off the event loop.

#### Scenario: Many idle SSE connections do not exhaust the pool

- **WHEN** more concurrent editor tabs are connected to SSE than the configured pool size
- **THEN** other database-backed requests MUST continue to succeed and MUST NOT wait for SSE streams to end

#### Scenario: Slow LLM planning does not hold a connection

- **WHEN** a plan request spends several seconds in the planning model call
- **THEN** the database connection used to load the session MUST be released before the call

#### Scenario: Export rendering does not block other requests

- **WHEN** a large export is being rendered
- **THEN** the connection pool MUST remain available to other requests while rendering proceeds

#### Scenario: CPU work does not freeze the event loop

- **WHEN** an async request or worker performs image decoding or another CPU-heavy operation
- **THEN** that operation MUST run in a worker thread and heartbeats and other requests MUST continue to be served

### Requirement: Connection pool limits are explicit and observable
The database engine SHALL configure an explicit pool size, maximum overflow, acquire timeout, and connection recycle interval (`pool_recycle=1800`) appropriate for the deployment, and SHALL support split pool sizing between API and Worker roles so background workers do not starve API connections. When the pool is exhausted, requests MUST fail promptly with a stable service-unavailable error rather than waiting indefinitely.

#### Scenario: Pool configuration is explicit
- **WHEN** the application starts or an async engine is constructed via the database engine factory for `"api"` or `"worker"` roles
- **THEN** the engine MUST configure `pool_pre_ping=True`, `pool_recycle=1800`, and role-appropriate `pool_size`, `max_overflow`, and `pool_timeout` values rather than library defaults.

#### Scenario: Exhaustion fails fast
- **WHEN** every pooled connection is busy beyond the acquire timeout
- **THEN** the request MUST fail with a stable service-unavailable error within the configured timeout.

### Requirement: Visibility is the render contract for derived layers

The canvas and the composite exporter SHALL render only layers whose `visible` flag is true. A tool that produces a replacement visual result for an existing layer, such as background removal producing a foreground cutout, SHALL update the derived layer's visibility instead of deleting the source layer: the source layer SHALL be kept in the document with `visible=false` so the user can restore it.

A locked source layer MUST NOT be hidden. When the source layer is locked, the tool MUST fail with `layer.locked` and MUST NOT mutate the document.

#### Scenario: Background removal hides the source base
- **WHEN** `remove_background` succeeds for a visible raster base layer
- **THEN** the document MUST keep the source base layer and set its `visible` to `false`, and the new cutout layer MUST remain visible.

#### Scenario: Hidden base is excluded from export
- **WHEN** a document with a hidden base layer and a visible cutout layer is exported
- **THEN** the exported image MUST contain the cutout over transparency and MUST NOT contain the hidden base image.

#### Scenario: Locked base is rejected
- **WHEN** `remove_background` targets a locked base layer
- **THEN** the task MUST fail with `layer.locked` and MUST NOT change layer visibility or create a cutout layer.

#### Scenario: Base can be restored without a new upload
- **WHEN** the user toggles the hidden base layer back to visible
- **THEN** the document MUST render both the restored base and the cutout using their stored assets.

### Requirement: Reference Layer Role Support
`LayerNode.role` SHALL accept `"reference"` alongside `base`, `subject`, `background`, `object`, and `text`, preserving full round-trip serialization in `LayerDocument` JSONB snapshots.

#### Scenario: Reference layer round-trip
- **WHEN** a `LayerDocument` containing a layer with `role="reference"` is validated and serialized
- **THEN** the `"reference"` role MUST be preserved without validation errors.

### Requirement: PgBouncer Transaction Pooling Compatibility and Timeout Guards
The asynchronous database engine SHALL support PgBouncer Transaction Pooling mode by setting `connect_args={"statement_cache_size": 0, "command_timeout": 15.0, "server_settings": {"statement_timeout": "15000", "lock_timeout": "5000"}}` when PgBouncer mode is enabled, and SHALL apply `command_timeout=15.0`, `statement_timeout="15000"`, and `lock_timeout="5000"` in all modes to prevent runaway queries or lock-wait pileups.

#### Scenario: PgBouncer mode disables asyncpg prepared statement cache
- **WHEN** the engine factory is invoked with PgBouncer mode enabled (via configuration flag or `DB_PGBOUNCER_MODE=true`)
- **THEN** `connect_args` MUST include `statement_cache_size=0`, `command_timeout=15.0`, and `server_settings={"statement_timeout": "15000", "lock_timeout": "5000"}`.

#### Scenario: Statement and lock timeouts bound runaway queries
- **WHEN** a database query exceeds `15000ms` or waits on a row lock beyond `5000ms`
- **THEN** PostgreSQL or `asyncpg` MUST abort the statement promptly instead of holding a pooled connection indefinitely.

### Requirement: 64-Bit Domain-Separated Advisory Transaction Locks
`quota_svc` SHALL guard per-session execution slots and per-user queue quotas using single-argument 64-bit `pg_advisory_xact_lock(bigint)` keys derived via `hashlib.blake2b(namespace + uuid.bytes, digest_size=8)` interpreted as a signed 64-bit integer, with distinct domain prefixes for session locks and user locks to eliminate 32-bit hash collisions at high concurrency.

#### Scenario: Session and user advisory lock keys are 64-bit signed integers with domain separation
- **WHEN** `_session_lock_key(id)` and `_advisory_key(id)` are computed for the same UUID
- **THEN** both MUST return signed 64-bit integers (`-2**63 <= key < 2**63`) that differ due to domain separation, and `ensure_session_execution_slot` MUST invoke single-argument `pg_advisory_xact_lock(key)`.

#### Scenario: Concurrent session submissions serialize without 32-bit prefix collisions
- **WHEN** two distinct sessions share identical leading UUID bytes and submit runs concurrently
- **THEN** their `blake2b` 64-bit lock keys MUST be distinct and MUST NOT falsely serialize against each other.
