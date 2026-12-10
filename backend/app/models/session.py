"""Edit session entity model."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING
import uuid

from sqlalchemy import DateTime, ForeignKey, Index, String, desc
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.agent_message import AgentMessage
    from app.models.asset import Asset
    from app.models.plan import ExecutionPlan
    from app.models.revision import Revision
    from app.models.tool_run import ToolRun
    from app.models.user import User


class EditSession(Base):
    """Core image editing session managing canvas lifecycle and candidate pool."""

    __tablename__ = "edit_sessions"
    __table_args__ = (
        Index("ix_edit_sessions_user_updated_desc", "user_id", desc("updated_at")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(
        String(255), default="Untitled Studio Session", nullable=False
    )
    source_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("assets.id", ondelete="SET NULL"),
        nullable=True,
    )
    current_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "revisions.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_edit_sessions_current_revision_id",
        ),
        nullable=True,
    )
    candidate_asset_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)),
        default=lambda: list[uuid.UUID](),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )

    user: Mapped[User] = relationship(back_populates="sessions")
    source_asset: Mapped[Asset | None] = relationship(foreign_keys=[source_asset_id])
    current_revision: Mapped[Revision | None] = relationship(
        foreign_keys=[current_revision_id], post_update=True
    )
    revisions: Mapped[list[Revision]] = relationship(
        foreign_keys="Revision.session_id",
        back_populates="session",
        cascade="all, delete-orphan",
    )
    plans: Mapped[list[ExecutionPlan]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    tool_runs: Mapped[list[ToolRun]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    messages: Mapped[list[AgentMessage]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
