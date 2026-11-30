from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_permission
from app.database.connection import get_db
from app.schemas.common import MessageResponse
from app.schemas.warehouses import (
    AssignUserRequest,
    AssignedUserResponse,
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
    description="Admin only. Creates a warehouse with an auto-generated code (W1, W2, …).",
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
    description="Admin sees all warehouses. Manager/Staff see only their assigned warehouse.",
)
def list_warehouses(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("warehouse.list"))],
):
    return warehouse_service.list_warehouses(db, current)


@router.get(
    "/{warehouse_id}",
    response_model=WarehouseResponse,
    summary="Get warehouse",
    description="Returns warehouse detail including active managers.",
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
    description="Admin only. Updates name and/or location. Staff membership is managed via assign/unassign.",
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
    description="Admin only. Inactive warehouses cannot receive new user assignments.",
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


@router.post(
    "/{warehouse_id}/assign",
    response_model=AssignedUserResponse,
    summary="Add user to warehouse (assign)",
    description=(
        "Adds an existing user to this warehouse (one warehouse per user).\n\n"
        "**Identity:** send exactly one of `user_id` or `email` (not both).\n\n"
        "**Role (optional):** omit `role` to keep the user's current STAFF/MANAGER role "
        "(defaults to STAFF if their current role is not assignable). "
        "Pass `MANAGER` or `STAFF` only when Admin wants to change the role.\n\n"
        "**Managers** may only assign to their own warehouse and only as STAFF "
        "(omitted role is treated as STAFF).\n\n"
        "If the user is already on another warehouse, remove them there first (409)."
    ),
)
def assign_user(
    warehouse_id: UUID,
    payload: AssignUserRequest,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[
        CurrentUser,
        Depends(require_permission("user.assign_warehouse")),
    ],
):
    return warehouse_service.assign_user(db, current, warehouse_id, payload)


@router.delete(
    "/{warehouse_id}/assign/{user_id}",
    response_model=MessageResponse,
    summary="Remove user from warehouse (unassign)",
    description=(
        "Removes the warehouse assignment only; the user's role is not changed. "
        "If you remove a Manager, they remain MANAGER with no warehouse until an "
        "Admin reassigns them or changes their role under Users. "
        "Managers may only remove Staff from their own warehouse."
    ),
)
def unassign_user(
    warehouse_id: UUID,
    user_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[
        CurrentUser,
        Depends(require_permission("user.assign_warehouse")),
    ],
):
    return warehouse_service.unassign_user(db, current, warehouse_id, user_id)


@router.get(
    "/{warehouse_id}/users",
    response_model=WarehouseUsersResponse,
    summary="List active users in warehouse",
    description=(
        "Returns active members of this warehouse only. "
        "Deactivated users keep their assignment record but are hidden here."
    ),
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
