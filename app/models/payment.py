from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.database.base import Base
from app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.customer import Customer
    from app.models.order import Order


class Payment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "payments"

    order_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("orders.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    customer_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="stripe")
    stripe_checkout_session_id: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )
    stripe_payment_intent_id: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )
    stripe_charge_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    failure_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    failure_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    needs_refund: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )
    refund_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="NONE",
        server_default="NONE",
    )

    order: Mapped[Order] = relationship(foreign_keys=[order_id])
    customer: Mapped[Customer] = relationship(foreign_keys=[customer_id])
    refunds: Mapped[list[PaymentRefund]] = relationship(
        back_populates="payment",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        CheckConstraint("amount >= 0", name="ck_payments_amount_non_negative"),
        # At most one SUCCEEDED payment per order.
        Index(
            "uq_payments_order_succeeded",
            "order_id",
            unique=True,
            postgresql_where=text("status = 'SUCCEEDED'"),
        ),
    )

    def __repr__(self) -> str:
        return f"<Payment id={self.id!s} status={self.status!r}>"


class PaymentRefund(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "payment_refunds"

    payment_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("payments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    stripe_refund_id: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        unique=True,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)

    payment: Mapped[Payment] = relationship(back_populates="refunds")

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_payment_refunds_amount_positive"),
    )

    def __repr__(self) -> str:
        return f"<PaymentRefund id={self.id!s} status={self.status!r}>"


class StripeWebhookEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Every Stripe webhook delivery we accept.

    Why this table exists (not for “showing history to the shopper”):
    - Stripe often sends the *same* event more than once (retries / network).
    - UNIQUE(stripe_event_id) makes processing idempotent: second delivery is a no-op.
    - Lets us audit which events we handled and when (ops / debugging).
    Shopper-facing money history lives in `payments` / `payment_refunds`.
    """

    __tablename__ = "stripe_webhook_events"

    # Stripe's event id, e.g. evt_... — must be unique so replays do not double-pay.
    stripe_event_id: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        unique=True,
    )
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    # Small JSON snapshot for debugging (not the full Stripe payload dump).
    payload_summary: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # Set when our handler finished successfully; NULL means retry can re-process.
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    processing_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    lease_owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    def __repr__(self) -> str:
        return f"<StripeWebhookEvent event_id={self.stripe_event_id!r}>"
