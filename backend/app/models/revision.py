"""Revision version chain entity model."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.asset import Asset
    from app.models.session import EditSession


class Revision(Base):
    """Immutable snapshot revision node in the tree-structured undo/redo history."""

    __tablename__ = "revisions"
    __table_args__ = (
        UniqueConstraint(
            "session_id",
            "revision_number",
            name="uq_revisions_session_revision_number",
        ),
        Index("ix_revisions_session_branch", "session_id", "branch_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("edit_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=False,
    )
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("revisions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    branch_name: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
        default="main",
        server_default="main",
    )
    is_branch_root: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )
    document: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    preview_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("assets.id", ondelete="SET NULL"),
        nullable=True,
    )
    action_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )

    session: Mapped[EditSession] = relationship(
        foreign_keys=[session_id], back_populates="revisions"
    )
    parent_revision: Mapped[Revision | None] = relationship(
        remote_side=[id], foreign_keys=[parent_revision_id]
    )
    preview_asset: Mapped[Asset | None] = relationship(foreign_keys=[preview_asset_id])
