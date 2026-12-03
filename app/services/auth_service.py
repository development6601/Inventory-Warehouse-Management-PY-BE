from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, joinedload

from app.core.config import settings
from app.core.security import (
    access_token_expires_in_seconds,
    create_access_token,
    generate_password_reset_token,
    generate_refresh_token,
    hash_password,
    hash_token,
    verify_password,
)
from app.models import PasswordResetToken, RefreshToken, User, UserWarehouse
from app.models.constants import RoleCode
from app.schemas.auth import (
    ChangePasswordRequest,
    ForgotPasswordResponse,
    LoginRequest,
    ResetPasswordRequest,
)
from app.schemas.common import AuthTokenResponse, AccessTokenResponse, MessageResponse
from app.services.user_serializers import serialize_token_user

logger = logging.getLogger(__name__)


def _load_user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(
        select(User)
        .where(func.lower(User.email) == email.lower())
        .options(
            joinedload(User.role),
            joinedload(User.warehouse_assignment).joinedload(
                UserWarehouse.warehouse
            ),
        )
    )


def _load_user_by_id(db: Session, user_id: UUID) -> User | None:
    return db.scalar(
        select(User)
        .where(User.id == user_id)
        .options(
            joinedload(User.role),
            joinedload(User.warehouse_assignment).joinedload(
                UserWarehouse.warehouse
            ),
        )
    )


def _warehouse_id_for(user: User) -> UUID | None:
    if user.warehouse_assignment is None:
        return None
    return user.warehouse_assignment.warehouse_id


def _issue_tokens(db: Session, user: User) -> AuthTokenResponse:
    """Issue access (24h) + new refresh (~6 months). Used by login / change-password."""
    warehouse_id = _warehouse_id_for(user)
    access = create_access_token(
        user_id=user.id,
        role_code=user.role.code,
        warehouse_id=warehouse_id,
        token_version=int(user.token_version or 0),
    )
    refresh_plain = generate_refresh_token()
    refresh_row = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(refresh_plain),
        expires_at=datetime.now(timezone.utc)
        + timedelta(days=settings.refresh_token_expire_days),
    )
    db.add(refresh_row)
    db.commit()
    return AuthTokenResponse(
        access_token=access,
        refresh_token=refresh_plain,
        expires_in=access_token_expires_in_seconds(),
        user=serialize_token_user(user),
    )


def _revoke_all_active_refresh_tokens(db: Session, user_id: UUID) -> None:
    """Force every device for this user to log in again."""
    db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.user_id == user_id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=datetime.now(timezone.utc))
    )


def login_user(db: Session, payload: LoginRequest) -> AuthTokenResponse:
    user = _load_user_by_email(db, str(payload.email))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "This account has been deactivated. "
                "Please contact your administrator."
            ),
        )

    # Manager/Staff must always have a warehouse (Admin may have none).
    if user.role.code in (RoleCode.MANAGER, RoleCode.STAFF):
        if user.warehouse_assignment is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "This account has no warehouse assignment. "
                    "Please contact your administrator."
                ),
            )

    user.last_login_at = datetime.now(timezone.utc)
    db.add(user)
    db.commit()
    user = _load_user_by_id(db, user.id)
    assert user is not None
    return _issue_tokens(db, user)


def refresh_access_token(db: Session, refresh_token: str) -> AccessTokenResponse:
    """Rotate session tokens: invalidate used refresh, return new access + refresh."""
    now = datetime.now(timezone.utc)

    # 1) Hash the incoming plain refresh (DB stores hashes only).
    token_hash = hash_token(refresh_token)

    # 2) Lock the matching row so two parallel refreshes with the same token
    #    cannot both succeed and mint two valid sessions.
    token_row = db.scalar(
        select(RefreshToken)
        .where(RefreshToken.token_hash == token_hash)
        .with_for_update()
    )

    # 3) Unknown / expired → plain 401 (no user to target).
    if token_row is None or token_row.expires_at <= now:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token.",
        )

    # 4) Already revoked → likely stolen or stale client reuse after rotation.
    #    Kill every active refresh for this user, then 401.
    if token_row.revoked_at is not None:
        _revoke_all_active_refresh_tokens(db, token_row.user_id)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token.",
        )

    user = _load_user_by_id(db, token_row.user_id)
    if user is None or not user.is_active:
        token_row.revoked_at = now
        db.add(token_row)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unable to refresh session. Please sign in again.",
        )

    # 5) Happy path — revoke used ticket, issue new refresh + new access.
    token_row.revoked_at = now
    db.add(token_row)

    new_refresh_plain = generate_refresh_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_token(new_refresh_plain),
            expires_at=now
            + timedelta(days=settings.refresh_token_expire_days),
        )
    )

    access = create_access_token(
        user_id=user.id,
        role_code=user.role.code,
        warehouse_id=_warehouse_id_for(user),
        token_version=int(user.token_version or 0),
    )
    db.commit()

    return AccessTokenResponse(
        access_token=access,
        refresh_token=new_refresh_plain,
        expires_in=access_token_expires_in_seconds(),
    )


def logout_user(db: Session, user_id: UUID, refresh_token: str) -> MessageResponse:
    token_row = db.scalar(
        select(RefreshToken).where(
            RefreshToken.token_hash == hash_token(refresh_token),
            RefreshToken.user_id == user_id,
        )
    )
    if token_row is not None and token_row.revoked_at is None:
        token_row.revoked_at = datetime.now(timezone.utc)
        db.add(token_row)
        db.commit()
    return MessageResponse(message="You have been logged out successfully.")


def change_password(
    db: Session,
    user: User,
    payload: ChangePasswordRequest,
) -> AuthTokenResponse:
    if not verify_password(payload.old_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect.",
        )
    if payload.new_password == payload.old_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be different from your current password.",
        )
    user.password_hash = hash_password(payload.new_password)
    # Invalidate any stolen access JWTs immediately (without shortening 24h lifetime).
    user.token_version = int(user.token_version or 0) + 1
    db.add(user)
    db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.user_id == user.id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=datetime.now(timezone.utc))
    )
    db.commit()
    user = _load_user_by_id(db, user.id)
    assert user is not None
    # One-time new refresh + access so this browser stays logged in.
    return _issue_tokens(db, user)


def forgot_password(db: Session, email: str) -> ForgotPasswordResponse:
    """Same message whether or not the email exists (no enumeration).

    Never returns a reset token in JSON. Requires Resend + FRONTEND_URL;
    emails a time-limited link only.
    """
    from app.services.email_service import EmailSendError, send_password_reset_email

    generic_message = (
        "If an account exists with this email, a password reset link has been sent."
    )

    if not settings.email_configured or not settings.password_reset_link_base:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Password reset is not configured on the server "
                "(RESEND_API_KEY, EMAIL_FROM, and FRONTEND_URL required)."
            ),
        )

    user = _load_user_by_email(db, email)
    if user is None:
        return ForgotPasswordResponse(message=generic_message)

    now = datetime.now(timezone.utc)
    # Invalidate unused tokens before issuing a new one.
    db.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
        )
        .values(used_at=now)
    )

    plain = generate_password_reset_token()
    row = PasswordResetToken(
        user_id=user.id,
        token_hash=hash_token(plain),
        expires_at=now + timedelta(minutes=settings.password_reset_expire_minutes),
    )
    db.add(row)
    db.commit()

    try:
        send_password_reset_email(to_email=user.email, reset_token=plain)
    except EmailSendError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc) or "Failed to send password reset email.",
        ) from None

    return ForgotPasswordResponse(message=generic_message)


def reset_password(db: Session, payload: ResetPasswordRequest) -> MessageResponse:
    row = db.scalar(
        select(PasswordResetToken).where(
            PasswordResetToken.token_hash == hash_token(payload.token)
        )
    )
    now = datetime.now(timezone.utc)
    if row is None or row.used_at is not None or row.expires_at <= now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired password reset token.",
        )

    user = db.get(User, row.user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found.",
        )

    user.password_hash = hash_password(payload.new_password)
    user.token_version = int(user.token_version or 0) + 1
    row.used_at = now
    db.add(user)
    db.add(row)
    # Invalidate every unused reset token for this user (not only the one just used).
    db.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.user_id == user.id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    db.commit()

    # Best-effort notice — password change already committed.
    try:
        from app.services.email_service import (
            EmailSendError,
            send_password_changed_email,
        )

        if settings.email_configured:
            send_password_changed_email(to_email=user.email)
    except EmailSendError:
        logger.exception(
            "Password updated but password-changed email failed for user_id=%s",
            user.id,
        )

    return MessageResponse(message="Password has been reset successfully.")
