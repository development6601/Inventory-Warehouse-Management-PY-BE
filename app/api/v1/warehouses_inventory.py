"""Warehouse-scoped inventory listing (Module 3/4 overlap)."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_permission
from app.database.connection import get_db
from app.schemas.inventories import InventoryListResponse
from app.services import inventory_service

router = APIRouter(prefix="/warehouses", tags=["Inventory"])


@router.get("/{warehouse_id}/inventories", response_model=InventoryListResponse)
def list_warehouse_inventories(
    warehouse_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("inventory.list"))],
    q: Annotated[str | None, Query(max_length=255)] = None,
    low_stock_only: Annotated[bool | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return inventory_service.list_warehouse_inventories(
        db,
        current,
        warehouse_id,
        q=q,
        low_stock_only=low_stock_only,
        page=page,
        page_size=page_size,
    )
