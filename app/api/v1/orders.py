from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import (
    CurrentUser,
    get_current_user,
    require_customer_permission,
    require_permission,
)
from app.database.connection import get_db
from app.schemas.orders import (
    OrderCancelRequest,
    OrderCreateResponse,
    OrderListResponse,
    OrderResponse,
)
from app.services import order_service, order_workflow_service

router = APIRouter(prefix="/orders", tags=["Orders"])


@router.post(
    "",
    response_model=OrderCreateResponse,
    status_code=201,
    summary="Create order from cart",
    description=(
        "Snapshots the cart, reserves stock (soft hold), creates a PENDING payment "
        "and a Stripe Checkout Session. Redirect to `checkout_url`. "
        "Stock is deducted after webhook payment confirmation (hold→OUT). "
        "Returns 409 when an unpaid order exists with a different cart; "
        "503 when Stripe is unavailable or checkout init fails (retry via POST .../pay)."
    ),
)
def create_order(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_customer_permission("order.create"))],
):
    return order_service.create_order(db, current)


@router.get(
    "",
    response_model=OrderListResponse,
    summary="List orders",
    description=(
        "Customers see only their own orders. Staff need `order.list_all` to see all."
    ),
)
def list_orders(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
    status: Annotated[str | None, Query(max_length=32)] = None,
    customer_id: Annotated[UUID | None, Query()] = None,
    warehouse_id: Annotated[UUID | None, Query()] = None,
    warehouse_code: Annotated[str | None, Query(max_length=30)] = None,
    q: Annotated[
        str | None,
        Query(
            max_length=64,
            description="Search order number (and customer name/email for staff).",
        ),
    ] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return order_service.list_orders(
        db,
        current,
        status_filter=status,
        customer_id=customer_id,
        warehouse_id=warehouse_id,
        warehouse_code=warehouse_code,
        q=q,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{order_id}",
    response_model=OrderResponse,
    summary="Get order",
)
def get_order(
    order_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
):
    return order_service.get_order(db, current, order_id)


@router.post(
    "/{order_id}/cancel",
    response_model=OrderResponse,
    summary="Cancel unpaid order",
    description="Own orders in PENDING_PAYMENT only.",
)
def cancel_order(
    order_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_customer_permission("order.cancel_own"))],
    payload: Annotated[OrderCancelRequest | None, Body()] = None,
):
    return order_service.cancel_order(db, current, order_id, payload)


@router.post(
    "/{order_id}/pay",
    response_model=OrderCreateResponse,
    summary="Retry payment for unpaid order",
    description=(
        "Creates a new PENDING payment and Stripe Checkout Session for an order in "
        "PENDING_PAYMENT. Cancels any other pending payment attempts first."
    ),
)
def retry_payment(
    order_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_customer_permission("order.create"))],
):
    return order_service.retry_payment(db, current, order_id)


@router.post(
    "/{order_id}/prepare",
    response_model=OrderResponse,
    summary="Start preparing a paid order",
    description=(
        "PAID → PREPARING. Manager/Staff: own warehouse only. Admin: any warehouse."
    ),
)
def prepare_order(
    order_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("order.prepare"))],
):
    return order_workflow_service.prepare_order(db, current, order_id)


@router.post(
    "/{order_id}/dispatch",
    response_model=OrderResponse,
    summary="Dispatch order for delivery",
    description=(
        "PREPARING → OUT_FOR_DELIVERY. Manager/Staff: own warehouse only."
    ),
)
def dispatch_order(
    order_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("order.dispatch"))],
):
    return order_workflow_service.dispatch_order(db, current, order_id)


@router.post(
    "/{order_id}/deliver",
    response_model=OrderResponse,
    summary="Mark order delivered",
    description=(
        "OUT_FOR_DELIVERY → DELIVERED. Manager/Staff: own warehouse only."
    ),
)
def deliver_order(
    order_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("order.deliver"))],
):
    return order_workflow_service.deliver_order(db, current, order_id)
