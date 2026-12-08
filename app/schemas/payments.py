from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class PaymentRefundResponse(BaseModel):
    id: UUID
    payment_id: UUID
    amount: Decimal
    reason: str | None = None
    stripe_refund_id: str | None = None
    status: str
    created_at: datetime


class PaymentResponse(BaseModel):
    id: UUID
    order_id: UUID
    order_number: str
    customer_id: UUID
    status: str
    amount: Decimal
    currency: str
    provider: str
    stripe_checkout_session_id: str | None = None
    stripe_payment_intent_id: str | None = None
    stripe_charge_id: str | None = None
    failure_code: str | None = None
    failure_message: str | None = None
    paid_at: datetime | None = None
    needs_refund: bool = False
    refund_status: str = "NONE"
    refunded_amount: Decimal
    refundable_amount: Decimal
    refunds: list[PaymentRefundResponse]
    created_at: datetime
    updated_at: datetime


class RefundCreateRequest(BaseModel):
    amount: Decimal | None = Field(
        default=None,
        gt=0,
        max_digits=14,
        decimal_places=2,
        description="INR rupees. Omit for a full refund of the remaining amount.",
    )
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class RefundCreateResponse(BaseModel):
    refund: PaymentRefundResponse
    payment: PaymentResponse
    message: str


class StripeWebhookResponse(BaseModel):
    received: bool = True
    duplicate: bool = False
    event_type: str | None = None
    message: str | None = None
