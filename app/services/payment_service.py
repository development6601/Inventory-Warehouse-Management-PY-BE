"""Payments: read access, Stripe webhook processing (source of truth), refunds.

Webhook success path (lease txn + apply txn, rows locked order → payment):
Payment SUCCEEDED, Order PAID, consume holds + stock OUT history; cart already detached at checkout.
Idempotency is server-side: unique stripe_event_id, and at most one SUCCEEDED
payment per order (DB partial unique index + checks here).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.deps import CurrentUser, ensure_permission
from app.models import (
    Customer,
    Notification,
    Order,
    OrderItem,
    Payment,
    PaymentRefund,
    StripeWebhookEvent,
)
from app.models.constants import (
    OrderStatus,
    PaymentRefundNeedStatus,
    PaymentStatus,
    RefundStatus,
    RoleCode,
)
from app.realtime.socket import emit_notifications_after_commit
from app.schemas.payments import (
    PaymentRefundResponse,
    PaymentResponse,
    RefundCreateRequest,
    RefundCreateResponse,
    StripeWebhookResponse,
)
from app.services import customer_service, order_fulfillment_service, stripe_service

logger = logging.getLogger(__name__)

_ACTIVE_REFUND_STATUSES = (RefundStatus.PENDING, RefundStatus.SUCCEEDED)
_WEBHOOK_LEASE = timedelta(minutes=2)
_WEBHOOK_IN_FLIGHT_DETAIL = "Stripe webhook event is already being processed."


# --------------------------------------------------------------------------- #
# Read APIs
# --------------------------------------------------------------------------- #


def _active_refunded_total(payment: Payment) -> Decimal:
    return sum(
        (r.amount for r in payment.refunds if r.status in _ACTIVE_REFUND_STATUSES),
        Decimal("0.00"),
    )


def _to_refund_response(refund: PaymentRefund) -> PaymentRefundResponse:
    return PaymentRefundResponse(
        id=refund.id,
        payment_id=refund.payment_id,
        amount=refund.amount,
        reason=refund.reason,
        stripe_refund_id=refund.stripe_refund_id,
        status=refund.status,
        created_at=refund.created_at,
    )


def serialize_payment(
    payment: Payment,
    *,
    include_stripe_ids: bool = True,
) -> PaymentResponse:
    refunded = _active_refunded_total(payment)
    refundable = (
        payment.amount - refunded
        if payment.status == PaymentStatus.SUCCEEDED
        else Decimal("0.00")
    )
    refunds = sorted(payment.refunds, key=lambda r: r.created_at)
    return PaymentResponse(
        id=payment.id,
        order_id=payment.order_id,
        order_number=payment.order.order_number,
        customer_id=payment.customer_id,
        status=payment.status,
        amount=payment.amount,
        currency=payment.currency,
        provider=payment.provider,
        stripe_checkout_session_id=(
            payment.stripe_checkout_session_id if include_stripe_ids else None
        ),
        stripe_payment_intent_id=(
            payment.stripe_payment_intent_id if include_stripe_ids else None
        ),
        stripe_charge_id=payment.stripe_charge_id if include_stripe_ids else None,
        failure_code=payment.failure_code,
        failure_message=payment.failure_message,
        paid_at=payment.paid_at,
        needs_refund=bool(payment.needs_refund),
        refund_status=payment.refund_status or PaymentRefundNeedStatus.NONE,
        refunded_amount=refunded,
        refundable_amount=refundable,
        refunds=[_to_refund_response(r) for r in refunds],
        created_at=payment.created_at,
        updated_at=payment.updated_at,
    )


def _payment_load_options():
    return (
        joinedload(Payment.order),
        selectinload(Payment.refunds),
    )


def _load_payment(db: Session, payment_id: UUID) -> Payment | None:
    return db.scalar(
        select(Payment)
        .where(Payment.id == payment_id)
        .options(*_payment_load_options())
        .execution_options(populate_existing=True)
    )


def _customer_scope(db: Session, current: CurrentUser) -> Customer | None:
    """Customer → own scope; staff → None (any) after permission check."""
    if current.role_code == RoleCode.CUSTOMER:
        ensure_permission(current, "payment.view_own")
        return customer_service.get_customer_for_user(db, current.id)
    ensure_permission(current, "payment.view_any")
    return None


def get_payment(db: Session, current: CurrentUser, payment_id: UUID) -> PaymentResponse:
    customer = _customer_scope(db, current)
    payment = _load_payment(db, payment_id)
    if payment is None or (customer is not None and payment.customer_id != customer.id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment not found.",
        )
    return serialize_payment(payment, include_stripe_ids=customer is None)


def get_order_payment(db: Session, current: CurrentUser, order_id: UUID) -> PaymentResponse:
    """Most recent payment attempt for an order (SUCCEEDED/REFUNDED preferred)."""
    customer = _customer_scope(db, current)
    order = db.get(Order, order_id)
    if order is None or (customer is not None and order.customer_id != customer.id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found.",
        )
    payments = db.scalars(
        select(Payment)
        .where(Payment.order_id == order_id)
        .options(*_payment_load_options())
        .order_by(Payment.created_at.desc())
    ).unique().all()
    if not payments:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No payment found for this order.",
        )
    paid = [
        p for p in payments if p.status in (PaymentStatus.SUCCEEDED, PaymentStatus.REFUNDED)
    ]
    return serialize_payment(
        (paid or payments)[0],
        include_stripe_ids=customer is None,
    )


# --------------------------------------------------------------------------- #
# Webhook processing
# --------------------------------------------------------------------------- #


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_id(value: Any) -> str | None:
    """Stripe fields may be an id string or an expanded object."""
    if isinstance(value, dict):
        value = value.get("id")
    return value if isinstance(value, str) and value else None


def _find_payment(
    db: Session,
    *,
    session_id: str | None,
    intent_id: str | None,
    metadata: dict[str, Any],
) -> Payment | None:
    if session_id:
        found = db.scalar(
            select(Payment).where(Payment.stripe_checkout_session_id == session_id)
        )
        if found is not None:
            return found
    if intent_id:
        found = db.scalar(
            select(Payment).where(Payment.stripe_payment_intent_id == intent_id)
        )
        if found is not None:
            return found
    raw = metadata.get("payment_id")
    if raw:
        try:
            return db.get(Payment, UUID(str(raw)))
        except ValueError:
            return None
    return None


def _lock_order_and_payment(db: Session, payment: Payment) -> tuple[Order, Payment]:
    """Always lock order first, then payment (same order as cancel/refund).

    Lock the order row alone (no outer-join options) — Postgres rejects
    FOR UPDATE on the nullable side of an OUTER JOIN.
    """
    order = db.scalar(
        select(Order)
        .where(Order.id == payment.order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    assert order is not None
    # Eager-load relations after the row lock (no FOR UPDATE on joins).
    order = db.scalar(
        select(Order)
        .where(Order.id == order.id)
        .options(
            joinedload(Order.warehouse),
            selectinload(Order.items).joinedload(OrderItem.product),
        )
        .execution_options(populate_existing=True)
    )
    assert order is not None
    locked = db.scalar(
        select(Payment)
        .where(Payment.id == payment.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    assert locked is not None
    return order, locked


def _payment_binding_ok(
    payment: Payment,
    order: Order,
    *,
    session_id: str | None,
    intent_id: str | None,
    metadata: dict[str, Any],
) -> bool:
    meta_order = metadata.get("order_id")
    meta_payment = metadata.get("payment_id")
    if meta_order and str(order.id) != str(meta_order):
        return False
    if meta_payment and str(payment.id) != str(meta_payment):
        return False
    if (
        session_id
        and payment.stripe_checkout_session_id
        and session_id != payment.stripe_checkout_session_id
    ):
        return False
    if (
        intent_id
        and payment.stripe_payment_intent_id
        and intent_id != payment.stripe_payment_intent_id
    ):
        return False
    return True


def _apply_payment_success(
    db: Session,
    payment_hint: Payment,
    *,
    metadata: dict[str, Any],
    session_id: str | None,
    intent_id: str | None,
    charge_id: str | None,
    amount_paise: int | None,
    currency: str | None,
) -> tuple[list[Notification], list[Notification]]:
    created: list[Notification] = []
    updated: list[Notification] = []

    order, payment = _lock_order_and_payment(db, payment_hint)

    if session_id and not payment.stripe_checkout_session_id:
        payment.stripe_checkout_session_id = session_id
    if intent_id and not payment.stripe_payment_intent_id:
        payment.stripe_payment_intent_id = intent_id
    if charge_id and not payment.stripe_charge_id:
        payment.stripe_charge_id = charge_id

    # Already handled (the other event type, or a replay): idempotent no-op.
    if payment.status in (PaymentStatus.SUCCEEDED, PaymentStatus.REFUNDED):
        db.add(payment)
        return created, updated

    if not _payment_binding_ok(
        payment,
        order,
        session_id=session_id,
        intent_id=intent_id,
        metadata=metadata,
    ):
        logger.error(
            "Stripe event metadata/session mismatch for payment %s on order %s",
            payment.id,
            order.order_number,
        )
        payment.failure_message = (
            "Webhook could not be matched to this payment. Needs manual review."
        )
        db.add(payment)
        return created, updated

    if amount_paise is not None and amount_paise != stripe_service.to_paise(payment.amount):
        logger.error(
            "Stripe amount mismatch for payment %s: got %s paise, expected %s",
            payment.id,
            amount_paise,
            stripe_service.to_paise(payment.amount),
        )
        payment.failure_code = "amount_mismatch"
        payment.failure_message = (
            "Paid amount does not match the order total. Needs manual review."
        )
        db.add(payment)
        return created, updated
    if currency and currency.lower() != payment.currency.lower():
        payment.failure_code = "currency_mismatch"
        payment.failure_message = (
            "Paid currency does not match the order currency. Needs manual review."
        )
        db.add(payment)
        return created, updated

    other_succeeded = db.scalar(
        select(Payment.id).where(
            Payment.order_id == order.id,
            Payment.status == PaymentStatus.SUCCEEDED,
            Payment.id != payment.id,
        )
    )
    paid_at = _now()

    if other_succeeded is not None:
        logger.error("Duplicate successful payment for order %s", order.order_number)
        payment.status = PaymentStatus.SUCCEEDED
        payment.paid_at = paid_at
        payment.needs_refund = True
        payment.refund_status = PaymentRefundNeedStatus.PENDING
        payment.failure_code = None
        payment.failure_message = (
            "Order already has a succeeded payment. This charge needs a refund."
        )
        db.add(payment)
        return created, updated

    payment.status = PaymentStatus.SUCCEEDED
    payment.paid_at = paid_at
    payment.failure_code = None
    payment.failure_message = None
    db.add(payment)

    if order.status == OrderStatus.CANCELLED:
        payment.needs_refund = True
        payment.refund_status = PaymentRefundNeedStatus.PENDING
        db.add(payment)
        return created, updated

    became_paid = False
    if order.status == OrderStatus.PENDING_PAYMENT:
        order.status = OrderStatus.PAID
        order.paid_at = paid_at
        db.add(order)
        db.flush()
        became_paid = True

    if order.status in OrderStatus.POST_PAYMENT:
        customer = db.get(Customer, order.customer_id)
        assert customer is not None
        created, updated = order_fulfillment_service.deduct_stock_for_paid_order(
            db,
            order,
            customer,
        )
        # First transition to PAID: notify customer + warehouse staff to prepare.
        if became_paid:
            from app.models import Warehouse
            from app.services import notification_service

            wh = db.get(Warehouse, order.warehouse_id)
            wh_code = wh.warehouse_code if wh is not None else "WH"
            created.extend(
                notification_service.notify_order_status(
                    db,
                    recipient_user_id=customer.user_id,
                    order_id=order.id,
                    order_number=order.order_number,
                    status=OrderStatus.PAID,
                    warehouse_id=order.warehouse_id,
                    warehouse_code=wh_code,
                )
            )
            created.extend(
                notification_service.notify_new_paid_order(
                    db,
                    order_id=order.id,
                    order_number=order.order_number,
                    warehouse_id=order.warehouse_id,
                    warehouse_code=wh_code,
                    total=order.total,
                    currency=order.currency,
                )
            )
    return created, updated


def _apply_payment_failure(
    db: Session,
    payment_hint: Payment,
    *,
    intent_id: str | None,
    failure_code: str | None,
    failure_message: str | None,
) -> None:
    """Record a failed attempt. The order stays PENDING_PAYMENT (customer may retry)."""
    _order, payment = _lock_order_and_payment(db, payment_hint)
    if payment.status not in (PaymentStatus.PENDING, PaymentStatus.FAILED):
        return
    if intent_id and not payment.stripe_payment_intent_id:
        payment.stripe_payment_intent_id = intent_id
    payment.status = PaymentStatus.FAILED
    payment.failure_code = (failure_code or "payment_failed")[:100]
    payment.failure_message = failure_message
    db.add(payment)


def _dispatch_event(
    db: Session,
    event_type: str,
    obj: dict[str, Any],
) -> tuple[str, list[Notification], list[Notification]]:
    """Returns (human message, created notifications, updated notifications)."""
    metadata = obj.get("metadata") or {}
    session_events = {
        "checkout.session.completed",
        "checkout.session.async_payment_succeeded",
        "checkout.session.async_payment_failed",
    }

    if event_type in session_events:
        session_id = _as_id(obj.get("id"))
        intent_id = _as_id(obj.get("payment_intent"))
        payment = _find_payment(
            db,
            session_id=session_id,
            intent_id=intent_id,
            metadata=metadata,
        )
        if payment is None:
            return "No matching payment for this event; ignored.", [], []

        if event_type == "checkout.session.async_payment_failed":
            _apply_payment_failure(
                db,
                payment,
                intent_id=intent_id,
                failure_code="async_payment_failed",
                failure_message="The asynchronous payment failed.",
            )
            return "Payment failure recorded.", [], []

        if event_type == "checkout.session.completed" and obj.get("payment_status") != "paid":
            # Delayed methods: wait for async_payment_succeeded.
            return "Checkout completed; awaiting payment confirmation.", [], []

        created, updated = _apply_payment_success(
            db,
            payment,
            metadata=metadata,
            session_id=session_id,
            intent_id=intent_id,
            charge_id=None,
            amount_paise=obj.get("amount_total"),
            currency=obj.get("currency"),
        )
        return "Payment processed.", created, updated

    if event_type in ("payment_intent.succeeded", "payment_intent.payment_failed"):
        intent_id = _as_id(obj.get("id"))
        payment = _find_payment(
            db,
            session_id=None,
            intent_id=intent_id,
            metadata=metadata,
        )
        if payment is None:
            return "No matching payment for this event; ignored.", [], []

        if event_type == "payment_intent.payment_failed":
            error = obj.get("last_payment_error") or {}
            _apply_payment_failure(
                db,
                payment,
                intent_id=intent_id,
                failure_code=error.get("code") or error.get("decline_code"),
                failure_message=error.get("message"),
            )
            return "Payment failure recorded.", [], []

        created, updated = _apply_payment_success(
            db,
            payment,
            metadata=metadata,
            session_id=None,
            intent_id=intent_id,
            charge_id=_as_id(obj.get("latest_charge")),
            amount_paise=obj.get("amount_received", obj.get("amount")),
            currency=obj.get("currency"),
        )
        return "Payment processed.", created, updated

    if event_type == "checkout.session.expired":
        session_id = _as_id(obj.get("id"))
        payment = _find_payment(
            db,
            session_id=session_id,
            intent_id=_as_id(obj.get("payment_intent")),
            metadata=metadata,
        )
        if payment is None:
            return "No matching payment for expired session; ignored.", [], []
        if payment.status == PaymentStatus.PENDING:
            payment.status = PaymentStatus.CANCELLED
            payment.failure_code = "checkout_session_expired"
            payment.failure_message = "Checkout session expired before payment."
            db.add(payment)
            return "Expired checkout session; payment attempt cancelled.", [], []
        return "Expired session ignored; payment already finalized.", [], []

    return "Event type ignored.", [], []


def _payload_summary(event: dict[str, Any], obj: dict[str, Any]) -> dict[str, Any]:
    metadata = obj.get("metadata") or {}
    return {
        "object_id": obj.get("id"),
        "livemode": event.get("livemode"),
        "order_id": metadata.get("order_id"),
        "payment_id": metadata.get("payment_id"),
        "order_number": metadata.get("order_number"),
    }


def _webhook_lease_in_flight(row: StripeWebhookEvent, now: datetime) -> bool:
    if row.processed_at is not None or row.processing_started_at is None:
        return False
    return now - row.processing_started_at < _WEBHOOK_LEASE


def process_stripe_event(db: Session, event: dict[str, Any]) -> StripeWebhookResponse:
    """Handle a signature-verified Stripe event exactly once (replay-safe).

    Txn 1: claim processing lease (processing_started_at + lease_owner).
    Txn 2: apply payment/order/hold effects and set processed_at.
    """
    event_id = event.get("id")
    event_type = event.get("type") or ""
    if not isinstance(event_id, str) or not event_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid webhook payload.",
        )
    obj = (event.get("data") or {}).get("object") or {}
    lease_token = str(uuid4())
    now = _now()

    row = db.scalar(
        select(StripeWebhookEvent).where(StripeWebhookEvent.stripe_event_id == event_id)
    )
    if row is not None and row.processed_at is not None:
        return StripeWebhookResponse(
            duplicate=True,
            event_type=event_type,
            message="Event already processed.",
        )

    if row is not None and _webhook_lease_in_flight(row, now):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_WEBHOOK_IN_FLIGHT_DETAIL,
        )

    if row is None:
        row = StripeWebhookEvent(
            stripe_event_id=event_id,
            event_type=event_type,
            payload_summary=_payload_summary(event, obj),
            processing_started_at=now,
            lease_owner=lease_token,
        )
        db.add(row)
    else:
        row.event_type = event_type
        row.payload_summary = _payload_summary(event, obj)
        row.processing_started_at = now
        row.lease_owner = lease_token
        row.last_error = None
        db.add(row)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        row = db.scalar(
            select(StripeWebhookEvent).where(
                StripeWebhookEvent.stripe_event_id == event_id
            )
        )
        if row is not None and row.processed_at is not None:
            return StripeWebhookResponse(
                duplicate=True,
                event_type=event_type,
                message="Event already processed.",
            )
        if row is not None and _webhook_lease_in_flight(row, now):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=_WEBHOOK_IN_FLIGHT_DETAIL,
            ) from None
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_WEBHOOK_IN_FLIGHT_DETAIL,
        ) from None

    created: list[Notification] = []
    updated: list[Notification] = []
    message = "Event type ignored."

    try:
        row = db.scalar(
            select(StripeWebhookEvent)
            .where(StripeWebhookEvent.stripe_event_id == event_id)
            .with_for_update()
        )
        if row is None or row.lease_owner != lease_token:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=_WEBHOOK_IN_FLIGHT_DETAIL,
            )
        if row.processed_at is not None:
            return StripeWebhookResponse(
                duplicate=True,
                event_type=event_type,
                message="Event already processed.",
            )

        message, created, updated = _dispatch_event(db, event_type, obj)
        row.processed_at = _now()
        row.lease_owner = None
        db.add(row)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        logger.exception("Stripe webhook %s (%s) failed", event_id, event_type)
        fail_row = db.scalar(
            select(StripeWebhookEvent).where(
                StripeWebhookEvent.stripe_event_id == event_id
            )
        )
        if fail_row is not None and fail_row.lease_owner == lease_token:
            fail_row.last_error = "processing_failed"
            fail_row.lease_owner = None
            db.add(fail_row)
            try:
                db.commit()
            except Exception:
                db.rollback()
        raise

    emit_notifications_after_commit(created)
    emit_notifications_after_commit(updated, event="notification_updated")
    return StripeWebhookResponse(event_type=event_type, message=message)


# --------------------------------------------------------------------------- #
# Refunds
# --------------------------------------------------------------------------- #


def _map_refund_status(stripe_status: str | None) -> str:
    if stripe_status == "succeeded":
        return RefundStatus.SUCCEEDED
    if stripe_status in ("failed", "canceled"):
        return RefundStatus.FAILED
    return RefundStatus.PENDING


def refund_payment(
    db: Session,
    current: CurrentUser,
    payment_id: UUID,
    payload: RefundCreateRequest,
) -> RefundCreateResponse:
    """Admin refund (full by default). No automatic restock in v1."""
    ensure_permission(current, "payment.refund")

    hint = db.get(Payment, payment_id)
    if hint is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment not found.",
        )
    order, payment = _lock_order_and_payment(db, hint)

    if payment.status == PaymentStatus.REFUNDED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This payment has already been fully refunded.",
        )
    if payment.status != PaymentStatus.SUCCEEDED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only succeeded payments can be refunded.",
        )
    if not payment.stripe_payment_intent_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This payment has no Stripe payment reference and cannot be refunded.",
        )

    already = _active_refunded_total(payment)
    remaining = payment.amount - already
    if remaining <= 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This payment has already been fully refunded.",
        )
    amount = payload.amount if payload.amount is not None else remaining
    if amount > remaining:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Refund amount exceeds the refundable balance of {remaining}.",
        )

    refund = PaymentRefund(
        payment_id=payment.id,
        amount=amount,
        reason=payload.reason,
        status=RefundStatus.PENDING,
    )
    db.add(refund)
    db.flush()

    try:
        result = stripe_service.create_refund(
            payment_intent_id=payment.stripe_payment_intent_id,
            amount=amount,
            metadata={
                "payment_id": str(payment.id),
                "order_id": str(order.id),
                "order_number": order.order_number,
                "refund_id": str(refund.id),
                "refunded_by": str(current.id),
            },
            idempotency_key=f"refund-{refund.id}",
        )
    except HTTPException:
        db.rollback()
        raise

    refund.stripe_refund_id = result["id"]
    refund.status = _map_refund_status(result.get("status"))
    db.add(refund)

    if refund.status == RefundStatus.FAILED:
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                "The payment provider rejected the refund"
                f"{': ' + result['failure_reason'] if result.get('failure_reason') else '.'}"
            ),
        )

    if already + amount >= payment.amount:
        payment.status = PaymentStatus.REFUNDED
        if payment.needs_refund:
            payment.needs_refund = False
            payment.refund_status = PaymentRefundNeedStatus.SUCCEEDED
        db.add(payment)
        # A cancelled order keeps its CANCELLED business status.
        if order.status != OrderStatus.CANCELLED:
            order.status = OrderStatus.REFUNDED
        order.refund_reason = payload.reason
        db.add(order)
    elif payment.needs_refund and refund.status == RefundStatus.SUCCEEDED:
        # Partial progress toward a needs_refund case — keep PENDING until full.
        payment.refund_status = PaymentRefundNeedStatus.PENDING
        db.add(payment)
    if refund.status == RefundStatus.FAILED and payment.needs_refund:
        payment.refund_status = PaymentRefundNeedStatus.FAILED
        db.add(payment)
    db.commit()

    loaded = _load_payment(db, payment.id)
    assert loaded is not None
    full = loaded.status == PaymentStatus.REFUNDED
    return RefundCreateResponse(
        refund=_to_refund_response(refund),
        payment=serialize_payment(loaded),
        message="Payment fully refunded." if full else "Partial refund issued.",
    )
