"""Module 7 — Admin on-demand reports.

No report table: each endpoint queries live inventories / transactions / alerts
and returns JSON. Valuation skips products with no price and reports them.
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.models import (
    Inventory,
    InventoryTransaction,
    MonthlySales,
    Product,
    StockAlert,
    Warehouse,
)
from app.models.constants import AlertStatus, InventoryTransactionType, TransferDirection
from app.schemas.reports import (
    LowStockReportItem,
    LowStockReportResponse,
    MonthlySalesDetailResponse,
    MonthlySalesLineItem,
    MonthlySalesPeriodItem,
    MonthlySalesPeriodsResponse,
    MovementReportFilters,
    MovementReportItem,
    MovementReportResponse,
    MovementReportSummary,
    ReportSummaryResponse,
    ValuationLineItem,
    ValuationReportResponse,
    WarehouseStockGroup,
    WarehouseStockLineItem,
    WarehouseStockReportResponse,
)
from app.services.inventory_service import _get_warehouse_by_code


def summary_report(db: Session) -> ReportSummaryResponse:
    from app.core import cache as redis_cache

    cache_key = redis_cache.key_report_summary()
    cached = redis_cache.cache_get(cache_key)
    if cached is not None:
        return ReportSummaryResponse.model_validate(cached)

    products_active = db.scalar(
        select(func.count()).select_from(Product).where(Product.is_active.is_(True))
    ) or 0
    warehouses_active = db.scalar(
        select(func.count())
        .select_from(Warehouse)
        .where(Warehouse.is_active.is_(True))
    ) or 0
    low_stock_rows = db.scalar(
        select(func.count())
        .select_from(Inventory)
        .join(Product, Product.id == Inventory.product_id)
        .join(Warehouse, Warehouse.id == Inventory.warehouse_id)
        .where(
            Product.is_active.is_(True),
            Warehouse.is_active.is_(True),
            (Inventory.current_stock - Inventory.reserved_qty)
            <= Product.minimum_stock_threshold,
        )
    ) or 0
    active_alerts = db.scalar(
        select(func.count())
        .select_from(StockAlert)
        .join(Product, Product.id == StockAlert.product_id)
        .join(Warehouse, Warehouse.id == StockAlert.warehouse_id)
        .where(
            StockAlert.status == AlertStatus.ACTIVE,
            Product.is_active.is_(True),
            Warehouse.is_active.is_(True),
        )
    ) or 0
    response = ReportSummaryResponse(
        products_active=int(products_active),
        warehouses_active=int(warehouses_active),
        low_stock_rows=int(low_stock_rows),
        active_alerts=int(active_alerts),
    )
    redis_cache.cache_set(
        cache_key,
        response.model_dump(mode="json"),
        redis_cache.TTL_REPORT_SUMMARY,
    )
    return response


def valuation_report(
    db: Session,
    *,
    warehouse_code: str | None = None,
) -> ValuationReportResponse:
    filters = [
        Product.is_active.is_(True),
        Warehouse.is_active.is_(True),
    ]
    if warehouse_code:
        warehouse = _get_warehouse_by_code(db, warehouse_code)
        filters.append(Inventory.warehouse_id == warehouse.id)

    rows = db.scalars(
        select(Inventory)
        .join(Product, Product.id == Inventory.product_id)
        .join(Warehouse, Warehouse.id == Inventory.warehouse_id)
        .where(*filters)
        .options(
            joinedload(Inventory.product),
            joinedload(Inventory.warehouse),
        )
        .order_by(Warehouse.warehouse_code, Product.sku)
    ).unique().all()

    items: list[ValuationLineItem] = []
    excluded_skus: list[str] = []
    total = Decimal("0.00")
    for inv in rows:
        price = inv.product.price
        if price is None:
            if inv.product.sku not in excluded_skus:
                excluded_skus.append(inv.product.sku)
            continue
        line_value = (inv.current_stock * price).quantize(Decimal("0.01"))
        total += line_value
        items.append(
            ValuationLineItem(
                sku=inv.product.sku,
                product_name=inv.product.name,
                warehouse_code=inv.warehouse.warehouse_code,
                current_stock=inv.current_stock,
                unit_code=inv.product.unit_code,
                price=price,
                line_value=line_value,
            )
        )

    excluded_count = len(excluded_skus)
    message = None
    if excluded_count:
        message = (
            f"{excluded_count} product"
            f"{'s' if excluded_count != 1 else ''} excluded from valuation "
            "because price is not set."
        )

    return ValuationReportResponse(
        total_valuation=total,
        currency_note="Sum of current_stock × product.price",
        included_rows=len(items),
        excluded_no_price_count=excluded_count,
        message=message,
        excluded_skus=excluded_skus,
        items=items,
    )


def low_stock_report(
    db: Session,
    *,
    warehouse_code: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> LowStockReportResponse:
    filters = [
        Product.is_active.is_(True),
        Warehouse.is_active.is_(True),
        (Inventory.current_stock - Inventory.reserved_qty)
        <= Product.minimum_stock_threshold,
    ]
    if warehouse_code:
        warehouse = _get_warehouse_by_code(db, warehouse_code)
        filters.append(Inventory.warehouse_id == warehouse.id)

    count_stmt = (
        select(func.count())
        .select_from(Inventory)
        .join(Product, Product.id == Inventory.product_id)
        .join(Warehouse, Warehouse.id == Inventory.warehouse_id)
        .where(*filters)
    )
    total = db.scalar(count_stmt) or 0

    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    offset = (page - 1) * page_size

    rows = db.scalars(
        select(Inventory)
        .join(Product, Product.id == Inventory.product_id)
        .join(Warehouse, Warehouse.id == Inventory.warehouse_id)
        .where(*filters)
        .options(
            joinedload(Inventory.product),
            joinedload(Inventory.warehouse),
        )
        .order_by(Warehouse.warehouse_code, Product.sku)
        .offset(offset)
        .limit(page_size)
    ).unique().all()

    alert_map: dict[tuple[UUID, UUID], UUID] = {}
    if rows:
        pairs = [(row.product_id, row.warehouse_id) for row in rows]
        alert_rows = db.scalars(
            select(StockAlert).where(
                StockAlert.status == AlertStatus.ACTIVE,
                StockAlert.product_id.in_([p for p, _ in pairs]),
                StockAlert.warehouse_id.in_([w for _, w in pairs]),
            )
        ).all()
        for alert in alert_rows:
            alert_map[(alert.product_id, alert.warehouse_id)] = alert.id

    items = [
        LowStockReportItem(
            sku=inv.product.sku,
            product_name=inv.product.name,
            unit_code=inv.product.unit_code,
            warehouse_code=inv.warehouse.warehouse_code,
            current_stock=inv.current_stock - (inv.reserved_qty or Decimal("0")),
            minimum_stock_threshold=inv.product.minimum_stock_threshold,
            active_alert_id=alert_map.get((inv.product_id, inv.warehouse_id)),
        )
        for inv in rows
    ]
    return LowStockReportResponse(
        items=items,
        total=int(total),
        page=page,
        page_size=page_size,
    )


def warehouse_stock_report(
    db: Session,
    *,
    warehouse_code: str | None = None,
) -> WarehouseStockReportResponse:
    filters = [
        Product.is_active.is_(True),
        Warehouse.is_active.is_(True),
    ]
    if warehouse_code:
        warehouse = _get_warehouse_by_code(db, warehouse_code)
        filters.append(Inventory.warehouse_id == warehouse.id)

    rows = db.scalars(
        select(Inventory)
        .join(Product, Product.id == Inventory.product_id)
        .join(Warehouse, Warehouse.id == Inventory.warehouse_id)
        .where(*filters)
        .options(
            joinedload(Inventory.product),
            joinedload(Inventory.warehouse),
        )
        .order_by(Warehouse.warehouse_code, Product.sku)
    ).unique().all()

    grouped: dict[str, WarehouseStockGroup] = {}
    for inv in rows:
        code = inv.warehouse.warehouse_code
        if code not in grouped:
            grouped[code] = WarehouseStockGroup(
                warehouse_code=code,
                warehouse_name=inv.warehouse.name,
                items=[],
            )
        threshold = inv.product.minimum_stock_threshold
        grouped[code].items.append(
            WarehouseStockLineItem(
                sku=inv.product.sku,
                product_name=inv.product.name,
                unit_code=inv.product.unit_code,
                current_stock=inv.current_stock,
                minimum_stock_threshold=threshold,
                is_low_stock=(
                    inv.current_stock - (inv.reserved_qty or Decimal("0"))
                )
                <= threshold,
            )
        )

    return WarehouseStockReportResponse(warehouses=list(grouped.values()))


def movements_report(
    db: Session,
    *,
    date_from: date,
    date_to: date,
    warehouse_code: str | None = None,
    product_id: UUID | None = None,
    transaction_type: str | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> MovementReportResponse:
    if date_to < date_from:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="date_to must be on or after date_from.",
        )

    start = datetime.combine(date_from, time.min, tzinfo=timezone.utc)
    end = datetime.combine(date_to, time.max, tzinfo=timezone.utc)

    filters = [
        InventoryTransaction.created_at >= start,
        InventoryTransaction.created_at <= end,
    ]
    if warehouse_code:
        warehouse = _get_warehouse_by_code(db, warehouse_code)
        filters.append(InventoryTransaction.warehouse_id == warehouse.id)
    if product_id is not None:
        filters.append(InventoryTransaction.product_id == product_id)
    if transaction_type:
        cleaned = transaction_type.strip().upper()
        if cleaned not in InventoryTransactionType.ALL:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="transaction_type must be IN, OUT, ADJUSTMENT, or TRANSFER.",
            )
        filters.append(InventoryTransaction.transaction_type == cleaned)
    if q:
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Product.sku.ilike(pattern),
                Product.name.ilike(pattern),
                InventoryTransaction.reference_number.ilike(pattern),
                InventoryTransaction.reason.ilike(pattern),
            )
        )

    base = (
        select(InventoryTransaction)
        .join(Product, Product.id == InventoryTransaction.product_id)
        .join(Warehouse, Warehouse.id == InventoryTransaction.warehouse_id)
        .where(*filters)
    )

    all_rows = db.scalars(
        base.options(
            joinedload(InventoryTransaction.product),
            joinedload(InventoryTransaction.warehouse),
            joinedload(InventoryTransaction.performed_by),
        ).order_by(
            InventoryTransaction.created_at.desc(),
            InventoryTransaction.id.desc(),
        )
    ).unique().all()

    in_qty = Decimal("0")
    out_qty = Decimal("0")
    adjustment_qty = Decimal("0")
    transfer_qty = Decimal("0")
    for tx in all_rows:
        if tx.transaction_type == InventoryTransactionType.IN:
            in_qty += tx.quantity_delta
        elif tx.transaction_type == InventoryTransactionType.OUT:
            out_qty += abs(tx.quantity_delta)
        elif tx.transaction_type == InventoryTransactionType.ADJUSTMENT:
            adjustment_qty += tx.quantity_delta
        elif tx.transaction_type == InventoryTransactionType.TRANSFER:
            if tx.transfer_direction == TransferDirection.OUT:
                transfer_qty += abs(tx.quantity_delta)

    total = len(all_rows)
    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    offset = (page - 1) * page_size
    page_rows = all_rows[offset : offset + page_size]

    return MovementReportResponse(
        filters=MovementReportFilters(
            date_from=date_from,
            date_to=date_to,
            warehouse_code=warehouse_code.strip().upper() if warehouse_code else None,
            transaction_type=(
                transaction_type.strip().upper() if transaction_type else None
            ),
        ),
        summary=MovementReportSummary(
            in_qty=in_qty,
            out_qty=out_qty,
            adjustment_qty=adjustment_qty,
            transfer_qty=transfer_qty,
            transaction_count=total,
        ),
        items=[
            MovementReportItem(
                id=tx.id,
                transaction_type=tx.transaction_type,
                sku=tx.product.sku,
                product_name=tx.product.name,
                warehouse_code=tx.warehouse.warehouse_code,
                quantity_before=tx.quantity_before,
                quantity_after=tx.quantity_after,
                quantity_delta=tx.quantity_delta,
                reference_number=tx.reference_number,
                transfer_direction=tx.transfer_direction,
                performed_by_name=tx.performed_by.name,
                created_at=tx.created_at,
            )
            for tx in page_rows
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


def monthly_sales_report(
    db: Session,
    *,
    period: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> MonthlySalesPeriodsResponse | MonthlySalesDetailResponse:
    """Admin monthly sales snapshot.

    No period → list available months. With period → product lines for that month.
    """
    if period is None or not period.strip():
        rows = db.execute(
            select(
                MonthlySales.period,
                func.max(MonthlySales.generated_at),
                func.count(),
            )
            .group_by(MonthlySales.period)
            .order_by(MonthlySales.period.desc())
        ).all()
        periods = [
            MonthlySalesPeriodItem(
                period=p,
                generated_at=generated_at,
                line_count=int(cnt),
            )
            for p, generated_at, cnt in rows
        ]
        return MonthlySalesPeriodsResponse(periods=periods, total=len(periods))

    cleaned = period.strip()
    if len(cleaned) != 7 or cleaned[4] != "-":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="period must be YYYY-MM (e.g. 2026-11).",
        )

    total = db.scalar(
        select(func.count()).select_from(MonthlySales).where(
            MonthlySales.period == cleaned
        )
    ) or 0
    if total == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No monthly sales snapshot for period {cleaned}.",
        )

    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    offset = (page - 1) * page_size
    generated_at = db.scalar(
        select(func.max(MonthlySales.generated_at)).where(
            MonthlySales.period == cleaned
        )
    )
    assert generated_at is not None
    lines = db.scalars(
        select(MonthlySales)
        .where(MonthlySales.period == cleaned)
        .order_by(MonthlySales.sku)
        .offset(offset)
        .limit(page_size)
    ).all()
    return MonthlySalesDetailResponse(
        period=cleaned,
        generated_at=generated_at,
        items=[
            MonthlySalesLineItem(
                sku=row.sku,
                product_name=row.product_name,
                unit_code=row.unit_code,
                quantity_sold=row.quantity_sold,
            )
            for row in lines
        ],
        total=int(total),
        page=page,
        page_size=page_size,
    )
