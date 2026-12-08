"""Thin Stripe API wrapper. DB amounts are INR rupees; Stripe wants paise (×100)."""

from __future__ import annotations

import logging
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import stripe
from fastapi import HTTPException, status

from app.core.config import settings

logger = logging.getLogger(__name__)

CURRENCY = "inr"
STRIPE_NOT_CONFIGURED_DETAIL = (
    "Online payments are not available right now because Stripe is not "
    "configured. Please try again later or contact support."
)


def to_paise(amount: Decimal) -> int:
    """INR rupees (Numeric 14,2) → integer paise for Stripe."""
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def from_paise(paise: int) -> Decimal:
    return (Decimal(paise) / Decimal(100)).quantize(Decimal("0.01"))


def ensure_configured() -> None:
    if not settings.stripe_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=STRIPE_NOT_CONFIGURED_DETAIL,
        )


def _api_key() -> str:
    return (settings.stripe_secret_key or "").strip()


def _stripe_error(exc: stripe.StripeError, action: str) -> HTTPException:
    logger.warning("Stripe error while %s: %s", action, exc)
    user_message = getattr(exc, "user_message", None) or "Payment provider error."
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=f"Could not {action} with the payment provider. {user_message}",
    )


def _stripe_value(obj: Any, key: str, default: Any = None) -> Any:
    """Read a field from a Stripe Object or plain dict (SDK forbids .get on resources)."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    try:
        return obj[key]
    except (KeyError, TypeError):
        return default


def create_customer(*, email: str, name: str, phone: str, customer_id: str) -> str:
    ensure_configured()
    try:
        created = stripe.Customer.create(
            api_key=_api_key(),
            email=email,
            name=name,
            phone=phone,
            metadata={"customer_id": customer_id},
        )
    except stripe.StripeError as exc:
        raise _stripe_error(exc, "create the customer") from exc
    return created["id"]


def create_checkout_session(
    *,
    line_items: list[dict[str, Any]],
    metadata: dict[str, str],
    client_reference_id: str,
    stripe_customer_id: str | None,
    customer_email: str | None,
    idempotency_key: str,
) -> tuple[str, str]:
    """Create a hosted Checkout Session. Returns (session_id, checkout_url)."""
    ensure_configured()
    # Append order_id so the frontend success/cancel pages can poll the right order.
    # {CHECKOUT_SESSION_ID} is replaced by Stripe on redirect.
    success_base = (settings.stripe_success_url or "").strip()
    cancel_base = (settings.stripe_cancel_url or "").strip()
    order_id = (metadata or {}).get("order_id") or ""
    success_url = success_base
    cancel_url = cancel_base
    if order_id and success_base:
        sep = "&" if "?" in success_base else "?"
        success_url = (
            f"{success_base}{sep}order_id={order_id}"
            f"&session_id={{CHECKOUT_SESSION_ID}}"
        )
    if order_id and cancel_base:
        sep = "&" if "?" in cancel_base else "?"
        cancel_url = f"{cancel_base}{sep}order_id={order_id}"

    params: dict[str, Any] = {
        "api_key": _api_key(),
        "mode": "payment",
        "line_items": line_items,
        "metadata": metadata,
        "client_reference_id": client_reference_id,
        "payment_intent_data": {"metadata": metadata},
        "success_url": success_url,
        "cancel_url": cancel_url,
        "idempotency_key": idempotency_key,
    }
    if stripe_customer_id:
        params["customer"] = stripe_customer_id
    elif customer_email:
        params["customer_email"] = customer_email

    try:
        session = stripe.checkout.Session.create(**params)
    except stripe.StripeError as exc:
        raise _stripe_error(exc, "start checkout") from exc

    session_id = _stripe_value(session, "id")
    url = _stripe_value(session, "url")
    if not session_id or not url:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The payment provider did not return a checkout link. Please try again.",
        )
    return str(session_id), str(url)


def retrieve_checkout_session(session_id: str) -> dict[str, Any]:
    """Fetch current Checkout Session state from Stripe."""
    ensure_configured()
    try:
        session = stripe.checkout.Session.retrieve(session_id, api_key=_api_key())
    except stripe.StripeError as exc:
        raise _stripe_error(exc, "load the checkout session") from exc
    if hasattr(session, "to_dict"):
        return session.to_dict()
    return dict(session)


def checkout_session_is_open(session: dict[str, Any]) -> bool:
    return _stripe_value(session, "status") == "open"


def expire_checkout_session(session_id: str) -> None:
    """Best-effort: stop an unpaid session from being paid after order cancel."""
    if not settings.stripe_configured:
        return
    try:
        stripe.checkout.Session.expire(session_id, api_key=_api_key())
    except stripe.StripeError as exc:
        # Already expired/completed sessions raise; the webhook still guards state.
        logger.info("Could not expire checkout session %s: %s", session_id, exc)


def construct_webhook_event(payload: bytes, signature: str | None) -> None:
    """Verify Stripe-Signature against the raw body. Raises HTTPException on failure."""
    if not settings.stripe_webhook_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Stripe webhook is not configured.",
        )
    if not signature:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing Stripe-Signature header.",
        )
    try:
        stripe.Webhook.construct_event(
            payload,
            signature,
            (settings.stripe_webhook_secret or "").strip(),
        )
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid webhook payload.",
        ) from None
    except stripe.SignatureVerificationError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Stripe signature.",
        ) from None


def create_refund(
    *,
    payment_intent_id: str,
    amount: Decimal,
    metadata: dict[str, str],
    idempotency_key: str,
) -> dict[str, Any]:
    """Create a Stripe refund (amount in INR rupees). Returns the refund object."""
    if not (settings.stripe_secret_key or "").strip():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=STRIPE_NOT_CONFIGURED_DETAIL,
        )
    try:
        refund = stripe.Refund.create(
            api_key=_api_key(),
            payment_intent=payment_intent_id,
            amount=to_paise(amount),
            metadata=metadata,
            idempotency_key=idempotency_key,
        )
    except stripe.StripeError as exc:
        raise _stripe_error(exc, "refund the payment") from exc
    return {
        "id": str(_stripe_value(refund, "id") or ""),
        "status": _stripe_value(refund, "status"),
        "failure_reason": _stripe_value(refund, "failure_reason"),
    }
