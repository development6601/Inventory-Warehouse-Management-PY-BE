from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class OrderItemResponse(BaseModel):
    id: UUID
    product_id: UUID
    product_name: str
    sku: str
    unit_price: Decimal
    qty: Decimal
    line_total: Decimal


class OrderPaymentSummary(BaseModel):
    id: UUID
    status: str
    amount: Decimal
    currency: str
    paid_at: datetime | None = None


class OrderResponse(BaseModel):
    id: UUID
    order_number: str
    customer_id: UUID
    customer_name: str | None = None
    warehouse_id: UUID
    warehouse_code: str
    warehouse_name: str
    status: str
    currency: str
    subtotal: Decimal
    total: Decimal
    cancel_reason: str | None = None
    refund_reason: str | None = None
    paid_at: datetime | None = None
    cancelled_at: datetime | None = None
    prepared_at: datetime | None = None
    dispatched_at: datetime | None = None
    delivered_at: datetime | None = None
    # Internal fulfilment info — only returned to staff with order.view_any.
    stock_deducted: bool | None = None
    stock_deduct_error: str | None = None
    items: list[OrderItemResponse]
    payment: OrderPaymentSummary | None = None
    created_at: datetime
    updated_at: datetime


class OrderCreateResponse(BaseModel):
    """Checkout start / pay-again response.

    Payment id lives only on ``order.payment.id`` (no top-level duplicate).
    """

    order: OrderResponse
    checkout_url: str


class OrderListItem(BaseModel):
    id: UUID
    order_number: str
    customer_id: UUID
    customer_name: str | None = None
    warehouse_id: UUID
    warehouse_code: str
    status: str
    currency: str
    total: Decimal
    items_count: int
    paid_at: datetime | None = None
    created_at: datetime


class OrderListResponse(BaseModel):
    items: list[OrderListItem]
    total: int
    page: int
    page_size: int


class OrderCancelRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None
