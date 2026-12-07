from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_current_user, require_permission
from app.database.connection import get_db
from app.schemas.common import MessageResponse, UserPublic
from app.schemas.users import (
    AdminCreateUserRequest,
    AdminSetPasswordRequest,
    AdminUpdateUserRequest,
    UpdateMeRequest,
    UserListResponse,
    UserStatusRequest,
    UserStatusResponse,
)
from app.services import user_service

router = APIRouter(prefix="/users", tags=["Users"])


@router.get(
    "/me",
    response_model=UserPublic,
    summary="Current user profile",
)
def me(
    current: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    return user_service.get_me(db, current.id)


@router.patch(
    "/me",
    response_model=UserPublic,
    summary="Update own profile",
)
def update_me(
    payload: UpdateMeRequest,
    current: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    return user_service.update_me(db, current.user, payload)


@router.post(
    "",
    response_model=UserPublic,
    status_code=201,
    summary="Create user",
    description="Admin only. Manager/Staff require a warehouse.",
)
def create_user(
    payload: AdminCreateUserRequest,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[CurrentUser, Depends(require_permission("user.create"))],
):
    return user_service.admin_create_user(db, payload)


@router.get(
    "",
    response_model=UserListResponse,
    summary="List users",
    description="Admin only.",
)
def list_users(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[CurrentUser, Depends(require_permission("user.list"))],
    q: Annotated[str | None, Query(max_length=255)] = None,
    is_active: Annotated[bool | None, Query()] = None,
    role_code: Annotated[str | None, Query(max_length=30)] = None,
    warehouse_code: Annotated[str | None, Query(max_length=30)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return user_service.list_users(
        db,
        q=q,
        is_active=is_active,
        role_code=role_code,
        warehouse_code=warehouse_code,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{user_id}",
    response_model=UserPublic,
    summary="Get user",
)
def get_user(
    user_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("user.view"))],
):
    return user_service.get_user(db, current, user_id)


@router.patch(
    "/{user_id}",
    response_model=UserPublic,
    summary="Update user",
    description="Admin only. Manager/Staff require a warehouse.",
)
def update_user(
    user_id: UUID,
    payload: AdminUpdateUserRequest,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[CurrentUser, Depends(require_permission("user.update"))],
):
    return user_service.admin_update_user(db, user_id, payload)


@router.post(
    "/{user_id}/set-password",
    response_model=MessageResponse,
    summary="Admin set password",
    description=(
        "Admin only. Sets a new password for Manager, Staff, or Customer accounts. "
        "Cannot target Admin. Invalidates that user's existing sessions."
    ),
)
def set_password(
    user_id: UUID,
    payload: AdminSetPasswordRequest,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[CurrentUser, Depends(require_permission("user.set_password"))],
):
    return user_service.admin_set_password(db, user_id, payload)


@router.patch(
    "/{user_id}/status",
    response_model=UserStatusResponse,
    summary="Activate or deactivate user",
    description="Admin only.",
)
def set_status(
    user_id: UUID,
    payload: UserStatusRequest,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("user.activate"))],
):
    return user_service.set_user_status(db, current, user_id, payload.is_active)
