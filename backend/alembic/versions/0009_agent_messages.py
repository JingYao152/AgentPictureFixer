"""Add agent_messages table and execution_plans verification tracking columns.

Revision ID: 0009_agent_messages
Revises: 0008_plan_error_message
Create Date: 2026-11-19
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0009_agent_messages"
down_revision: str | None = "0008_plan_error_message"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Create agent_messages table and add verification columns to execution_plans."""
    op.create_table(
        "agent_messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("edit_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "plan_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("execution_plans.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("revisions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "meta",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_agent_messages_session_created",
        "agent_messages",
        ["session_id", "created_at"],
        unique=False,
    )

    op.add_column(
        "execution_plans",
        sa.Column(
            "started_revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("revisions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "execution_plans",
        sa.Column(
            "completed_revision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("revisions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "execution_plans",
        sa.Column(
            "verify_status",
            sa.String(length=32),
            server_default="none",
            nullable=False,
        ),
    )
    op.add_column(
        "execution_plans",
        sa.Column(
            "verify_round",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Drop verification columns from execution_plans and drop agent_messages."""
    op.drop_column("execution_plans", "verify_round")
    op.drop_column("execution_plans", "verify_status")
    op.drop_column("execution_plans", "completed_revision_id")
    op.drop_column("execution_plans", "started_revision_id")
    op.drop_index("ix_agent_messages_session_created", table_name="agent_messages")
    op.drop_table("agent_messages")
