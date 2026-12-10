"""Add brand_kits table and brand_kit_id / apply_brand_logo bindings.

Revision ID: 0015_brand_kit_and_batch_logo
Revises: 0014_version_tree_branching
Create Date: 2026-11-30
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0015_brand_kit_and_batch_logo"
down_revision: str | None = "0014_version_tree_branching"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Create brand_kits and link it to user_marketing_templates and batch_jobs."""
    op.create_table(
        "brand_kits",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "description",
            sa.String(length=400),
            server_default="",
            nullable=False,
        ),
        sa.Column(
            "logo_asset_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("assets.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "palette",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "primary_font",
            sa.String(length=100),
            server_default="Inter",
            nullable=False,
        ),
        sa.Column(
            "style_prompt",
            sa.Text(),
            server_default="",
            nullable=False,
        ),
        sa.Column(
            "reference_asset_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_brand_kits_user_id", "brand_kits", ["user_id"], unique=False)

    op.add_column(
        "user_marketing_templates",
        sa.Column(
            "brand_kit_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("brand_kits.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_user_marketing_templates_brand_kit_id",
        "user_marketing_templates",
        ["brand_kit_id"],
        unique=False,
    )

    op.add_column(
        "batch_jobs",
        sa.Column(
            "brand_kit_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("brand_kits.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "batch_jobs",
        sa.Column(
            "apply_brand_logo",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_batch_jobs_brand_kit_id",
        "batch_jobs",
        ["brand_kit_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop brand_kit bindings and brand_kits table."""
    op.drop_index("ix_batch_jobs_brand_kit_id", table_name="batch_jobs")
    op.drop_column("batch_jobs", "apply_brand_logo")
    op.drop_column("batch_jobs", "brand_kit_id")

    op.drop_index(
        "ix_user_marketing_templates_brand_kit_id",
        table_name="user_marketing_templates",
    )
    op.drop_column("user_marketing_templates", "brand_kit_id")

    op.drop_index("ix_brand_kits_user_id", table_name="brand_kits")
    op.drop_table("brand_kits")
