from __future__ import annotations

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_permission
from app.database.connection import get_db
from app.schemas.inventory_transactions import (
    InventoryTransactionListResponse,
    InventoryTransactionResponse,
)
from app.services import inventory_transaction_service

router = APIRouter(prefix="/inventory-transactions", tags=["Inventory Transactions"])


@router.get(
    "",
    response_model=InventoryTransactionListResponse,
    summary="List inventory transaction history",
    description=(
        "Append-only stock history. Optional filters include warehouse_code, "
        "product_id, sku, transaction_type, dates, and q. "
        "product_id and sku are independent optional filters (you may use either or both)."
    ),
)
def list_transactions(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("transaction.list"))],
    warehouse_code: Annotated[str | None, Query(max_length=30)] = None,
    product_id: Annotated[
        UUID | None,
        Query(description="Optional filter by product UUID."),
    ] = None,
    sku: Annotated[
        str | None,
        Query(max_length=100, description="Optional filter by exact SKU."),
    ] = None,
    transaction_type: Annotated[str | None, Query(max_length=30)] = None,
    reference_number: Annotated[str | None, Query(max_length=100)] = None,
    transfer_id: Annotated[UUID | None, Query()] = None,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=255)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return inventory_transaction_service.list_transactions(
        db,
        current,
        warehouse_code=warehouse_code,
        product_id=product_id,
        sku=sku,
        transaction_type=transaction_type,
        reference_number=reference_number,
        transfer_id=transfer_id,
        date_from=date_from,
        date_to=date_to,
        q=q,
        page=page,
        page_size=page_size,
    )


@router.get("/{transaction_id}", response_model=InventoryTransactionResponse)
def get_transaction(
    transaction_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("transaction.view"))],
):
    return inventory_transaction_service.get_transaction(db, current, transaction_id)
