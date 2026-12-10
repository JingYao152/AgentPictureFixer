## MODIFIED Requirements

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

### Requirement: Database Migrations Management
The system SHALL maintain schema versioning via Alembic configured for asynchronous execution, providing migrations that define tables, primary keys, foreign keys with appropriate cascade rules, and indexes on foreign keys and hot query paths. Production index migrations on high-write tables SHALL execute `CREATE INDEX CONCURRENTLY` and `DROP INDEX CONCURRENTLY` inside `op.get_context().autocommit_block()` so index creation and rollback do not hold write locks.

#### Scenario: Running migration upgrades
- **WHEN** `alembic upgrade head` is executed against a PostgreSQL 17 instance
- **THEN** all core tables, constraints, and indexes MUST be created cleanly without schema drift, and migration `0016_scale_indexes_and_tool_run_denorm` MUST backfill `tool_runs` denormalized columns, create all 6 composite/partial index groups via `CREATE INDEX CONCURRENTLY` inside `autocommit_block()`, and drop redundant `ix_revisions_session_id` concurrently.

### Requirement: Connection pool limits are explicit and observable
The database engine SHALL configure an explicit pool size, maximum overflow, acquire timeout, and connection recycle interval (`pool_recycle=1800`) appropriate for the deployment, and SHALL support split pool sizing between API and Worker roles so background workers do not starve API connections. When the pool is exhausted, requests MUST fail promptly with a stable service-unavailable error rather than waiting indefinitely.

#### Scenario: Pool configuration is explicit
- **WHEN** the application starts or an async engine is constructed via the database engine factory for `"api"` or `"worker"` roles
- **THEN** the engine MUST configure `pool_pre_ping=True`, `pool_recycle=1800`, and role-appropriate `pool_size`, `max_overflow`, and `pool_timeout` values rather than library defaults.

#### Scenario: Exhaustion fails fast
- **WHEN** every pooled connection is busy beyond the acquire timeout
- **THEN** the request MUST fail with a stable service-unavailable error within the configured timeout.

## ADDED Requirements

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
