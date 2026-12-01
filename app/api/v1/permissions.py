from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_permission
from app.database.connection import get_db
from app.schemas.role_permissions import PermissionListResponse
from app.services import role_permission_service

router = APIRouter(prefix="/permissions", tags=["Role Permissions"])


@router.get(
    "",
    response_model=PermissionListResponse,
    summary="List permission catalog",
    description=(
        "Full seeded permission catalog, or only permissions assigned to a role "
        "when `role_code` is set (ADMIN / MANAGER / STAFF). "
        "Does not create permissions — catalog is seed/code owned."
    ),
)
def list_permissions(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[CurrentUser, Depends(require_permission("permission.manage"))],
    role_code: Annotated[
        str | None,
        Query(description="If set, only permissions linked to this role."),
    ] = None,
    module: Annotated[
        str | None,
        Query(description="Optional filter by module (e.g. inventory)."),
    ] = None,
):
    return role_permission_service.list_permissions(
        db, role_code=role_code, module=module
    )
