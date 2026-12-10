"""Add user_marketing_templates table for custom reusable marketing presets.

Revision ID: 0012_user_marketing_templates
Revises: 0011_batch_jobs
Create Date: 2026-11-30
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0012_user_marketing_templates"
down_revision: str | None = "0011_batch_jobs"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Create user_marketing_templates table."""
    op.create_table(
        "user_marketing_templates",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "description", sa.String(length=400), server_default="", nullable=False
        ),
        sa.Column("category", sa.String(length=40), nullable=False),
        sa.Column("aspect_ratio", sa.String(length=16), nullable=False),
        sa.Column("prompt_template", sa.Text(), nullable=False),
        sa.Column(
            "default_subject", sa.String(length=200), server_default="", nullable=False
        ),
        sa.Column(
            "batch_steps",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "default_text_layers",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "accent_gradient",
            sa.String(length=200),
            server_default="linear-gradient(135deg, #0ea5e9 0%, #1e293b 100%)",
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_user_marketing_templates_user_id",
        "user_marketing_templates",
        ["user_id"],
    )
    op.create_index(
        "ix_user_marketing_templates_category",
        "user_marketing_templates",
        ["category"],
    )


def downgrade() -> None:
    """Drop user_marketing_templates table."""
    op.drop_index(
        "ix_user_marketing_templates_category",
        table_name="user_marketing_templates",
    )
    op.drop_index(
        "ix_user_marketing_templates_user_id",
        table_name="user_marketing_templates",
    )
    op.drop_table("user_marketing_templates")
