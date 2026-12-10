"""Add tool run start time for interruption recovery.

Revision ID: 0006_tool_run_started_at
Revises: 0005_plan_nullable_base_revision
Create Date: 2026-11-08
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0006_tool_run_started_at"
down_revision: str | None = "0005_plan_nullable_base_revision"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Give existing running tasks a fresh recovery window."""
    op.add_column(
        "tool_runs", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.execute(
        "UPDATE tool_runs SET started_at = statement_timestamp() "
        "WHERE status = 'running' AND started_at IS NULL"
    )


def downgrade() -> None:
    """Remove the start time."""
    op.drop_column("tool_runs", "started_at")
