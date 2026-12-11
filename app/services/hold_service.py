"""Soft stock holds: reserve / release / consume with consistent locking."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Inventory, Order, OrderHoldLine
from app.models.constants import HoldStatus

HOLD_TTL = timedelta(minutes=30)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def available_qty(inv: Inventory) -> Decimal:
    return inv.current_stock - (inv.reserved_qty or Decimal("0"))


def lock_inventory(db: Session, inventory_id: UUID) -> Inventory:
    inv = db.scalar(
        select(Inventory).where(Inventory.id == inventory_id).with_for_update()
    )
    if inv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inventory row not found.",
        )
    return inv


def assert_available_for_reduction(inv: Inventory, qty: Decimal, *, action: str) -> None:
    """Staff stock OUT / adjust / transfer must not eat reserved units."""
    avail = available_qty(inv)
    if qty > avail:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Cannot {action}: only {avail} available "
                f"({inv.reserved_qty} reserved for unpaid orders, "
                f"{inv.current_stock} on hand)."
            ),
        )


def _sync_low_stock_after_reserve_change(db: Session, inv: Inventory) -> None:
    """Re-evaluate low-stock using available qty after reserved_qty changes."""
    from app.models import Product, Warehouse
    from app.models.constants import AlertSyncResult
    from app.realtime.socket import emit_notifications_after_commit
    from app.services import notification_service
    from app.services.stock_alert_service import sync_alert_for_inventory

    product = db.get(Product, inv.product_id)
    warehouse = db.get(Warehouse, inv.warehouse_id)
    if product is None or warehouse is None:
        return
    available = available_qty(inv)
    sync_result, alert = sync_alert_for_inventory(
        db, product, warehouse, available
    )
    rows = notification_service.apply_low_stock_alert_sync(
        db,
        sync_result=sync_result,
        alert=alert,
        product=product,
        warehouse=warehouse,
        current_stock=available,
        reference_number=None,
    )
    if not rows:
        return
    if sync_result == AlertSyncResult.CREATED:
        emit_notifications_after_commit(rows)
    else:
        emit_notifications_after_commit(rows, event="notification_updated")


def create_holds_for_order(
    db: Session,
    order: Order,
    lines: list[tuple[Inventory, Decimal]],
) -> None:
    """Caller must already hold order lock. Locks inventories by id ascending."""
    lines_sorted = sorted(lines, key=lambda pair: str(pair[0].id))
    for inv_hint, qty in lines_sorted:
        inv = lock_inventory(db, inv_hint.id)
        if available_qty(inv) < qty:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Not enough available stock to reserve for this order "
                    f"(need {qty}, available {available_qty(inv)})."
                ),
            )
        inv.reserved_qty = (inv.reserved_qty or Decimal("0")) + qty
        db.add(inv)
        db.add(
            OrderHoldLine(
                order_id=order.id,
                inventory_id=inv.id,
                warehouse_id=inv.warehouse_id,
                product_id=inv.product_id,
                qty=qty,
                status=HoldStatus.ACTIVE,
            )
        )
        _sync_low_stock_after_reserve_change(db, inv)
    order.hold_status = HoldStatus.ACTIVE
    order.hold_expires_at = _now() + HOLD_TTL
    db.add(order)


def release_holds_for_order(db: Session, order: Order) -> bool:
    """Idempotent release. Returns True if holds were released this call."""
    if order.hold_status != HoldStatus.ACTIVE:
        return False
    holds = list(
        db.scalars(
            select(OrderHoldLine)
            .where(
                OrderHoldLine.order_id == order.id,
                OrderHoldLine.status == HoldStatus.ACTIVE,
            )
            .order_by(OrderHoldLine.inventory_id)
            .with_for_update()
        ).all()
    )
    now = _now()
    for hold in holds:
        inv = lock_inventory(db, hold.inventory_id)
        inv.reserved_qty = (inv.reserved_qty or Decimal("0")) - hold.qty
        if inv.reserved_qty < 0:
            inv.reserved_qty = Decimal("0")
        db.add(inv)
        hold.status = HoldStatus.RELEASED
        hold.released_at = now
        db.add(hold)
        _sync_low_stock_after_reserve_change(db, inv)
    order.hold_status = HoldStatus.RELEASED
    db.add(order)
    return True


def consume_holds_for_order(db: Session, order: Order) -> bool:
    """Convert ACTIVE holds to stock OUT prep: reduce reserved; caller writes History OUT
    and reduces current_stock. Returns False if holds not ACTIVE (late pay path)."""
    if order.hold_status != HoldStatus.ACTIVE:
        return False
    holds = list(
        db.scalars(
            select(OrderHoldLine)
            .where(
                OrderHoldLine.order_id == order.id,
                OrderHoldLine.status == HoldStatus.ACTIVE,
            )
            .order_by(OrderHoldLine.inventory_id)
            .with_for_update()
        ).all()
    )
    now = _now()
    for hold in holds:
        inv = lock_inventory(db, hold.inventory_id)
        # reserved → OUT: decrease both reserved and on_hand together in fulfilment.
        inv.reserved_qty = (inv.reserved_qty or Decimal("0")) - hold.qty
        if inv.reserved_qty < 0:
            inv.reserved_qty = Decimal("0")
        if inv.current_stock < hold.qty:
            # Should not happen if holds were respected; fail consume.
            return False
        inv.current_stock = inv.current_stock - hold.qty
        db.add(inv)
        hold.status = HoldStatus.CONSUMED
        hold.consumed_at = now
        db.add(hold)
    order.hold_status = HoldStatus.CONSUMED
    db.add(order)
    return True
