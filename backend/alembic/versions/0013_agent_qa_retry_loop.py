"""Add VLM QA self-check and bounded auto-retry columns to execution_plans.

Revision ID: 0013_agent_qa_retry_loop
Revises: 0012_user_marketing_templates
Create Date: 2026-11-30
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0013_agent_qa_retry_loop"
down_revision: str | None = "0012_user_marketing_templates"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Add qa_enabled, qa_retry_count, and qa_report columns to execution_plans."""
    op.add_column(
        "execution_plans",
        sa.Column(
            "qa_enabled",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
        ),
    )
    op.add_column(
        "execution_plans",
        sa.Column(
            "qa_retry_count",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )
    op.add_column(
        "execution_plans",
        sa.Column(
            "qa_report",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )


def downgrade() -> None:
    """Drop qa_report, qa_retry_count, and qa_enabled from execution_plans."""
    op.drop_column("execution_plans", "qa_report")
    op.drop_column("execution_plans", "qa_retry_count")
    op.drop_column("execution_plans", "qa_enabled")
