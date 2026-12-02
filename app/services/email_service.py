"""Thin SMTP helper used only by forgot-password (not a notification platform)."""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage
from urllib.parse import quote

from app.core.config import settings

logger = logging.getLogger(__name__)


class EmailSendError(Exception):
    """Raised when SMTP is configured but the message could not be sent."""


def _smtp_password() -> str:
    # Gmail app passwords are often pasted with spaces; either form is accepted.
    return (settings.smtp_password or "").replace(" ", "")


def send_password_reset_email(*, to_email: str, reset_token: str) -> None:
    """Email a time-limited reset link. Never includes a bare token without the link."""
    if not settings.smtp_configured:
        raise EmailSendError("SMTP is not configured.")

    host = (settings.smtp_host or "").strip()
    from_addr = (settings.smtp_from or "").strip()
    base = (settings.password_reset_base_url or "").strip().rstrip("/")
    if not base:
        raise EmailSendError("PASSWORD_RESET_BASE_URL is not configured.")

    expires = settings.password_reset_expire_minutes
    link = f"{base}?token={quote(reset_token, safe='')}"

    body = (
        "You requested a password reset for your Inventory Works account.\n\n"
        f"Open this link to choose a new password (valid for {expires} minutes):\n"
        f"{link}\n\n"
        "That page is served by the API. After you set a new password, sign in as usual "
        "(Swagger Login or your client).\n\n"
        "API / Swagger alternative: copy the token value from the link (after token=) and "
        "call POST /api/v1/auth/reset-password with JSON "
        '{"token":"<paste>","new_password":"<your new password>"}.\n\n'
        "If you did not request this, you can ignore this email. "
        "Do not share this link with anyone.\n"
    )

    message = EmailMessage()
    message["Subject"] = "Reset your Inventory Works password"
    message["From"] = from_addr
    message["To"] = to_email
    message.set_content(body)

    user = (settings.smtp_user or "").strip()
    password = _smtp_password()

    try:
        _send_via_smtp(host=host, message=message, user=user, password=password)
    except Exception as exc:  # noqa: BLE001 — surface as EmailSendError to API layer
        logger.exception("Failed to send password reset email to %s", to_email)
        raise EmailSendError("Failed to send password reset email.") from exc


def _send_via_smtp(
    *,
    host: str,
    message: EmailMessage,
    user: str,
    password: str,
) -> None:
    """Prefer STARTTLS on configured port; fall back to SMTP_SSL :465 for Gmail/cloud hosts."""
    port = settings.smtp_port
    last_error: Exception | None = None

    try:
        with smtplib.SMTP(host, port, timeout=30) as smtp:
            if settings.smtp_use_tls:
                smtp.starttls()
            if user:
                smtp.login(user, password)
            smtp.send_message(message)
        return
    except Exception as exc:  # noqa: BLE001
        last_error = exc
        logger.warning(
            "SMTP STARTTLS send failed on %s:%s (%s); trying SSL 465",
            host,
            port,
            type(exc).__name__,
        )

    try:
        with smtplib.SMTP_SSL(host, 465, timeout=30) as smtp:
            if user:
                smtp.login(user, password)
            smtp.send_message(message)
        return
    except Exception as exc:  # noqa: BLE001
        last_error = exc

    assert last_error is not None
    raise last_error
