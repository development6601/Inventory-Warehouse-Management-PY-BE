from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_permission
from app.database.connection import get_db
from app.schemas.role_permissions import (
    RolePermissionsChangeRequest,
    RolePermissionsChangeResponse,
)
from app.services import role_permission_service

router = APIRouter(prefix="/roles", tags=["Role Permissions"])


@router.post(
    "/{role_code}/permissions",
    response_model=RolePermissionsChangeResponse,
    summary="Assign one or more permissions to a role",
    description=(
        "Attach existing catalog permission names to ADMIN, MANAGER, or STAFF. "
        "Already-assigned names are skipped (idempotent). Unknown names → 404."
    ),
)
def assign_role_permissions(
    role_code: str,
    payload: RolePermissionsChangeRequest,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[CurrentUser, Depends(require_permission("permission.manage"))],
):
    return role_permission_service.assign_permissions(db, role_code, payload)


@router.delete(
    "/{role_code}/permissions",
    response_model=RolePermissionsChangeResponse,
    summary="Remove one or more permissions from a role",
    description=(
        "Detach catalog permission names from a role. "
        "Names not currently on the role are skipped. "
        "Cannot remove permission.manage from ADMIN."
    ),
)
def remove_role_permissions(
    role_code: str,
    payload: RolePermissionsChangeRequest,
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[CurrentUser, Depends(require_permission("permission.manage"))],
):
    return role_permission_service.remove_permissions(db, role_code, payload)
