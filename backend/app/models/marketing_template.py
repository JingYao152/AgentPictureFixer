"""User-authored custom marketing scene template ORM model."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
import uuid

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class UserMarketingTemplate(Base):
    """Persistent user-authored marketing template reusable across editor and batch."""

    __tablename__ = "user_marketing_templates"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    aspect_ratio: Mapped[str] = mapped_column(String(16), nullable=False)
    prompt_template: Mapped[str] = mapped_column(Text, nullable=False)
    default_subject: Mapped[str] = mapped_column(
        String(200), default="", nullable=False
    )
    batch_steps: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, nullable=False
    )
    default_text_layers: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, nullable=False
    )
    accent_gradient: Mapped[str] = mapped_column(
        String(200),
        default="linear-gradient(135deg, #0ea5e9 0%, #1e293b 100%)",
        nullable=False,
    )
    brand_kit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("brand_kits.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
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
