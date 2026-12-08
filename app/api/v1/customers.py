from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_current_user, require_permission
from app.database.connection import get_db
from app.models.constants import RoleCode
from app.schemas.customers import (
    CustomerCreateRequest,
    CustomerListResponse,
    CustomerResponse,
    CustomerStatusRequest,
    CustomerStatusResponse,
    CustomerUpdateRequest,
)
from app.services import customer_service

router = APIRouter(prefix="/customers", tags=["Customers"])


@router.post(
    "",
    response_model=CustomerResponse,
    status_code=201,
    summary="Create customer",
    description="Staff with customer.create. No public self-register.",
)
def create_customer(
    payload: CustomerCreateRequest,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[CurrentUser, Depends(require_permission("customer.create"))],
):
    return customer_service.create_customer(db, payload)


@router.get(
    "",
    response_model=CustomerListResponse,
    summary="List customers",
)
def list_customers(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[CurrentUser, Depends(require_permission("customer.list"))],
    q: Annotated[str | None, Query(max_length=255)] = None,
    is_active: Annotated[bool | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return customer_service.list_customers(
        db,
        q=q,
        is_active=is_active,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/me",
    response_model=CustomerResponse,
    summary="Current customer profile",
)
def get_me(
    current: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    if current.role_code != RoleCode.CUSTOMER:
        from fastapi import HTTPException, status

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only customer accounts can use this endpoint.",
        )
    customer = customer_service.get_customer_for_user(db, current.id)
    return customer_service.serialize_customer(customer, include_stripe_ids=False)


@router.patch(
    "/me",
    response_model=CustomerResponse,
    summary="Update own customer profile",
)
def update_me(
    payload: CustomerUpdateRequest,
    current: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    if current.role_code != RoleCode.CUSTOMER:
        from fastapi import HTTPException, status

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only customer accounts can use this endpoint.",
        )
    return customer_service.update_me(db, current.id, payload)


@router.get(
    "/{customer_id}",
    response_model=CustomerResponse,
    summary="Get customer",
)
def get_customer(
    customer_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[CurrentUser, Depends(require_permission("customer.view"))],
):
    return customer_service.get_customer(db, customer_id)


@router.patch(
    "/{customer_id}",
    response_model=CustomerResponse,
    summary="Update customer",
)
def update_customer(
    customer_id: UUID,
    payload: CustomerUpdateRequest,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[CurrentUser, Depends(require_permission("customer.update"))],
):
    return customer_service.update_customer(db, customer_id, payload)


@router.patch(
    "/{customer_id}/status",
    response_model=CustomerStatusResponse,
    summary="Activate or deactivate customer",
)
def set_customer_status(
    customer_id: UUID,
    payload: CustomerStatusRequest,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[CurrentUser, Depends(require_permission("customer.activate"))],
):
    return customer_service.set_customer_status(
        db,
        customer_id,
        is_active=payload.is_active,
    )
