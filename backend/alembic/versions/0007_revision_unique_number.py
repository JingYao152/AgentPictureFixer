"""Enforce unique revision numbers per session.

Revision ID: 0007_revision_unique_number
Revises: 0006_tool_run_started_at
Create Date: 2026-11-10
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0007_revision_unique_number"
down_revision: str | None = "0006_tool_run_started_at"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Abort on duplicate revision numbers, then add the unique constraint.

    Raises:
        RuntimeError: Duplicate revision numbers exist for a session.
    """
    bind = op.get_bind()
    duplicates = bind.execute(
        sa.text(
            "SELECT session_id, revision_number, count(*) AS duplicate_count "
            "FROM revisions "
            "GROUP BY session_id, revision_number "
            "HAVING count(*) > 1 "
            "ORDER BY session_id, revision_number"
        )
    ).fetchall()
    if duplicates:
        report = ", ".join(
            f"session={row.session_id} revision={row.revision_number} "
            f"count={row.duplicate_count}"
            for row in duplicates
        )
        raise RuntimeError(
            "Cannot add unique revision constraint; duplicate rows exist: " + report
        )

    op.create_unique_constraint(
        "uq_revisions_session_revision_number",
        "revisions",
        ["session_id", "revision_number"],
    )


def downgrade() -> None:
    """Remove the revision uniqueness constraint."""
    op.drop_constraint(
        "uq_revisions_session_revision_number",
        "revisions",
        type_="unique",
    )
