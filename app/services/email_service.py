"""Thin SMTP helper used only by forgot-password (not a notification platform)."""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

from app.core.config import settings

logger = logging.getLogger(__name__)


class EmailSendError(Exception):
    """Raised when SMTP is configured but the message could not be sent."""


def send_password_reset_email(*, to_email: str, reset_token: str) -> None:
    """Send the reset token (or link) to the user. Caller must have SMTP configured."""
    if not settings.smtp_configured:
        raise EmailSendError("SMTP is not configured.")

    host = (settings.smtp_host or "").strip()
    from_addr = (settings.smtp_from or "").strip()
    expires = settings.password_reset_expire_minutes

    base = (settings.password_reset_base_url or "").strip().rstrip("/")
    if base:
        body = (
            "You requested a password reset.\n\n"
            f"Open this link within {expires} minutes:\n"
            f"{base}?token={reset_token}\n\n"
            "If you did not request this, ignore this email."
        )
    else:
        body = (
            "You requested a password reset.\n\n"
            f"Use this reset token within {expires} minutes:\n"
            f"{reset_token}\n\n"
            "If you did not request this, ignore this email."
        )

    message = EmailMessage()
    message["Subject"] = "Password reset"
    message["From"] = from_addr
    message["To"] = to_email
    message.set_content(body)

    try:
        with smtplib.SMTP(host, settings.smtp_port, timeout=30) as smtp:
            if settings.smtp_use_tls:
                smtp.starttls()
            user = (settings.smtp_user or "").strip()
            password = settings.smtp_password or ""
            if user:
                smtp.login(user, password)
            smtp.send_message(message)
    except Exception as exc:  # noqa: BLE001 — surface as EmailSendError to API layer
        logger.exception("Failed to send password reset email to %s", to_email)
        raise EmailSendError("Failed to send password reset email.") from exc
