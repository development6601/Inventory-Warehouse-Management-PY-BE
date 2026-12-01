"""Module 6 — auto create / refresh / resolve low-stock alerts."""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.deps import CurrentUser
from app.models import Inventory, Product, StockAlert, Warehouse
from app.models.constants import AlertStatus
from app.models.mixins import utc_now
from app.schemas.stock_alerts import (
    StockAlertListResponse,
    StockAlertResponse,
)
from app.services.inventory_service import (
    _get_warehouse_by_code,
    _require_assigned_warehouse,
)


def sync_alert_for_inventory(
    db: Session,
    product: Product,
    warehouse: Warehouse,
    current_stock: Decimal,
) -> None:
    """Create, refresh, or resolve the ACTIVE alert for product × warehouse.

    Call inside the same DB transaction as the stock/threshold change (before commit).

    Rules :
    - Low when current_stock <= product.minimum_stock_threshold
    - At most one ACTIVE row per (product, warehouse) — enforced in DB too
    - Skip inactive product/warehouse (list APIs also hide those rows)
    """
    if not product.is_active or not warehouse.is_active:
        return

    threshold = product.minimum_stock_threshold
    is_low = current_stock <= threshold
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
            db.add(
                StockAlert(
                    product_id=product.id,
                    warehouse_id=warehouse.id,
                    current_quantity=current_stock,
                    minimum_stock_threshold=threshold,
                    status=AlertStatus.ACTIVE,
                    triggered_at=now,
                    resolved_at=None,
                )
            )
        else:
            # Same alert cycle — refresh qty/threshold snapshot only.
            active.current_quantity = current_stock
            active.minimum_stock_threshold = threshold
            db.add(active)
        return

    if active is not None:
        # Stock healthy again (or threshold lowered) — close this cycle.
        active.status = AlertStatus.RESOLVED
        active.resolved_at = now
        active.current_quantity = current_stock
        active.minimum_stock_threshold = threshold
        db.add(active)


def sync_alerts_for_product_threshold(db: Session, product: Product) -> None:
    """Re-evaluate alerts for every inventory row of this product."""
    rows = db.scalars(
        select(Inventory)
        .where(Inventory.product_id == product.id)
        .options(joinedload(Inventory.warehouse))
    ).unique().all()
    for inv in rows:
        sync_alert_for_inventory(
            db,
            product,
            inv.warehouse,
            inv.current_stock,
        )


def _to_alert_response(alert: StockAlert) -> StockAlertResponse:
    return StockAlertResponse(
        id=alert.id,
        product_id=alert.product_id,
        sku=alert.product.sku,
        product_name=alert.product.name,
        unit_code=alert.product.unit_code,
        warehouse_id=alert.warehouse_id,
        warehouse_code=alert.warehouse.warehouse_code,
        warehouse_name=alert.warehouse.name,
        current_quantity=alert.current_quantity,
        minimum_stock_threshold=alert.minimum_stock_threshold,
        status=alert.status,
        triggered_at=alert.triggered_at,
        resolved_at=alert.resolved_at,
        created_at=alert.created_at,
        updated_at=alert.updated_at,
    )


def _resolve_alert_warehouse_id(
    db: Session,
    current: CurrentUser,
    warehouse_code: str | None,
) -> UUID | None:
    if current.is_admin:
        if not warehouse_code:
            return None
        return _get_warehouse_by_code(db, warehouse_code).id

    own_id = _require_assigned_warehouse(current)
    if warehouse_code:
        warehouse = _get_warehouse_by_code(db, warehouse_code)
        if warehouse.id != own_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "You do not have enough credentials to view alerts for "
                    "another warehouse."
                ),
            )
    return own_id


def list_alerts(
    db: Session,
    current: CurrentUser,
    *,
    status_filter: str | None = AlertStatus.ACTIVE,
    warehouse_code: str | None = None,
    product_id: UUID | None = None,
    sku: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> StockAlertListResponse:
    scoped_wh = _resolve_alert_warehouse_id(db, current, warehouse_code)

    filters = [
        Product.is_active.is_(True),
        Warehouse.is_active.is_(True),
    ]
    if scoped_wh is not None:
        filters.append(StockAlert.warehouse_id == scoped_wh)
    if status_filter:
        cleaned = status_filter.strip().upper()
        if cleaned not in AlertStatus.ALL:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="status must be ACTIVE or RESOLVED.",
            )
        filters.append(StockAlert.status == cleaned)
    if product_id is not None:
        filters.append(StockAlert.product_id == product_id)
    if sku:
        filters.append(func.lower(Product.sku) == sku.strip().lower())

    count_stmt = (
        select(func.count())
        .select_from(StockAlert)
        .join(Product, Product.id == StockAlert.product_id)
        .join(Warehouse, Warehouse.id == StockAlert.warehouse_id)
        .where(*filters)
    )
    total = db.scalar(count_stmt) or 0

    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    offset = (page - 1) * page_size

    rows = db.scalars(
        select(StockAlert)
        .join(Product, Product.id == StockAlert.product_id)
        .join(Warehouse, Warehouse.id == StockAlert.warehouse_id)
        .where(*filters)
        .options(
            joinedload(StockAlert.product),
            joinedload(StockAlert.warehouse),
        )
        .order_by(StockAlert.triggered_at.desc(), StockAlert.id.desc())
        .offset(offset)
        .limit(page_size)
    ).unique().all()

    return StockAlertListResponse(
        items=[_to_alert_response(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_alert(
    db: Session,
    current: CurrentUser,
    alert_id: UUID,
) -> StockAlertResponse:
    alert = db.scalar(
        select(StockAlert)
        .where(StockAlert.id == alert_id)
        .options(
            joinedload(StockAlert.product),
            joinedload(StockAlert.warehouse),
        )
    )
    if (
        alert is None
        or not alert.product.is_active
        or not alert.warehouse.is_active
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Stock alert not found.",
        )
    if not current.is_admin:
        own_id = _require_assigned_warehouse(current)
        if alert.warehouse_id != own_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Stock alert not found.",
            )
    return _to_alert_response(alert)
