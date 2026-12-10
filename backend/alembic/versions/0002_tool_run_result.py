"""Persist asynchronous tool results.

Revision ID: 0002_tool_run_result
Revises: 0001_initial_core_models
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0002_tool_run_result"
down_revision: str | None = "0001_initial_core_models"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Add the result data column."""
    op.add_column("tool_runs", sa.Column("result_data", JSONB, nullable=True))


def downgrade() -> None:
    """Remove the result data column."""
    op.drop_column("tool_runs", "result_data")
