from __future__ import annotations

import re
from datetime import date, datetime
from urllib.parse import urlparse
from uuid import UUID

from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


# At least 8 chars, one uppercase, one lowercase, one digit, one special character
PASSWORD_PATTERN = re.compile(
    r"^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[^A-Za-z0-9]).{8,}$"
)

# Obvious non-image document pages (light guard only)
NON_IMAGE_PAGE_PATTERN = re.compile(
    r"\.(html?|php|aspx?)(/|$|\?)",
    re.IGNORECASE,
)


def validate_password_value(value: str) -> str:
    if not (value or "").strip():
        raise ValueError("Password is required.")
    if not PASSWORD_PATTERN.match(value):
        raise ValueError(
            "Password must be at least 8 characters and include "
            "one uppercase letter, one lowercase letter, one number, "
            "and one special character."
        )
    return value


def validate_email_value(value: str) -> str:
    """Normalize and validate email format (not uniqueness — that is DB-side).

    Explicit structure checks run first so missing @ / domain / dot get clear
    messages. Never echoes the submitted value. Returns canonical lowercase.
    """
    from app.core.validation_messages import EMAIL_EXAMPLE, email_format_message

    example = f"(example: {EMAIL_EXAMPLE})"
    cleaned = (value or "").strip()
    if not cleaned:
        raise ValueError("Email is required.")
    if any(ch.isspace() for ch in cleaned):
        raise ValueError(f"Email cannot contain spaces {example}.")

    at_count = cleaned.count("@")
    if at_count == 0:
        raise ValueError(f"Email must include an @ symbol {example}.")
    if at_count > 1:
        raise ValueError(f"Email must contain exactly one @ symbol {example}.")

    local, _, domain = cleaned.partition("@")
    if not local:
        raise ValueError(f"Email must include a name before the @ symbol {example}.")
    if not domain:
        raise ValueError(f"Email must include a domain after the @ symbol {example}.")
    if "." not in domain:
        raise ValueError(
            f"Email domain must include a dot, such as .com {example}."
        )
    if domain.startswith(".") or domain.endswith("."):
        raise ValueError(
            f"Email domain cannot start or end with a dot {example}."
        )
    if ".." in cleaned:
        raise ValueError("Email cannot contain two dots in a row.")

    try:
        result = validate_email(cleaned, check_deliverability=False)
    except EmailNotValidError as exc:
        raise ValueError(email_format_message(str(exc))) from exc
    return result.normalized.lower()


def validate_phone_value(value: str) -> str:
    """Accept local or international (+country) numbers; store a cleaned form.

    International (any country): start with +, then 8–15 digits (E.164-style).
    Local (no +): 10–15 digits. Spaces, dashes, and parentheses are ignored.

    Examples:
    - 9876543210
    - +919876543210
    - +1 202-555-0182
    - +44 7911 123456
    """
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Phone number is required.")

    compact = re.sub(r"[\s\-().]", "", cleaned)
    if compact.startswith("+"):
        digits = compact[1:]
        if not digits.isdigit():
            raise ValueError(
                "Phone number with country code may only contain digits after +."
            )
        if len(digits) < 8 or len(digits) > 15:
            raise ValueError(
                "Phone with country code must have 8 to 15 digits after + "
                "(example: +919876543210)."
            )
        # Country code 1–3 digits; remaining national number at least 6 digits
        if len(digits) < 7:
            raise ValueError("Phone number is too short for the country code.")
        return f"+{digits}"

    digits = re.sub(r"\D", "", compact)
    if not digits.isdigit() or len(digits) < 10 or len(digits) > 15:
        raise ValueError(
            "Phone number must have 10 to 15 digits, or use +country code "
            "(example: 9876543210 or +919876543210)."
        )
    return digits


def validate_image_url_value(value: str) -> str:
    """Accept any http(s) image/CDN URL (extension optional).

    CDNs like ImageKit often omit .png/.jpg in the path, e.g.
    https://ik.imagekit.io/.../soft-drink-thumps-up-can
    """
    cleaned = value.strip()
    if not cleaned.startswith(("http://", "https://")):
        raise ValueError("Image URL must start with http:// or https://.")

    parsed = urlparse(cleaned)
    host = (parsed.netloc or "").strip()
    if not host:
        raise ValueError("Image URL must include a valid host.")

    path = parsed.path or ""
    # Soft reject clear HTML/document pages only — not extension-less CDN paths
    if NON_IMAGE_PAGE_PATTERN.search(path):
        raise ValueError(
            "Image URL must point to an image or CDN file, not a web page."
        )
    return cleaned


class MessageResponse(BaseModel):
    message: str


class WarehouseBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    warehouse_code: str
    name: str
    location: str


class ManagerBrief(BaseModel):
    id: UUID
    name: str
    email: EmailStr
    phone: str


class UserPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    email: EmailStr
    phone: str
    address: str | None = None
    joining_date: date
    role: str
    role_name: str
    is_active: bool
    last_login_at: datetime | None = None
    warehouse_id: UUID | None = None
    warehouse_code: str | None = None
    warehouse: WarehouseBrief | None = None


class TokenUserSummary(BaseModel):
    id: UUID
    name: str
    email: EmailStr
    phone: str
    role: str
    role_name: str
    warehouse_id: UUID | None = None
    warehouse_code: str | None = None
    is_active: bool


class AuthTokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: TokenUserSummary


class AccessTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
