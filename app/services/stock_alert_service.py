"""Module 6 — auto create / refresh / resolve low-stock alerts."""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import Inventory, Product, StockAlert, Warehouse
from app.models.constants import AlertStatus, AlertSyncResult
from app.models.mixins import utc_now


def sync_alert_for_inventory(
    db: Session,
    product: Product,
    warehouse: Warehouse,
    available_stock: Decimal,
) -> tuple[str, StockAlert | None]:
    """Create, refresh, or resolve the ACTIVE alert for product × warehouse.

    ``available_stock`` is on-hand minus reserved (sellable qty). Low when
    available_stock <= minimum_stock_threshold.

    Returns (AlertSyncResult, alert_row_or_none).
    Call inside the same DB transaction as the stock/hold/threshold change.

    LOW_STOCK notifications must fire only when result == CREATED (newly ACTIVE).
    """
    if not product.is_active or not warehouse.is_active:
        return AlertSyncResult.NOOP, None

    threshold = product.minimum_stock_threshold
    is_low = available_stock <= threshold
    # Lock ACTIVE row so concurrent stock-outs do not insert two alerts.
    active = db.scalar(
        select(StockAlert)
        .where(
            StockAlert.product_id == product.id,
            StockAlert.warehouse_id == warehouse.id,
            StockAlert.status == AlertStatus.ACTIVE,
        )
        .with_for_update()
    )
    now = utc_now()

    if is_low:
        if active is None:
            alert = StockAlert(
                product_id=product.id,
                warehouse_id=warehouse.id,
                current_quantity=available_stock,
                minimum_stock_threshold=threshold,
                status=AlertStatus.ACTIVE,
                triggered_at=now,
                resolved_at=None,
            )
            db.add(alert)
            db.flush()
            return AlertSyncResult.CREATED, alert
        # Same alert cycle — refresh qty/threshold snapshot only.
        active.current_quantity = available_stock
        active.minimum_stock_threshold = threshold
        db.add(active)
        return AlertSyncResult.REFRESHED, active

    if active is not None:
        # Available recovered (stock-in, hold release, or threshold raised).
        active.status = AlertStatus.RESOLVED
        active.resolved_at = now
        active.current_quantity = available_stock
        active.minimum_stock_threshold = threshold
        db.add(active)
        return AlertSyncResult.RESOLVED, active

    return AlertSyncResult.NOOP, None


def sync_alerts_for_product_threshold(
    db: Session,
    product: Product,
) -> list[tuple[Warehouse, str, StockAlert | None]]:
    """Re-evaluate alerts for every inventory row of this product.

    Returns list of (warehouse, sync_result, alert) for notification hooks.
    """
    from app.services.hold_service import available_qty

    rows = (
        db.scalars(
            select(Inventory)
            .where(Inventory.product_id == product.id)
            .options(joinedload(Inventory.warehouse))
        )
        .unique()
        .all()
    )
    outcomes: list[tuple[Warehouse, str, StockAlert | None]] = []
    for inv in rows:
        result, alert = sync_alert_for_inventory(
            db,
            product,
            inv.warehouse,
            available_qty(inv),
        )
        outcomes.append((inv.warehouse, result, alert))
    return outcomes
