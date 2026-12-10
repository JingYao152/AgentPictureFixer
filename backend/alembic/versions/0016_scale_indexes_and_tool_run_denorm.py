"""Add scale composite/partial indexes and denormalized tool_runs analytics columns.

Revision ID: 0016_scale_indexes_and_tool_run_denorm
Revises: 0015_brand_kit_and_batch_logo
Create Date: 2026-12-09
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0016_scale_indexes_and_tool_run_denorm"
down_revision: str | None = "0015_brand_kit_and_batch_logo"
branch_labels: str | None = None
depends_on: str | None = None

_CONCURRENT_CREATE_INDEX_STATEMENTS: tuple[str, ...] = (
    (
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
        "ix_edit_sessions_user_updated_desc "
        "ON edit_sessions (user_id, updated_at DESC)"
    ),
    (
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
        "ix_tool_runs_session_active_created "
        "ON tool_runs (session_id, created_at) "
        "WHERE status IN ('queued', 'running')"
    ),
    (
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
        "ix_tool_runs_user_created_desc "
        "ON tool_runs (user_id, created_at DESC)"
    ),
    (
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
        "ix_execution_plans_session_created_id_desc "
        "ON execution_plans (session_id, created_at DESC, id DESC)"
    ),
    (
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
        "ix_batch_jobs_user_created_desc "
        "ON batch_jobs (user_id, created_at DESC)"
    ),
    (
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
        "ix_batch_jobs_user_active "
        "ON batch_jobs (user_id) "
        "WHERE status IN ('queued', 'running')"
    ),
    (
        "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS "
        "uq_batch_job_items_job_item_index "
        "ON batch_job_items (batch_job_id, item_index)"
    ),
)

_CONCURRENT_DROP_INDEX_STATEMENTS: tuple[str, ...] = (
    "DROP INDEX CONCURRENTLY IF EXISTS uq_batch_job_items_job_item_index",
    "DROP INDEX CONCURRENTLY IF EXISTS ix_batch_jobs_user_active",
    "DROP INDEX CONCURRENTLY IF EXISTS ix_batch_jobs_user_created_desc",
    "DROP INDEX CONCURRENTLY IF EXISTS ix_execution_plans_session_created_id_desc",
    "DROP INDEX CONCURRENTLY IF EXISTS ix_tool_runs_user_created_desc",
    "DROP INDEX CONCURRENTLY IF EXISTS ix_tool_runs_session_active_created",
    "DROP INDEX CONCURRENTLY IF EXISTS ix_edit_sessions_user_updated_desc",
)

_BACKFILL_TOOL_RUNS_SQL = """
UPDATE tool_runs AS tr
SET
    user_id = COALESCE(tr.user_id, es.user_id),
    estimated_cost = GREATEST(
        0.0,
        CASE
            WHEN COALESCE(tr.result_data->'trace'->>'cost', tr.result_data->>'cost')
                ~ '^[0-9]+(\\.[0-9]+)?$'
            THEN COALESCE(
                tr.result_data->'trace'->>'cost',
                tr.result_data->>'cost'
            )::double precision
            ELSE COALESCE(tr.estimated_cost, 0.0)
        END
    ),
    duration_ms = COALESCE(
        tr.duration_ms,
        CASE
            WHEN (tr.result_data->'trace'->>'duration_ms') ~ '^[0-9]+$'
            THEN GREATEST(0, (tr.result_data->'trace'->>'duration_ms')::integer)
            WHEN tr.started_at IS NOT NULL AND tr.finished_at IS NOT NULL
            THEN GREATEST(
                0,
                FLOOR(
                    EXTRACT(EPOCH FROM (tr.finished_at - tr.started_at)) * 1000
                )::integer
            )
            ELSE NULL
        END
    ),
    provider_source = COALESCE(
        NULLIF(TRIM(tr.provider_source), ''),
        LEFT(
            NULLIF(
                TRIM(
                    COALESCE(
                        tr.result_data->'trace'->>'source',
                        tr.result_data->>'source',
                        ''
                    )
                ),
                ''
            ),
            64
        )
    )
FROM edit_sessions AS es
WHERE tr.session_id = es.id
"""

_CREATE_SYNC_TRIGGER_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION sync_tool_runs_denorm()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    raw_cost text;
    raw_duration text;
    raw_source text;
BEGIN
    IF NEW.user_id IS NULL THEN
        SELECT es.user_id INTO NEW.user_id
        FROM edit_sessions AS es
        WHERE es.id = NEW.session_id;
    END IF;

    IF NEW.result_data IS NOT NULL THEN
        raw_cost := COALESCE(
            NEW.result_data->'trace'->>'cost',
            NEW.result_data->>'cost'
        );
        IF (NEW.estimated_cost IS NULL OR NEW.estimated_cost = 0)
            AND raw_cost ~ '^[0-9]+(\\.[0-9]+)?$'
        THEN
            NEW.estimated_cost := GREATEST(0.0, raw_cost::double precision);
        END IF;

        raw_duration := NEW.result_data->'trace'->>'duration_ms';
        IF NEW.duration_ms IS NULL AND raw_duration ~ '^[0-9]+$' THEN
            NEW.duration_ms := GREATEST(0, raw_duration::integer);
        END IF;

        raw_source := NULLIF(
            TRIM(
                COALESCE(
                    NEW.result_data->'trace'->>'source',
                    NEW.result_data->>'source',
                    ''
                )
            ),
            ''
        );
        IF (NEW.provider_source IS NULL OR TRIM(NEW.provider_source) = '')
            AND raw_source IS NOT NULL
        THEN
            NEW.provider_source := LEFT(raw_source, 64);
        END IF;
    END IF;

    IF NEW.duration_ms IS NULL
        AND NEW.started_at IS NOT NULL
        AND NEW.finished_at IS NOT NULL
    THEN
        NEW.duration_ms := GREATEST(
            0,
            FLOOR(
                EXTRACT(EPOCH FROM (NEW.finished_at - NEW.started_at)) * 1000
            )::integer
        );
    END IF;

    IF NEW.estimated_cost IS NULL THEN
        NEW.estimated_cost := 0.0;
    END IF;

    RETURN NEW;
END;
$$
"""


def upgrade() -> None:
    """Add denormalized tool_runs columns, backfill, and build indexes concurrently."""
    op.add_column(
        "tool_runs",
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.add_column(
        "tool_runs",
        sa.Column(
            "estimated_cost",
            sa.Float(),
            server_default="0",
            nullable=False,
        ),
    )
    op.add_column(
        "tool_runs",
        sa.Column("duration_ms", sa.Integer(), nullable=True),
    )
    op.add_column(
        "tool_runs",
        sa.Column("provider_source", sa.String(length=64), nullable=True),
    )

    op.execute(sa.text(_BACKFILL_TOOL_RUNS_SQL))
    op.execute(sa.text(_CREATE_SYNC_TRIGGER_FUNCTION_SQL))
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_tool_runs_sync_denorm ON tool_runs"))
    op.execute(
        sa.text(
            "CREATE TRIGGER trg_tool_runs_sync_denorm "
            "BEFORE INSERT OR UPDATE ON tool_runs "
            "FOR EACH ROW EXECUTE FUNCTION sync_tool_runs_denorm()"
        )
    )

    with op.get_context().autocommit_block():
        for statement in _CONCURRENT_CREATE_INDEX_STATEMENTS:
            op.execute(sa.text(statement))
        op.execute(sa.text("DROP INDEX CONCURRENTLY IF EXISTS ix_revisions_session_id"))


def downgrade() -> None:
    """Drop concurrent indexes, restore ix_revisions_session_id, and drop columns."""
    with op.get_context().autocommit_block():
        for statement in _CONCURRENT_DROP_INDEX_STATEMENTS:
            op.execute(sa.text(statement))
        op.execute(
            sa.text(
                "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_revisions_session_id "
                "ON revisions (session_id)"
            )
        )

    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_tool_runs_sync_denorm ON tool_runs"))
    op.execute(sa.text("DROP FUNCTION IF EXISTS sync_tool_runs_denorm()"))

    op.drop_column("tool_runs", "provider_source")
    op.drop_column("tool_runs", "duration_ms")
    op.drop_column("tool_runs", "estimated_cost")
    op.drop_column("tool_runs", "user_id")
