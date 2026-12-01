"""Admin role ↔ permission link management (existing tables only).

Catalog rows stay seed-owned. These helpers only insert/delete `role_permissions`
and list the catalog (optionally filtered to a role).
"""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import Permission, Role, RolePermission
from app.models.constants import RoleCode
from app.schemas.role_permissions import (
    PermissionItem,
    PermissionListResponse,
    RolePermissionsChangeRequest,
    RolePermissionsChangeResponse,
)

# Gate permission that must stay on ADMIN so Admins cannot lock themselves out
_ADMIN_REQUIRED_PERMISSION = "permission.manage"
_SYSTEM_ROLE_CODES = {RoleCode.ADMIN, RoleCode.MANAGER, RoleCode.STAFF}


def _get_role_or_404(db: Session, role_code: str) -> Role:
    code = role_code.strip().upper()
    if code not in _SYSTEM_ROLE_CODES:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Role '{role_code}' was not found.",
        )
    role = db.scalar(select(Role).where(Role.code == code))
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Role '{code}' was not found.",
        )
    return role


def _permission_names_for_role(db: Session, role_id) -> list[str]:
    rows = db.scalars(
        select(Permission.name)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(RolePermission.role_id == role_id)
        .order_by(Permission.module, Permission.action, Permission.name)
    ).all()
    return list(rows)


def _load_permissions_by_name(
    db: Session, names: list[str]
) -> dict[str, Permission]:
    """Load catalog rows; 404 if any requested name is missing (no partial writes)."""
    found = {
        p.name: p
        for p in db.scalars(
            select(Permission).where(Permission.name.in_(names))
        ).all()
    }
    missing = [name for name in names if name not in found]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                "Unknown permission name(s): "
                + ", ".join(missing)
                + ". Permissions are created by seed/code, not by this API."
            ),
        )
    return found


def list_permissions(
    db: Session,
    *,
    role_code: str | None = None,
    module: str | None = None,
) -> PermissionListResponse:
    """Full catalog, or only permissions currently linked to `role_code`."""
    echoed_role: str | None = None
    stmt = select(Permission).order_by(
        Permission.module, Permission.action, Permission.name
    )

    if role_code is not None and role_code.strip():
        role = _get_role_or_404(db, role_code)
        echoed_role = role.code
        stmt = (
            select(Permission)
            .join(RolePermission, RolePermission.permission_id == Permission.id)
            .where(RolePermission.role_id == role.id)
            .order_by(Permission.module, Permission.action, Permission.name)
        )

    if module is not None and module.strip():
        stmt = stmt.where(Permission.module == module.strip().lower())

    rows = db.scalars(stmt).all()
    items = [
        PermissionItem(
            name=p.name,
            module=p.module,
            action=p.action,
            description=p.description,
        )
        for p in rows
    ]
    return PermissionListResponse(
        items=items,
        total=len(items),
        role_code=echoed_role,
    )


def assign_permissions(
    db: Session,
    role_code: str,
    payload: RolePermissionsChangeRequest,
) -> RolePermissionsChangeResponse:
    role = _get_role_or_404(db, role_code)
    by_name = _load_permissions_by_name(db, payload.permissions)

    # Existing links for this role (for idempotent skips)
    existing_ids = {
        rp.permission_id
        for rp in db.scalars(
            select(RolePermission).where(RolePermission.role_id == role.id)
        ).all()
    }

    added: list[str] = []
    already_assigned: list[str] = []
    for name in payload.permissions:
        permission = by_name[name]
        if permission.id in existing_ids:
            already_assigned.append(name)
            continue
        db.add(
            RolePermission(role_id=role.id, permission_id=permission.id)
        )
        added.append(name)
        existing_ids.add(permission.id)

    db.commit()
    return RolePermissionsChangeResponse(
        role_code=role.code,
        permissions=_permission_names_for_role(db, role.id),
        added=added,
        already_assigned=already_assigned,
    )


def remove_permissions(
    db: Session,
    role_code: str,
    payload: RolePermissionsChangeRequest,
) -> RolePermissionsChangeResponse:
    role = _get_role_or_404(db, role_code)
    by_name = _load_permissions_by_name(db, payload.permissions)

    # Prevent Admin lockout of the role-permission admin APIs themselves
    if role.code == RoleCode.ADMIN and _ADMIN_REQUIRED_PERMISSION in payload.permissions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Cannot remove {_ADMIN_REQUIRED_PERMISSION} from ADMIN "
                "(would lock Admins out of role-permission management)."
            ),
        )

    links = db.scalars(
        select(RolePermission)
        .where(RolePermission.role_id == role.id)
        .options(joinedload(RolePermission.permission))
    ).all()
    by_permission_id = {link.permission_id: link for link in links}

    removed: list[str] = []
    not_assigned: list[str] = []
    for name in payload.permissions:
        permission = by_name[name]
        link = by_permission_id.get(permission.id)
        if link is None:
            not_assigned.append(name)
            continue
        db.delete(link)
        removed.append(name)

    db.commit()
    return RolePermissionsChangeResponse(
        role_code=role.code,
        permissions=_permission_names_for_role(db, role.id),
        removed=removed,
        not_assigned=not_assigned,
    )
