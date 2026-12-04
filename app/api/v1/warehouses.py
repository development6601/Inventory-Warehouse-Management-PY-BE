from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_permission
from app.database.connection import get_db
from app.schemas.warehouses import (
    WarehouseCreateRequest,
    WarehouseListResponse,
    WarehouseResponse,
    WarehouseStatusRequest,
    WarehouseUpdateRequest,
    WarehouseUsersResponse,
)
from app.services import warehouse_service

router = APIRouter(prefix="/warehouses", tags=["Warehouses"])


@router.post(
    "",
    response_model=WarehouseResponse,
    status_code=201,
    summary="Create warehouse",
    description="Admin only.",
)
def create_warehouse(
    payload: WarehouseCreateRequest,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[CurrentUser, Depends(require_permission("warehouse.create"))],
):
    return warehouse_service.create_warehouse(db, payload)


@router.get(
    "",
    response_model=WarehouseListResponse,
    summary="List warehouses",
)
def list_warehouses(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("warehouse.list"))],
    q: Annotated[str | None, Query(max_length=255)] = None,
    is_active: Annotated[bool | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return warehouse_service.list_warehouses(
        db,
        current,
        q=q,
        is_active=is_active,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{warehouse_id}",
    response_model=WarehouseResponse,
    summary="Get warehouse",
)
def get_warehouse(
    warehouse_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("warehouse.view"))],
):
    return warehouse_service.get_warehouse(db, current, warehouse_id)


@router.patch(
    "/{warehouse_id}",
    response_model=WarehouseResponse,
    summary="Update warehouse",
    description="Admin only.",
)
def update_warehouse(
    warehouse_id: UUID,
    payload: WarehouseUpdateRequest,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[CurrentUser, Depends(require_permission("warehouse.update"))],
):
    return warehouse_service.update_warehouse(db, warehouse_id, payload)


@router.patch(
    "/{warehouse_id}/status",
    response_model=WarehouseResponse,
    summary="Activate or deactivate warehouse",
    description="Admin only.",
)
def set_warehouse_status(
    warehouse_id: UUID,
    payload: WarehouseStatusRequest,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[CurrentUser, Depends(require_permission("warehouse.status"))],
):
    return warehouse_service.set_warehouse_status(
        db,
        warehouse_id,
        payload.is_active,
    )


@router.get(
    "/{warehouse_id}/users",
    response_model=WarehouseUsersResponse,
    summary="List active users in warehouse",
)
def list_warehouse_users(
    warehouse_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[
        CurrentUser,
        Depends(require_permission("warehouse.list_users")),
    ],
):
    return warehouse_service.list_warehouse_users(db, current, warehouse_id)
