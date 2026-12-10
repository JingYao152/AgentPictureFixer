"""Make execution plan base revision optional.

Revision ID: 0005_plan_nullable_base_revision
Revises: 0004_tool_run_error_code
Create Date: 2026-11-08
"""

from __future__ import annotations

from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision: str = "0005_plan_nullable_base_revision"
down_revision: str | None = "0004_tool_run_error_code"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Allow plans to be proposed before the session has a revision."""
    op.alter_column(
        "execution_plans",
        "base_revision_id",
        existing_type=UUID(as_uuid=True),
        nullable=True,
    )


def downgrade() -> None:
    """Restore the non-null constraint (requires no null rows)."""
    op.alter_column(
        "execution_plans",
        "base_revision_id",
        existing_type=UUID(as_uuid=True),
        nullable=False,
    )
