"""Add branch_name, is_branch_root, and session-branch index to revisions.

Revision ID: 0014_version_tree_branching
Revises: 0013_agent_qa_retry_loop
Create Date: 2026-11-30
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0014_version_tree_branching"
down_revision: str | None = "0013_agent_qa_retry_loop"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Add version tree branching columns and composite index to revisions."""
    op.add_column(
        "revisions",
        sa.Column(
            "branch_name",
            sa.String(length=80),
            server_default="main",
            nullable=False,
        ),
    )
    op.add_column(
        "revisions",
        sa.Column(
            "is_branch_root",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_revisions_session_branch",
        "revisions",
        ["session_id", "branch_name"],
        unique=False,
    )


def downgrade() -> None:
    """Drop version tree branching index and columns from revisions."""
    op.drop_index("ix_revisions_session_branch", table_name="revisions")
    op.drop_column("revisions", "is_branch_root")
    op.drop_column("revisions", "branch_name")
