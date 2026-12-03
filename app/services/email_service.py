"""Transactional email via Resend HTTPS API (works on free Render).

SMTP is not used: free Render blocks outbound ports 587/465.
"""

from __future__ import annotations

import html
import logging
from urllib.parse import quote

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

RESEND_EMAILS_URL = "https://api.resend.com/emails"


class EmailSendError(Exception):
    """Raised when email is configured but the message could not be sent."""


def send_email(*, to_email: str, subject: str, html_body: str, text_body: str) -> None:
    """Send one email through Resend over HTTPS (port 443)."""
    if not settings.email_configured:
        raise EmailSendError("Email is not configured (RESEND_API_KEY and EMAIL_FROM).")

    api_key = (settings.resend_api_key or "").strip()
    from_addr = (settings.email_from or "").strip()

    payload = {
        "from": from_addr,
        "to": [to_email],
        "subject": subject,
        "html": html_body,
        "text": text_body,
    }

    try:
        with httpx.Client(timeout=20.0) as client:
            response = client.post(
                RESEND_EMAILS_URL,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
    except httpx.HTTPError as exc:
        logger.exception("Resend request failed for %s", to_email)
        raise EmailSendError(
            f"Failed to send email ({type(exc).__name__}: {exc})."
        ) from exc

    if response.status_code >= 400:
        # Never log API key; body may include provider hints only.
        detail = (response.text or "").strip()[:300]
        logger.error(
            "Resend rejected email to %s status=%s body=%s",
            to_email,
            response.status_code,
            detail,
        )
        raise EmailSendError(
            "Failed to send email via Resend "
            f"(HTTP {response.status_code}). Check RESEND_API_KEY, EMAIL_FROM, "
            "and that the recipient is allowed for your Resend account."
        )


def _reset_link(reset_token: str) -> str:
    base = settings.password_reset_link_base
    if not base:
        raise EmailSendError(
            "FRONTEND_URL is not configured "
            "(needed to build the password-reset link)."
        )
    return f"{base}?token={quote(reset_token, safe='')}"


def send_password_reset_email(*, to_email: str, reset_token: str) -> None:
    """Email a time-limited reset link. Never log the plain token."""
    link = _reset_link(reset_token)
    expires = settings.password_reset_expire_minutes
    app = html.escape(settings.app_name)
    safe_link = html.escape(link, quote=True)

    text_body = (
        f"You requested a password reset for {settings.app_name}.\n\n"
        f"Open this link to choose a new password (valid for {expires} minutes):\n"
        f"{link}\n\n"
        "If you did not request this, you can ignore this email. "
        "Do not share this link with anyone.\n"
    )

    html_body = f"""\
<!DOCTYPE html>
<html>
<body style="font-family: system-ui, sans-serif; color: #111; line-height: 1.5;">
  <h2 style="margin-bottom: 0.5rem;">Reset your password</h2>
  <p>We received a request to reset your password for <strong>{app}</strong>.</p>
  <p>
    <a href="{safe_link}"
       style="display: inline-block; padding: 0.65rem 1rem; background: #111;
              color: #fff; text-decoration: none; border-radius: 4px;">
      Reset password
    </a>
  </p>
  <p style="color: #444; font-size: 0.95rem;">
    This link expires in <strong>{expires} minutes</strong>.
  </p>
  <p style="color: #666; font-size: 0.9rem;">
    If the button does not work, copy and paste this URL into your browser:<br/>
    <span style="word-break: break-all;">{safe_link}</span>
  </p>
  <p style="color: #666; font-size: 0.9rem;">
    If you did not request a reset, you can ignore this email.
  </p>
</body>
</html>
"""

    send_email(
        to_email=to_email,
        subject=f"Reset your {settings.app_name} password",
        html_body=html_body,
        text_body=text_body,
    )


def send_password_changed_email(*, to_email: str) -> None:
    """Notify the user that their password was changed successfully."""
    app = html.escape(settings.app_name)
    text_body = (
        f"Your {settings.app_name} password was changed successfully.\n\n"
        "If you did not make this change, reset your password again immediately "
        "and contact your administrator.\n"
    )
    html_body = f"""\
<!DOCTYPE html>
<html>
<body style="font-family: system-ui, sans-serif; color: #111; line-height: 1.5;">
  <h2 style="margin-bottom: 0.5rem;">Password changed</h2>
  <p>Your <strong>{app}</strong> password was changed successfully.</p>
  <p style="color: #666; font-size: 0.9rem;">
    If you did not make this change, use forgot-password again and contact your
    administrator.
  </p>
</body>
</html>
"""
    send_email(
        to_email=to_email,
        subject=f"Your {settings.app_name} password was changed",
        html_body=html_body,
        text_body=text_body,
    )
