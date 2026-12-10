## Purpose

Defines the non-destructive multi-layer canvas document contract (`LayerDocument`), the relational entity models in PostgreSQL 17, and asynchronous database persistence management for the AI Photo Studio.

## ADDED Requirements

### Requirement: Non-Destructive Multi-Layer Document Schema
The system SHALL provide a validated Pydantic schema hierarchy for `LayerDocument` specifying canvas width and height, active layer identifier, and an ordered array of `LayerNode` elements. Each `LayerNode` SHALL declare layer kind (`raster` or `text`), transform parameters (`x`, `y`, `scale_x`, `scale_y`, `rotation`, `flip_x`, `flip_y`, `crop`), and 11 bounded color adjustments (`exposure`, `contrast`, `highlights`, `shadows`, `temperature`, `tint`, `saturation`, `vibrance`, `clarity`, `vignette` within [-1.0, 1.0], and `sharpen` within [0.0, 1.0]).

#### Scenario: Valid LayerDocument validation and serialization
- **WHEN** a valid JSON object matching the LayerDocument schema is validated
- **THEN** the system MUST instantiate a strongly typed `LayerDocument` and serialize it back to identical JSON structure without data loss.

#### Scenario: Out-of-bounds parameter rejection
- **WHEN** a `ColorAdjustments` parameter exceeds the specified range (such as `exposure > 1.0` or `sharpen < 0.0`) or canvas dimensions are non-positive
- **THEN** the system MUST raise a validation error and reject the document state.

### Requirement: Core Relational Database Entities
The system SHALL provide SQLAlchemy 2.0 ORM models using `Mapped[...]` type annotations for 6 core PostgreSQL 17 tables: `users`, `assets`, `edit_sessions`, `revisions`, `execution_plans`, and `tool_runs`.
1. `users`: Stores user credentials (`id`, `email`, `password_hash`, `created_at`).
2. `assets`: Stores file metadata (`id`, `user_id`, `storage_key`, `mime_type`, `width`, `height`, `file_size`, `has_alpha`, `blurhash`, `created_at`).
3. `edit_sessions`: Stores session root state (`id`, `user_id`, `title`, `source_asset_id`, `current_revision_id`, `candidate_asset_ids`, timestamps).
4. `revisions`: Stores immutable history nodes (`id`, `session_id`, `revision_number`, `parent_revision_id`, `document` JSONB, `preview_asset_id`, `action_summary`, `created_at`).
5. `execution_plans`: Stores Agent DAG plans (`id`, `session_id`, `base_revision_id`, `user_prompt`, `status`, `dag_steps` JSONB, `created_at`).
6. `tool_runs`: Stores step execution records (`id` matching ARQ `job_id`, `plan_id`, `session_id`, `tool_name`, `input_params` JSONB, `status`, `progress`, `output_revision_id`, `error_message`, timestamps).

#### Scenario: Revision version tree traversal
- **WHEN** querying revisions for a session
- **THEN** each revision MUST correctly reference its `parent_revision_id` to enable branching undo/redo history trees, and store the full `LayerDocument` JSONB state.

#### Scenario: Asset blurhash and progressive loading support
- **WHEN** an asset record is created or queried
- **THEN** the `blurhash` field MUST be persisted as a nullable string representing the low-resolution blur placeholder.

### Requirement: Asynchronous Database Session Lifecycle
The backend SHALL manage database connectivity via SQLAlchemy 2.0 `create_async_engine` using `asyncpg` drivers and provide an async session dependency with automatic transaction commit on success and rollback on exceptions.

#### Scenario: Async session dependency injection
- **WHEN** a FastAPI endpoint or service requests a database session
- **THEN** the engine MUST yield an `AsyncSession`, commit changes upon clean completion, and roll back uncommitted changes if an unhandled exception occurs.

### Requirement: Database Migrations Management
The system SHALL maintain schema versioning via Alembic configured for asynchronous execution, providing migrations that define tables, primary keys, foreign keys with appropriate cascade rules, and indexes on foreign keys and revision numbers.

#### Scenario: Running migration upgrades
- **WHEN** `alembic upgrade head` is executed against a PostgreSQL 17 instance
- **THEN** all 6 tables and their associated constraints and indexes MUST be created cleanly without schema drift.
