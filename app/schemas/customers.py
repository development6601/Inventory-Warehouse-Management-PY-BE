from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.schemas.common import validate_email_value, validate_password_value, validate_phone_value


class CustomerCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    email: EmailStr = Field(max_length=255)
    phone: str = Field(min_length=7, max_length=20)
    password: str
    address: str = Field(min_length=1, max_length=2000)

    @field_validator("email", mode="before")
    @classmethod
    def email_rules(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        return validate_email_value(value)

    @field_validator("password")
    @classmethod
    def password_rules(cls, value: str) -> str:
        return validate_password_value(value)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Name is required.")
        return cleaned

    @field_validator("phone")
    @classmethod
    def phone_rules(cls, value: str) -> str:
        return validate_phone_value(value)

    @field_validator("address")
    @classmethod
    def strip_address(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("Address is required.")
        return cleaned


class CustomerUpdateRequest(BaseModel):
    """Profile fields only — never role or warehouse."""

    name: str | None = Field(default=None, min_length=1, max_length=150)
    phone: str | None = Field(default=None, min_length=7, max_length=20)
    address: str | None = Field(default=None, min_length=1, max_length=2000)

    @field_validator("name")
    @classmethod
    def strip_optional_name(cls, value: str | None) -> str | None:
        if value is None:
            return value
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Name cannot be blank.")
        return cleaned

    @field_validator("phone")
    @classmethod
    def phone_rules(cls, value: str | None) -> str | None:
        if value is None:
            return value
        return validate_phone_value(value)

    @field_validator("address")
    @classmethod
    def strip_optional_address(cls, value: str | None) -> str | None:
        if value is None:
            return value
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Address cannot be blank.")
        return cleaned


class CustomerStatusRequest(BaseModel):
    is_active: bool


class CustomerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    name: str
    email: EmailStr
    phone: str
    address: str | None = None
    is_active: bool
    stripe_customer_id: str | None = None
    created_at: datetime
    updated_at: datetime


class CustomerListResponse(BaseModel):
    items: list[CustomerResponse]
    total: int
    page: int
    page_size: int


class CustomerStatusResponse(BaseModel):
    id: UUID
    email: EmailStr
    is_active: bool
