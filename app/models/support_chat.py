"""Customer ↔ warehouse support chat (one thread per customer × warehouse)."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.database.base import Base
from app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.customer import Customer
    from app.models.user import User
    from app.models.warehouse import Warehouse


class SupportChat(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Individual support thread: one customer talking to one warehouse."""

    __tablename__ = "support_chats"

    customer_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("customers.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    warehouse_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("warehouses.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    # Bumped on each new message so warehouse inbox can sort by recent activity.
    last_message_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )

    customer: Mapped[Customer] = relationship(foreign_keys=[customer_id])
    warehouse: Mapped[Warehouse] = relationship(foreign_keys=[warehouse_id])
    messages: Mapped[list[SupportMessage]] = relationship(
        back_populates="chat",
        cascade="all, delete-orphan",
        order_by="SupportMessage.created_at",
    )

    __table_args__ = (
        UniqueConstraint(
            "customer_id",
            "warehouse_id",
            name="uq_support_chats_customer_warehouse",
        ),
    )

    def __repr__(self) -> str:
        return f"<SupportChat id={self.id!s} warehouse_id={self.warehouse_id!s}>"


class SupportMessage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Single chat message; history is the source of truth for reload."""

    __tablename__ = "support_messages"

    chat_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("support_chats.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sender_user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)

    chat: Mapped[SupportChat] = relationship(back_populates="messages")
    sender: Mapped[User] = relationship(foreign_keys=[sender_user_id])

    __table_args__ = (
        Index("ix_support_messages_chat_created", "chat_id", "created_at"),
    )

    def __repr__(self) -> str:
        return f"<SupportMessage id={self.id!s} chat_id={self.chat_id!s}>"
