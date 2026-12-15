"""Scheduled unpaid-order hold expiry (F2 job 1)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.services.order_service import expire_unpaid_orders


def run_hold_expiry(db: Session) -> str:
    count = expire_unpaid_orders(db)
    return f"expired_orders={count}"
