"""Warehouse order fulfilment: PAID → PREPARING → OUT_FOR_DELIVERY → DELIVERED.

Stock was already deducted on payment. These steps only move business status.
Manager/Staff may act only on orders for their assigned warehouse; Admin any.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, ensure_permission
from app.models import Customer, Order
from app.models.constants import OrderStatus
from app.realtime.socket import (
    emit_notifications_after_commit,
    emit_order_status_after_commit,
)
from app.schemas.orders import OrderResponse
from app.services import notification_service, order_service


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _require_warehouse_order_access(current: CurrentUser, order: Order) -> None:
    """Admin: any warehouse. Manager/Staff: only their assigned warehouse."""
    if current.is_admin:
        return
    if current.warehouse_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "You do not have enough credentials for warehouse orders yet. "
                "Ask an Admin to assign you to a warehouse, then try again."
            ),
        )
    if order.warehouse_id != current.warehouse_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "You can only manage orders for your assigned warehouse."
            ),
        )


def _load_order_for_update(db: Session, order_id: UUID) -> Order:
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found.",
        )
    return order


def _transition(
    db: Session,
    current: CurrentUser,
    order_id: UUID,
    *,
    permission: str,
    expected_from: str,
    next_status: str,
) -> OrderResponse:
    ensure_permission(current, permission)
    order = _load_order_for_update(db, order_id)
    _require_warehouse_order_access(current, order)

    if order.status != expected_from:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Cannot move order from {order.status} to {next_status}. "
                f"Expected status {expected_from}."
            ),
        )

    now = _now()
    order.status = next_status
    if next_status == OrderStatus.PREPARING:
        order.prepared_at = now
    elif next_status == OrderStatus.OUT_FOR_DELIVERY:
        order.dispatched_at = now
    elif next_status == OrderStatus.DELIVERED:
        order.delivered_at = now
    db.add(order)

    customer = db.get(Customer, order.customer_id)
    customer_user_id = customer.user_id if customer is not None else None
    created_notifs = []
    if customer_user_id is not None:
        created_notifs = notification_service.notify_order_status(
            db,
            recipient_user_id=customer_user_id,
            order_id=order.id,
            order_number=order.order_number,
            status=next_status,
            warehouse_id=order.warehouse_id,
        )

    db.commit()

    loaded = order_service._load_order(db, order_id)
    assert loaded is not None
    payment = order_service._latest_payment(db, order_id)
    response = order_service.serialize_order(
        loaded,
        payment,
        include_internal=True,
    )

    emit_notifications_after_commit(created_notifs)
    emit_order_status_after_commit(
        {
            "order_id": str(loaded.id),
            "order_number": loaded.order_number,
            "status": loaded.status,
            "warehouse_id": str(loaded.warehouse_id),
            "prepared_at": loaded.prepared_at.isoformat() if loaded.prepared_at else None,
            "dispatched_at": (
                loaded.dispatched_at.isoformat() if loaded.dispatched_at else None
            ),
            "delivered_at": (
                loaded.delivered_at.isoformat() if loaded.delivered_at else None
            ),
            "updated_at": loaded.updated_at.isoformat() if loaded.updated_at else None,
        },
        customer_user_id=customer_user_id,
        warehouse_id=loaded.warehouse_id,
    )
    return response


def prepare_order(
    db: Session,
    current: CurrentUser,
    order_id: UUID,
):
    """PAID → PREPARING (staff collecting items)."""
    return _transition(
        db,
        current,
        order_id,
        permission="order.prepare",
        expected_from=OrderStatus.PAID,
        next_status=OrderStatus.PREPARING,
    )


def dispatch_order(
    db: Session,
    current: CurrentUser,
    order_id: UUID,
):
    """PREPARING → OUT_FOR_DELIVERY (left warehouse / on the way)."""
    return _transition(
        db,
        current,
        order_id,
        permission="order.dispatch",
        expected_from=OrderStatus.PREPARING,
        next_status=OrderStatus.OUT_FOR_DELIVERY,
    )


def deliver_order(
    db: Session,
    current: CurrentUser,
    order_id: UUID,
):
    """OUT_FOR_DELIVERY → DELIVERED."""
    return _transition(
        db,
        current,
        order_id,
        permission="order.deliver",
        expected_from=OrderStatus.OUT_FOR_DELIVERY,
        next_status=OrderStatus.DELIVERED,
    )
