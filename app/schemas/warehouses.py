from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from app.schemas.common import ManagerBrief, validate_email_value


class WarehouseCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    location: str = Field(min_length=1)


class WarehouseUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    location: str | None = Field(default=None, min_length=1)


class WarehouseStatusRequest(BaseModel):
    is_active: bool


class WarehouseResponse(BaseModel):
    id: UUID
    warehouse_code: str
    name: str
    location: str
    is_active: bool
    managers: list[ManagerBrief] = []
    created_at: datetime
    updated_at: datetime


class WarehouseListItem(BaseModel):
    id: UUID
    warehouse_code: str
    name: str
    location: str
    is_active: bool
    managers_count: int = 0


class WarehouseListResponse(BaseModel):
    items: list[WarehouseListItem]
    total: int


class AssignUserRequest(BaseModel):
    """Identify the user with exactly one of user_id or email.

    Role is optional: omit to keep the user's current STAFF/MANAGER role
    (defaults to STAFF when the current role is not assignable).
    Pass role only when Admin wants to change it. Managers may only use STAFF.
    """

    role: str | None = Field(
        default=None,
        max_length=30,
        description=(
            "Optional. Omit to keep the user's existing role (STAFF/MANAGER). "
            "Send MANAGER or STAFF only when changing role. "
            "Managers may only assign STAFF."
        ),
    )
    user_id: UUID | None = Field(
        default=None,
        description="User UUID. Provide this OR email, not both.",
    )
    email: str | None = Field(
        default=None,
        max_length=255,
        description="User email (e.g. Manager add-by-email). Provide this OR user_id, not both.",
    )

    @field_validator("role")
    @classmethod
    def normalize_role(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        return cleaned or None

    @field_validator("email")
    @classmethod
    def email_rules(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_email_value(value)

    @model_validator(mode="after")
    def require_user_identity(self) -> AssignUserRequest:
        if self.user_id is None and self.email is None:
            raise ValueError("Either user_id or email is required.")
        if self.user_id is not None and self.email is not None:
            raise ValueError("Provide only one of user_id or email.")
        return self


class AssignedUserResponse(BaseModel):
    message: str
    user: dict


class WarehouseUserItem(BaseModel):
    id: UUID
    name: str
    email: EmailStr
    phone: str
    role: str


class WarehouseUsersResponse(BaseModel):
    items: list[WarehouseUserItem]
    total: int
