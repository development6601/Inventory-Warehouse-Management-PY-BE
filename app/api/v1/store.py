from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_customer_permission, require_permission
from app.database.connection import get_db
from app.schemas.store import (
    StoreProductListResponse,
    StoreProductResponse,
    StoreWarehouseListResponse,
    StoreWarehouseSelectRequest,
    StoreWarehouseSelectResponse,
)
from app.services import store_service

router = APIRouter(prefix="/store", tags=["Store"])


@router.get(
    "/warehouses",
    response_model=StoreWarehouseListResponse,
    summary="List active warehouses (picker)",
)
def list_store_warehouses(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[CurrentUser, Depends(require_permission("store.catalog.view"))],
):
    return store_service.list_warehouses(db)


@router.put(
    "/warehouse",
    response_model=StoreWarehouseSelectResponse,
    summary="Select shopping warehouse",
    description=(
        "Creates or updates the customer's cart warehouse. "
        "Changing warehouse clears existing cart items (no mixing)."
    ),
)
def select_store_warehouse(
    payload: StoreWarehouseSelectRequest,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_customer_permission("cart.manage"))],
):
    return store_service.select_warehouse(db, current, payload)


@router.get(
    "/products",
    response_model=StoreProductListResponse,
    summary="List sellable products",
    description=(
        "Active products with a price and stock > 0 in the warehouse. "
        "`warehouse_id` is optional when the cart already has a warehouse."
    ),
)
def list_store_products(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("store.catalog.view"))],
    warehouse_id: Annotated[UUID | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=255)] = None,
    category_id: Annotated[UUID | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return store_service.list_products(
        db,
        current,
        warehouse_id=warehouse_id,
        q=q,
        category_id=category_id,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/products/{product_id}",
    response_model=StoreProductResponse,
    summary="Get sellable product",
)
def get_store_product(
    product_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("store.catalog.view"))],
    warehouse_id: Annotated[UUID | None, Query()] = None,
):
    return store_service.get_product(
        db,
        current,
        product_id,
        warehouse_id=warehouse_id,
    )
