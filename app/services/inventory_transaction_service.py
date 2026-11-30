"""Module 5 read APIs — inventory history is append-only (no update/delete)."""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.deps import CurrentUser
from app.models import InventoryTransaction, Product, Warehouse
from app.models.constants import InventoryTransactionType
from app.schemas.inventory_transactions import (
    InventoryTransactionListResponse,
    InventoryTransactionResponse,
)
from app.services.inventory_service import (
    _get_warehouse_by_code,
    _require_assigned_warehouse,
)


def _to_tx_response(tx: InventoryTransaction) -> InventoryTransactionResponse:
    return InventoryTransactionResponse(
        id=tx.id,
        transaction_type=tx.transaction_type,
        product_id=tx.product_id,
        sku=tx.product.sku,
        product_name=tx.product.name,
        warehouse_id=tx.warehouse_id,
        warehouse_code=tx.warehouse.warehouse_code,
        quantity_before=tx.quantity_before,
        quantity_after=tx.quantity_after,
        quantity_delta=tx.quantity_delta,
        reference_number=tx.reference_number,
        reason=tx.reason,
        transfer_id=tx.transfer_id,
        transfer_direction=tx.transfer_direction,
        performed_by_id=tx.performed_by_id,
        performed_by_name=tx.performed_by.name,
        created_at=tx.created_at,
    )


def _resolve_scope_warehouse_id(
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
                    "You do not have enough credentials to view another "
                    "warehouse's transaction history."
                ),
            )
    return own_id


def list_transactions(
    db: Session,
    current: CurrentUser,
    *,
    warehouse_code: str | None = None,
    product_id: UUID | None = None,
    sku: str | None = None,
    transaction_type: str | None = None,
    reference_number: str | None = None,
    transfer_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> InventoryTransactionListResponse:
    scoped_wh = _resolve_scope_warehouse_id(db, current, warehouse_code)

    filters = []
    if scoped_wh is not None:
        filters.append(InventoryTransaction.warehouse_id == scoped_wh)
    if product_id is not None:
        filters.append(InventoryTransaction.product_id == product_id)
    if sku:
        filters.append(func.lower(Product.sku) == sku.strip().lower())
    if transaction_type:
        cleaned = transaction_type.strip().upper()
        if cleaned not in InventoryTransactionType.ALL:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "Invalid transaction_type. Use IN, OUT, ADJUSTMENT, or TRANSFER."
                ),
            )
        filters.append(InventoryTransaction.transaction_type == cleaned)
    if reference_number:
        filters.append(
            InventoryTransaction.reference_number == reference_number.strip().upper()
        )
    if transfer_id is not None:
        filters.append(InventoryTransaction.transfer_id == transfer_id)
    if date_from is not None:
        start = datetime.combine(date_from, time.min, tzinfo=timezone.utc)
        filters.append(InventoryTransaction.created_at >= start)
    if date_to is not None:
        end = datetime.combine(date_to, time.max, tzinfo=timezone.utc)
        filters.append(InventoryTransaction.created_at <= end)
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

    count_stmt = (
        select(func.count())
        .select_from(InventoryTransaction)
        .join(Product, Product.id == InventoryTransaction.product_id)
        .join(Warehouse, Warehouse.id == InventoryTransaction.warehouse_id)
    )
    if filters:
        count_stmt = count_stmt.where(*filters)
    total = db.scalar(count_stmt) or 0

    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    offset = (page - 1) * page_size

    stmt = (
        select(InventoryTransaction)
        .join(Product, Product.id == InventoryTransaction.product_id)
        .join(Warehouse, Warehouse.id == InventoryTransaction.warehouse_id)
        .options(
            joinedload(InventoryTransaction.product),
            joinedload(InventoryTransaction.warehouse),
            joinedload(InventoryTransaction.performed_by),
        )
        # Tie-break on id so transfer OUT/IN legs with the same created_at
        # never skip or duplicate across pages.
        .order_by(
            InventoryTransaction.created_at.desc(),
            InventoryTransaction.id.desc(),
        )
        .offset(offset)
        .limit(page_size)
    )
    if filters:
        stmt = stmt.where(*filters)

    rows = db.scalars(stmt).unique().all()
    return InventoryTransactionListResponse(
        items=[_to_tx_response(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_transaction(
    db: Session,
    current: CurrentUser,
    transaction_id: UUID,
) -> InventoryTransactionResponse:
    tx = db.scalar(
        select(InventoryTransaction)
        .where(InventoryTransaction.id == transaction_id)
        .options(
            joinedload(InventoryTransaction.product),
            joinedload(InventoryTransaction.warehouse),
            joinedload(InventoryTransaction.performed_by),
        )
    )
    if tx is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inventory transaction not found.",
        )
    if not current.is_admin:
        own_id = _require_assigned_warehouse(current)
        if tx.warehouse_id != own_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Inventory transaction not found.",
            )
    return _to_tx_response(tx)
