"""Internal stock deduction for paid customer orders (webhook path).

Mirrors inventory_service.stock_out (row lock, never below zero, OUT history row,
low-stock alert + notifications) but is NOT tied to a staff CurrentUser, so it
does not require the inventory.stock_out permission. The caller owns the commit.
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
from app.services import notification_service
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
    """Deduct every order line from order.warehouse_id, all-or-nothing.

    Returns (created_notifications, updated_notifications) to emit after commit.
    If any line is short, nothing is deducted: the order stays PAID with
    stock_deducted=False and stock_deduct_error set for staff follow-up.
    Safe to call twice (no-op once stock_deducted is True). The caller must hold
    the order row lock and commit.
    """
    created: list[Notification] = []
    updated: list[Notification] = []
    if order.stock_deducted:
        return created, updated

    warehouse = order.warehouse
    items = sorted(order.items, key=lambda item: str(item.product_id))

    # Lock all inventory rows in a stable order (avoids deadlocks) and verify first.
    locked = {}
    shortages: list[str] = []
    for item in items:
        inv = _lock_inventory(
            db,
            product_id=item.product_id,
            warehouse_id=order.warehouse_id,
        )
        available = inv.current_stock if inv is not None else Decimal("0")
        if inv is None or available < item.qty:
            shortages.append(f"{item.sku}: available {available}, needed {item.qty}")
        else:
            locked[item.product_id] = inv

    if shortages:
        order.stock_deducted = False
        order.stock_deduct_error = (
            "Payment succeeded but stock was insufficient to fulfil the order "
            f"({warehouse.warehouse_code}): " + "; ".join(shortages)
        )
        db.add(order)
        return created, updated

    reference = _gen_reference("OUT")
    for item in items:
        inv = locked[item.product_id]
        product = item.product
        before = inv.current_stock
        after = before - item.qty
        inv.current_stock = after
        db.add(inv)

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

        sync_result, alert = sync_alert_for_inventory(db, product, warehouse, after)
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
            current_stock=after,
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
    return created, updated


# Alias used by payment_service / docs.
deduct_stock_for_order = deduct_stock_for_paid_order
