from __future__ import annotations

import re
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.deps import CurrentUser
from app.models import Role, User, UserWarehouse, Warehouse
from app.models.constants import RoleCode
from app.schemas.common import ManagerBrief
from app.schemas.warehouses import (
    WarehouseCreateRequest,
    WarehouseListItem,
    WarehouseListResponse,
    WarehouseResponse,
    WarehouseUpdateRequest,
    WarehouseUserItem,
    WarehouseUsersResponse,
)


def _next_warehouse_code(db: Session) -> str:
    codes = db.scalars(select(Warehouse.warehouse_code)).all()
    max_n = 0
    for code in codes:
        match = re.fullmatch(r"[Ww](\d+)", code.strip())
        if match:
            max_n = max(max_n, int(match.group(1)))
    return f"W{max_n + 1}"


def _managers_for_warehouse(db: Session, warehouse_id: UUID) -> list[ManagerBrief]:
    rows = db.execute(
        select(User)
        .join(UserWarehouse, UserWarehouse.user_id == User.id)
        .join(Role, Role.id == User.role_id)
        .where(
            UserWarehouse.warehouse_id == warehouse_id,
            Role.code == RoleCode.MANAGER,
            User.is_active.is_(True),
        )
        .order_by(User.name)
    ).scalars().all()
    return [
        ManagerBrief(
            id=u.id,
            name=u.name,
            email=u.email,
            phone=u.phone,
        )
        for u in rows
    ]


def _to_warehouse_response(db: Session, warehouse: Warehouse) -> WarehouseResponse:
    return WarehouseResponse(
        id=warehouse.id,
        warehouse_code=warehouse.warehouse_code,
        name=warehouse.name,
        location=warehouse.location,
        is_active=warehouse.is_active,
        managers=_managers_for_warehouse(db, warehouse.id),
        created_at=warehouse.created_at,
        updated_at=warehouse.updated_at,
    )


def _assert_unique_warehouse_name(
    db: Session,
    name: str,
    *,
    exclude_id: UUID | None = None,
) -> None:
    stmt = select(Warehouse).where(func.lower(Warehouse.name) == name.lower())
    if exclude_id is not None:
        stmt = stmt.where(Warehouse.id != exclude_id)
    existing = db.scalar(stmt)
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Warehouse name already exists.",
        )


def create_warehouse(db: Session, payload: WarehouseCreateRequest) -> WarehouseResponse:
    name = payload.name.strip()
    _assert_unique_warehouse_name(db, name)
    warehouse = Warehouse(
        warehouse_code=_next_warehouse_code(db),
        name=name,
        location=payload.location.strip(),
        is_active=True,
    )
    db.add(warehouse)
    db.commit()
    db.refresh(warehouse)
    from app.core.cache import invalidate_after_warehouse_change

    invalidate_after_warehouse_change(warehouse.id)
    return _to_warehouse_response(db, warehouse)


def list_warehouses(
    db: Session,
    current: CurrentUser,
    *,
    q: str | None = None,
    is_active: bool | None = None,
    page: int = 1,
    page_size: int = 20,
) -> WarehouseListResponse:
    filters = []
    if not current.is_admin:
        if current.warehouse_id is None:
            page_size = min(max(page_size, 1), 100)
            return WarehouseListResponse(
                items=[], total=0, page=max(page, 1), page_size=page_size
            )
        filters.append(Warehouse.id == current.warehouse_id)
    if is_active is not None:
        filters.append(Warehouse.is_active.is_(is_active))
    if q:
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Warehouse.warehouse_code.ilike(pattern),
                Warehouse.name.ilike(pattern),
                Warehouse.location.ilike(pattern),
            )
        )

    count_stmt = select(func.count()).select_from(Warehouse)
    if filters:
        count_stmt = count_stmt.where(*filters)
    total = db.scalar(count_stmt) or 0

    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    offset = (page - 1) * page_size

    stmt = select(Warehouse).order_by(Warehouse.warehouse_code).offset(offset).limit(page_size)
    if filters:
        stmt = stmt.where(*filters)

    warehouses = db.scalars(stmt).all()
    items: list[WarehouseListItem] = []
    for wh in warehouses:
        managers_count = db.scalar(
            select(func.count())
            .select_from(UserWarehouse)
            .join(User, User.id == UserWarehouse.user_id)
            .join(Role, Role.id == User.role_id)
            .where(
                UserWarehouse.warehouse_id == wh.id,
                Role.code == RoleCode.MANAGER,
                User.is_active.is_(True),
            )
        )
        items.append(
            WarehouseListItem(
                id=wh.id,
                warehouse_code=wh.warehouse_code,
                name=wh.name,
                location=wh.location,
                is_active=wh.is_active,
                managers_count=managers_count or 0,
            )
        )
    return WarehouseListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )


def get_warehouse(db: Session, current: CurrentUser, warehouse_id: UUID) -> WarehouseResponse:
    warehouse = db.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Warehouse not found.",
        )
    if not current.is_admin and current.warehouse_id != warehouse_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to view this warehouse.",
        )
    return _to_warehouse_response(db, warehouse)


def update_warehouse(
    db: Session,
    warehouse_id: UUID,
    payload: WarehouseUpdateRequest,
) -> WarehouseResponse:
    warehouse = db.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Warehouse not found.",
        )
    if payload.name is not None:
        name = payload.name.strip()
        _assert_unique_warehouse_name(db, name, exclude_id=warehouse.id)
        warehouse.name = name
    if payload.location is not None:
        warehouse.location = payload.location.strip()
    db.add(warehouse)
    db.commit()
    db.refresh(warehouse)
    from app.core.cache import invalidate_after_warehouse_change

    invalidate_after_warehouse_change(warehouse.id)
    return _to_warehouse_response(db, warehouse)


def set_warehouse_status(
    db: Session,
    warehouse_id: UUID,
    is_active: bool,
) -> WarehouseResponse:
    warehouse = db.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Warehouse not found.",
        )
    warehouse.is_active = is_active
    db.add(warehouse)
    db.commit()
    db.refresh(warehouse)
    from app.core.cache import invalidate_after_warehouse_change

    invalidate_after_warehouse_change(warehouse.id)
    return _to_warehouse_response(db, warehouse)


def list_warehouse_users(
    db: Session,
    current: CurrentUser,
    warehouse_id: UUID,
) -> WarehouseUsersResponse:
    warehouse = db.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Warehouse not found.",
        )
    if not current.is_admin and current.warehouse_id != warehouse_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to view users for this warehouse.",
        )

    # Active members only; inactive users keep their assignment row but are hidden here.
    users = db.scalars(
        select(User)
        .join(UserWarehouse, UserWarehouse.user_id == User.id)
        .where(
            UserWarehouse.warehouse_id == warehouse_id,
            User.is_active.is_(True),
        )
        .options(joinedload(User.role))
        .order_by(User.name)
    ).unique().all()

    items = [
        WarehouseUserItem(
            id=u.id,
            name=u.name,
            email=u.email,
            phone=u.phone,
            role=u.role.code,
        )
        for u in users
    ]
    return WarehouseUsersResponse(items=items, total=len(items))
