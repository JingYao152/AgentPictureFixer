"""Store a stable error code and params for failed tool runs.

Revision ID: 0004_tool_run_error_code
Revises: 0003_auth_sso_and_verification
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0004_tool_run_error_code"
down_revision: str | None = "0003_auth_sso_and_verification"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Add nullable error code and params columns."""
    op.add_column(
        "tool_runs", sa.Column("error_code", sa.String(length=64), nullable=True)
    )
    op.add_column("tool_runs", sa.Column("error_params", JSONB, nullable=True))


def downgrade() -> None:
    """Remove the error code and params columns."""
    op.drop_column("tool_runs", "error_params")
    op.drop_column("tool_runs", "error_code")
