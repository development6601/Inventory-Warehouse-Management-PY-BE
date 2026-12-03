from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_current_user
from app.core.rate_limit import limiter
from app.database.connection import get_db
from app.schemas.auth import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    ResetPasswordRequest,
)
from app.schemas.common import (
    AccessTokenResponse,
    AuthTokenResponse,
    MessageResponse,
)
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["Auth"])


@router.post(
    "/login",
    response_model=AuthTokenResponse,
    summary="Login",
)
@limiter.limit("5/minute")
def login(
    request: Request,
    payload: LoginRequest,
    db: Annotated[Session, Depends(get_db)],
):
    return auth_service.login_user(db, payload)


@router.post(
    "/refresh",
    response_model=AccessTokenResponse,
    summary="Refresh access token",
    description=(
        "Rotates the session: returns a new access_token and a new "
        "refresh_token. Clients must store the new refresh_token."
    ),
)
@limiter.limit("30/minute")
def refresh(
    request: Request,
    payload: RefreshRequest,
    db: Annotated[Session, Depends(get_db)],
):
    return auth_service.refresh_access_token(db, payload.refresh_token)


@router.post(
    "/logout",
    response_model=MessageResponse,
    summary="Logout",
)
def logout(
    payload: LogoutRequest,
    current: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    return auth_service.logout_user(db, current.id, payload.refresh_token)


@router.post(
    "/change-password",
    response_model=AuthTokenResponse,
    summary="Change password",
    description=(
        "Updates the password, revokes existing refresh tokens, and returns "
        "a new access + refresh token pair."
    ),
)
def change_password(
    payload: ChangePasswordRequest,
    current: Annotated[CurrentUser, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
):
    return auth_service.change_password(db, current.user, payload)


@router.post(
    "/forgot-password",
    response_model=ForgotPasswordResponse,
    summary="Forgot password",
    description=(
        "Always returns the same message. When an account exists, emails a "
        "time-limited link to {FRONTEND_URL}/reset-password?token=... via Resend. "
        "Never returns a reset token in JSON."
    ),
)
@limiter.limit("3/minute")
def forgot_password(
    request: Request,
    payload: ForgotPasswordRequest,
    db: Annotated[Session, Depends(get_db)],
):
    return auth_service.forgot_password(db, str(payload.email))


@router.post(
    "/reset-password",
    response_model=MessageResponse,
    summary="Reset password",
)
@limiter.limit("5/minute")
def reset_password(
    request: Request,
    payload: ResetPasswordRequest,
    db: Annotated[Session, Depends(get_db)],
):
    return auth_service.reset_password(db, payload)
