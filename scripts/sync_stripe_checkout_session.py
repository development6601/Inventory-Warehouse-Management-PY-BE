#!/usr/bin/env python3
"""Catch up a Checkout Session that was paid on Stripe but missed local webhook.

Usage:
  python scripts/sync_stripe_checkout_session.py cs_test_...
"""

from __future__ import annotations

import sys
from pathlib import Path
from uuid import uuid4

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from sqlalchemy import select

from app.database.connection import SessionLocal
from app.models import Order, Payment
from app.services import payment_service, stripe_service


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: python scripts/sync_stripe_checkout_session.py <checkout_session_id>")
        return 2
    session_id = sys.argv[1].strip()
    session = stripe_service.retrieve_checkout_session(session_id)
    obj = session.to_dict() if hasattr(session, "to_dict") else dict(session)

    db = SessionLocal()
    try:
        pay = db.scalar(
            select(Payment).where(Payment.stripe_checkout_session_id == session_id)
        )
        if pay is None:
            print("No local payment row for this session id.")
            return 1
        order = db.get(Order, pay.order_id)
        print("before", order.status if order else None, pay.status)
        if obj.get("payment_status") != "paid" and obj.get("status") != "complete":
            print("Stripe session is not paid yet:", obj.get("status"), obj.get("payment_status"))
            return 1
        event = {
            "id": f"evt_local_sync_{uuid4().hex[:16]}",
            "type": "checkout.session.completed",
            "livemode": False,
            "data": {"object": obj},
        }
        resp = payment_service.process_stripe_event(db, event)
        db.expire_all()
        order = db.get(Order, pay.order_id)
        pay = db.get(Payment, pay.id)
        print("webhook", resp.message)
        print("after", order.status, pay.status, "stock_deducted", order.stock_deducted)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
