from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class PermissionItem(BaseModel):
    name: str
    module: str
    action: str
    description: str | None = None


class PermissionListResponse(BaseModel):
    items: list[PermissionItem]
    total: int
    page: int
    page_size: int
    # Echoes the filter when listing a role's assigned permissions; null for full catalog
    role_code: str | None = None


class RolePermissionsChangeRequest(BaseModel):
    """One or more catalog permission names to assign or remove on a role."""

    permissions: list[str] = Field(min_length=1, max_length=200)

    @field_validator("permissions")
    @classmethod
    def normalize_names(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in value:
            name = raw.strip()
            if not name:
                raise ValueError("Permission names cannot be blank.")
            if name in seen:
                continue
            seen.add(name)
            cleaned.append(name)
        if not cleaned:
            raise ValueError("At least one permission name is required.")
        return cleaned


class RolePermissionsChangeResponse(BaseModel):
    role_code: str
    permissions: list[str]
    added: list[str] = Field(default_factory=list)
    already_assigned: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    not_assigned: list[str] = Field(default_factory=list)
