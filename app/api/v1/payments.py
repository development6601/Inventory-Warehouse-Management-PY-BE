from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_current_user, require_permission
from app.database.connection import get_db
from app.schemas.payments import (
    PaymentResponse,
    RefundCreateRequest,
    RefundCreateResponse,
)
from app.services import payment_service

# No prefix: serves both /payments/... and /orders/{id}/payment.
router = APIRouter(tags=["Payments"])


@router.get(
    "/payments/{payment_id}",
    response_model=PaymentResponse,
    summary="Get payment",
    description="Customers: own payments. Staff need `payment.view_any`.",
)
def get_payment(
    payment_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
):
    return payment_service.get_payment(db, current, payment_id)


@router.get(
    "/orders/{order_id}/payment",
    response_model=PaymentResponse,
    summary="Get payment for an order",
    description=(
        "Webhook is the source of truth: poll this after returning from Stripe "
        "until status is SUCCEEDED."
    ),
)
def get_order_payment(
    order_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
):
    return payment_service.get_order_payment(db, current, order_id)


@router.post(
    "/payments/{payment_id}/refund",
    response_model=RefundCreateResponse,
    summary="Refund payment",
    description=(
        "Admin (`payment.refund`). Full refund by default; pass `amount` (INR) for "
        "a partial refund. A full refund marks payment and order REFUNDED. "
        "Stock is not restocked automatically."
    ),
)
def refund_payment(
    payment_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("payment.refund"))],
    payload: Annotated[RefundCreateRequest | None, Body()] = None,
):
    return payment_service.refund_payment(
        db,
        current,
        payment_id,
        payload or RefundCreateRequest(),
    )
