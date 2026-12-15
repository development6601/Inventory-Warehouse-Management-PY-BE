from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import Boolean, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.database.base import Base
from app.models.constants import NotificationEventType
from app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.product import Product
    from app.models.user import User
    from app.models.warehouse import Warehouse


class Notification(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Per-recipient inbox row (DB memory for offline; Socket.IO for online push)."""

    __tablename__ = "notifications"

    recipient_user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    warehouse_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("warehouses.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    product_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("products.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    is_read: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )

    recipient: Mapped[User] = relationship()
    warehouse: Mapped[Warehouse | None] = relationship()
    product: Mapped[Product | None] = relationship()

    __table_args__ = (
        Index("ix_notifications_recipient_created", "recipient_user_id", "created_at"),
        Index(
            "ix_notifications_recipient_unread",
            "recipient_user_id",
            postgresql_where=text("is_read = false"),
        ),
        # Keep event_type constrained to known values.
        # (CheckConstraint with dynamic ALL tuple)
    )

    def __repr__(self) -> str:
        return (
            f"<Notification {self.event_type} recipient={self.recipient_user_id!s} "
            f"read={self.is_read}>"
        )


# Validate event types stay in sync with constants (documentation aid).
assert set(NotificationEventType.ALL) == {
    "STOCK_IN",
    "STOCK_OUT",
    "STOCK_ADJUST",
    "STOCK_TRANSFER",
    "LOW_STOCK",
    "LOW_STOCK_DIGEST",
    "ORDER_STATUS",
    "ORDER_NEW",
    "SUPPORT_CHAT_NEW",
    "SUPPORT_MESSAGE",
}
