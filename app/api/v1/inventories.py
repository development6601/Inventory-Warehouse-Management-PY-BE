"""Inventory HTTP routes — thin wrappers; rules live in inventory_service."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_permission
from app.database.connection import get_db
from app.schemas.inventories import (
    InventoryListResponse,
    InventoryResponse,
    StockAdjustRequest,
    StockInRequest,
    StockMutationResponse,
    StockOutRequest,
    StockTransferCreateRequest,
    StockTransferListResponse,
    StockTransferResponse,
)
from app.services import inventory_service

router = APIRouter(prefix="/inventories", tags=["Inventory"])

# Static paths (transfers, stock-in, …) are registered before /{inventory_id}
# so FastAPI does not treat those segments as UUIDs.

_PRODUCT_ID_OR_SKU = (
    "Identify the product with **exactly one** of `product_id` or `sku` "
    "(not both, and at least one is required)."
)


@router.get(
    "",
    response_model=InventoryListResponse,
    summary="List on-hand inventory",
    description=(
        "Paginated stock rows (product × warehouse). "
        "Optional filters: warehouse_code, product_id, sku, q, low_stock_only. "
        "product_id and sku filters are independent optional filters (not XOR)."
    ),
)
def list_inventories(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("inventory.list"))],
    warehouse_code: Annotated[str | None, Query(max_length=30)] = None,
    product_id: Annotated[
        UUID | None,
        Query(description="Optional filter by product UUID."),
    ] = None,
    sku: Annotated[
        str | None,
        Query(max_length=100, description="Optional filter by exact SKU."),
    ] = None,
    q: Annotated[str | None, Query(max_length=255)] = None,
    low_stock_only: Annotated[bool | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return inventory_service.list_inventories(
        db,
        current,
        warehouse_code=warehouse_code,
        product_id=product_id,
        sku=sku,
        q=q,
        low_stock_only=low_stock_only,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/transfers",
    response_model=StockTransferListResponse,
    summary="List stock transfers",
)
def list_transfers(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("inventory.list"))],
    source_warehouse_code: Annotated[str | None, Query(max_length=30)] = None,
    destination_warehouse_code: Annotated[str | None, Query(max_length=30)] = None,
    reference_number: Annotated[str | None, Query(max_length=100)] = None,
    date_from: Annotated[datetime | None, Query()] = None,
    date_to: Annotated[datetime | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return inventory_service.list_transfers(
        db,
        current,
        source_warehouse_code=source_warehouse_code,
        destination_warehouse_code=destination_warehouse_code,
        reference_number=reference_number,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/transfers",
    response_model=StockTransferResponse,
    status_code=201,
    summary="Create stock transfer",
    description=(
        "Move stock from source to destination warehouse. "
        + _PRODUCT_ID_OR_SKU
        + " Apply that rule on **each** item in `items`."
    ),
)
def create_transfer(
    payload: StockTransferCreateRequest,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("inventory.transfer"))],
):
    return inventory_service.create_transfer(db, current, payload)


@router.get(
    "/transfers/{transfer_id}",
    response_model=StockTransferResponse,
    summary="Get transfer detail",
)
def get_transfer(
    transfer_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("inventory.view"))],
):
    return inventory_service.get_transfer(db, current, transfer_id)


@router.post(
    "/stock-in",
    response_model=StockMutationResponse,
    status_code=201,
    summary="Stock-in",
    description="Receive goods (increase stock). " + _PRODUCT_ID_OR_SKU,
)
def stock_in(
    payload: StockInRequest,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("inventory.stock_in"))],
):
    return inventory_service.stock_in(db, current, payload)


@router.post(
    "/stock-out",
    response_model=StockMutationResponse,
    summary="Stock-out",
    description="Issue/consume goods (decrease stock). " + _PRODUCT_ID_OR_SKU,
)
def stock_out(
    payload: StockOutRequest,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("inventory.stock_out"))],
):
    return inventory_service.stock_out(db, current, payload)


@router.post(
    "/adjust",
    response_model=StockMutationResponse,
    summary="Stock adjustment",
    description=(
        "Signed delta correction; `reason` is required. " + _PRODUCT_ID_OR_SKU
    ),
)
def adjust_stock(
    payload: StockAdjustRequest,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("inventory.adjust"))],
):
    return inventory_service.adjust_stock(db, current, payload)


@router.get(
    "/{inventory_id}",
    response_model=InventoryResponse,
    summary="Get inventory row",
)
def get_inventory(
    inventory_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("inventory.view"))],
):
    return inventory_service.get_inventory(db, current, inventory_id)
