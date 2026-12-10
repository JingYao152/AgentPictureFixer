"""Persist plan failure reasons across refreshes.

Revision ID: 0008_plan_error_message
Revises: 0007_revision_unique_number
Create Date: 2026-11-10
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0008_plan_error_message"
down_revision: str | None = "0007_revision_unique_number"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Add the plan error message column."""
    op.add_column(
        "execution_plans",
        sa.Column("error_message", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    """Remove the plan error message column."""
    op.drop_column("execution_plans", "error_message")
