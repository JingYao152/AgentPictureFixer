"""Per-user BYOK provider configuration entity model."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
import uuid

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class UserProviderConfig(Base):
    """Encrypted provider credentials and profile selected by one user.

    ``encrypted_credentials`` maps provider names to Fernet ciphertexts;
    ``model_overrides`` stores non-secret model identifiers in plain JSON.
    """

    __tablename__ = "user_provider_configs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        index=True,
        nullable=False,
    )
    profile: Mapped[str] = mapped_column(String(20), default="custom", nullable=False)
    encrypted_credentials: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=lambda: dict[str, Any](), nullable=False
    )
    model_overrides: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=lambda: dict[str, Any](), nullable=False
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
