#!/usr/bin/env python3
"""Retry Stripe refunds for payments flagged needs_refund (late pay / duplicate).

Run on a schedule after Stripe keys are configured:
  python scripts/process_needs_refund.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from sqlalchemy import select

from app.database.connection import SessionLocal
from app.models import Order, Payment, PaymentRefund
from app.models.constants import (
    OrderStatus,
    PaymentRefundNeedStatus,
    PaymentStatus,
    RefundStatus,
)
from app.services import stripe_service


def process_needs_refund(db) -> tuple[int, int]:
    """Returns (succeeded_count, failed_count)."""
    rows = list(
        db.scalars(
            select(Payment)
            .where(
                Payment.needs_refund.is_(True),
                Payment.refund_status.in_(
                    [
                        PaymentRefundNeedStatus.PENDING,
                        PaymentRefundNeedStatus.FAILED,
                    ]
                ),
                Payment.status == PaymentStatus.SUCCEEDED,
            )
            .order_by(Payment.created_at.asc())
            .limit(50)
        ).all()
    )
    ok = 0
    failed = 0
    for payment in rows:
        if not payment.stripe_payment_intent_id:
            payment.refund_status = PaymentRefundNeedStatus.FAILED
            payment.failure_message = (
                (payment.failure_message or "")
                + " | needs_refund job: missing payment_intent"
            ).strip(" |")
            db.add(payment)
            db.commit()
            failed += 1
            continue

        order = db.get(Order, payment.order_id)
        refund = PaymentRefund(
            payment_id=payment.id,
            amount=payment.amount,
            reason="Automatic refund: late/duplicate payment after cancel or succeed",
            status=RefundStatus.PENDING,
        )
        db.add(refund)
        db.flush()
        try:
            result = stripe_service.create_refund(
                payment_intent_id=payment.stripe_payment_intent_id,
                amount=payment.amount,
                metadata={
                    "payment_id": str(payment.id),
                    "order_id": str(payment.order_id),
                    "order_number": order.order_number if order else "",
                    "refund_id": str(refund.id),
                    "source": "needs_refund_job",
                },
                idempotency_key=f"refund-after-cancel-{payment.id}",
            )
        except Exception as exc:  # noqa: BLE001 — job must continue
            refund.status = RefundStatus.FAILED
            payment.refund_status = PaymentRefundNeedStatus.FAILED
            payment.failure_message = f"needs_refund job failed: {exc}"[:500]
            db.add(refund)
            db.add(payment)
            db.commit()
            failed += 1
            continue

        stripe_status = result.get("status")
        if stripe_status == "succeeded":
            refund.stripe_refund_id = result["id"]
            refund.status = RefundStatus.SUCCEEDED
            payment.status = PaymentStatus.REFUNDED
            payment.needs_refund = False
            payment.refund_status = PaymentRefundNeedStatus.SUCCEEDED
            db.add(refund)
            db.add(payment)
            db.commit()
            ok += 1
        else:
            refund.stripe_refund_id = result.get("id")
            refund.status = RefundStatus.FAILED
            payment.refund_status = PaymentRefundNeedStatus.FAILED
            db.add(refund)
            db.add(payment)
            db.commit()
            failed += 1
    return ok, failed


def main() -> int:
    db = SessionLocal()
    try:
        ok, failed = process_needs_refund(db)
        print(f"needs_refund processed ok={ok} failed={failed}")
        return 0 if failed == 0 else 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
