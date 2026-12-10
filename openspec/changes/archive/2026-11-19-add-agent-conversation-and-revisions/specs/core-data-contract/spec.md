## MODIFIED Requirements

### Requirement: Core Relational Database Entities
The system SHALL provide SQLAlchemy 2.0 ORM models using `Mapped[...]` type annotations for 7 core PostgreSQL 17 tables: `users`, `assets`, `edit_sessions`, `revisions`, `execution_plans`, `tool_runs`, and `agent_messages`.
1. `users`: Stores user credentials (`id`, `email`, `password_hash`, `created_at`).
2. `assets`: Stores file metadata (`id`, `user_id`, `storage_key`, `mime_type`, `width`, `height`, `file_size`, `has_alpha`, `blurhash`, `created_at`).
3. `edit_sessions`: Stores session root state (`id`, `user_id`, `title`, `source_asset_id`, `current_revision_id`, `candidate_asset_ids`, timestamps).
4. `revisions`: Stores immutable history nodes (`id`, `session_id`, `revision_number`, `parent_revision_id`, `document` JSONB, `preview_asset_id`, `action_summary`, `created_at`).
5. `execution_plans`: Stores Agent DAG plans (`id`, `session_id`, `base_revision_id`, `started_revision_id`, `completed_revision_id`, `user_prompt`, `status`, `verify_status`, `verify_round`, `dag_steps` JSONB, `error_message`, `created_at`).
6. `tool_runs`: Stores step execution records (`id` matching ARQ `job_id`, `plan_id`, `session_id`, `tool_name`, `input_params` JSONB, `status`, `progress`, `output_revision_id`, `error_message`, timestamps).
7. `agent_messages`: Stores ordered conversational turns (`id`, `session_id`, `role`, `content`, `plan_id`, `revision_id`, `meta` JSONB, `created_at`) indexed by `(session_id, created_at)`.

#### Scenario: Revision version tree traversal
- **WHEN** querying revisions for a session
- **THEN** each revision MUST correctly reference its `parent_revision_id` to enable branching undo/redo history trees, and store the full `LayerDocument` JSONB state.

#### Scenario: Asset blurhash and progressive loading support
- **WHEN** an asset record is created or queried
- **THEN** the `blurhash` field MUST be persisted as a nullable string representing the low-resolution blur placeholder.

#### Scenario: Agent message links to plan and revision
- **WHEN** an `AgentMessage` is persisted for a turn that created a plan or modified the canvas
- **THEN** `plan_id` and `revision_id` MUST reference the corresponding `execution_plans` and `revisions` rows with `ON DELETE SET NULL` semantics.
