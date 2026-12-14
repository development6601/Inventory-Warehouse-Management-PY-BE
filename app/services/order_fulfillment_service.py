"""Internal stock deduction for paid customer orders (webhook path).

Paid orders with ACTIVE holds: consume_holds_for_order reduces reserved + on_hand;
this module writes OUT history, alerts, and notifications (no second stock cut).
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import Customer, Notification, Order
from app.models.constants import (
    AlertSyncResult,
    InventoryTransactionType,
    NotificationEventType,
)
from app.services import hold_service, notification_service
from app.services.inventory_service import (
    _gen_reference,
    _lock_inventory,
    _write_transaction,
)
from app.services.stock_alert_service import sync_alert_for_inventory


def deduct_stock_for_paid_order(
    db: Session,
    order: Order,
    customer: Customer,
) -> tuple[list[Notification], list[Notification]]:
    """Consume soft holds then record OUT history per line.

    Returns (created_notifications, updated_notifications) to emit after commit.
    Safe to call twice (no-op once stock_deducted is True). Caller must hold
    the order row lock and commit.
    """
    created: list[Notification] = []
    updated: list[Notification] = []
    if order.stock_deducted:
        return created, updated

    warehouse = order.warehouse
    items = sorted(order.items, key=lambda item: str(item.product_id))

    if not hold_service.consume_holds_for_order(db, order):
        order.stock_deducted = False
        order.stock_deduct_error = (
            "Payment succeeded but stock holds were not active "
            f"({warehouse.warehouse_code}). Manual review required."
        )
        db.add(order)
        return created, updated

    reference = _gen_reference("OUT")
    for item in items:
        inv = _lock_inventory(
            db,
            product_id=item.product_id,
            warehouse_id=order.warehouse_id,
        )
        if inv is None:
            order.stock_deducted = False
            order.stock_deduct_error = (
                f"Payment succeeded but inventory missing for {item.sku}."
            )
            db.add(order)
            return created, updated

        product = item.product
        after = inv.current_stock
        before = after + item.qty

        _write_transaction(
            db,
            product_id=product.id,
            warehouse_id=order.warehouse_id,
            transaction_type=InventoryTransactionType.OUT,
            before=before,
            after=after,
            delta=-item.qty,
            reference_number=reference,
            performed_by_id=customer.user_id,
            reason=order.order_number,
        )

        available_after = hold_service.available_qty(inv)
        sync_result, alert = sync_alert_for_inventory(
            db, product, warehouse, available_after
        )
        created.extend(
            notification_service.notify_stock_line(
                db,
                event_type=NotificationEventType.STOCK_OUT,
                product=product,
                warehouse=warehouse,
                quantity=item.qty,
                reference_number=reference,
                reason=order.order_number,
            )
        )
        low_rows = notification_service.apply_low_stock_alert_sync(
            db,
            sync_result=sync_result,
            alert=alert,
            product=product,
            warehouse=warehouse,
            current_stock=available_after,
            reference_number=reference,
        )
        if sync_result == AlertSyncResult.CREATED:
            created.extend(low_rows)
        else:
            updated.extend(low_rows)

    order.stock_deducted = True
    order.stock_deduct_error = None
    db.add(order)
    db.flush()
    from app.core.cache import invalidate_after_stock_change

    invalidate_after_stock_change(order.warehouse_id)
    return created, updated


# Alias used by payment_service / docs.
deduct_stock_for_order = deduct_stock_for_paid_order