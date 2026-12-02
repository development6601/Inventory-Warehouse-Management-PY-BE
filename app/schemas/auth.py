from __future__ import annotations

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.schemas.common import (
    validate_email_value,
    validate_password_value,
)


class LoginRequest(BaseModel):
    email: EmailStr = Field(max_length=255)
    password: str = Field(min_length=1)

    @field_validator("email", mode="before")
    @classmethod
    def email_rules(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        return validate_email_value(value)

    @field_validator("password")
    @classmethod
    def password_present(cls, value: str) -> str:
        if not (value or "").strip():
            raise ValueError("Password is required.")
        return value


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=20)


class LogoutRequest(BaseModel):
    refresh_token: str = Field(min_length=20)


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def password_rules(cls, value: str) -> str:
        return validate_password_value(value)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr = Field(max_length=255)

    @field_validator("email", mode="before")
    @classmethod
    def email_rules(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        return validate_email_value(value)


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=20)
    new_password: str

    @field_validator("new_password")
    @classmethod
    def password_rules(cls, value: str) -> str:
        return validate_password_value(value)


class ForgotPasswordResponse(BaseModel):
    message: str
    reset_token: str | None = None
    expires_in_minutes: int | None = None
