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
    summary="List permissions",
)
def list_permissions(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[CurrentUser, Depends(require_permission("permission.manage"))],
    role_code: Annotated[str | None, Query(max_length=30)] = None,
    module: Annotated[str | None, Query(max_length=50)] = None,
    q: Annotated[str | None, Query(max_length=255)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return role_permission_service.list_permissions(
        db,
        role_code=role_code,
        module=module,
        q=q,
        page=page,
        page_size=page_size,
    )
