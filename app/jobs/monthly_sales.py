"""Aggregate company-wide monthly sales into monthly_sales (F2 job 4)."""

from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import MonthlySales, Order, OrderItem, Product
from app.models.constants import OrderStatus
from app.models.mixins import utc_now

# Sold = stock already taken for a paid/fulfilment path (exclude cancel/refund).
_SOLD_STATUSES = frozenset(
    {
        OrderStatus.PAID,
        OrderStatus.PREPARING,
        OrderStatus.OUT_FOR_DELIVERY,
        OrderStatus.DELIVERED,
    }
)


def _previous_calendar_month(now: datetime) -> tuple[str, date, date]:
    """Return (YYYY-MM, start, end) for the calendar month before `now` (UTC)."""
    first_this = date(now.year, now.month, 1)
    last_prev = first_this - timedelta(days=1)
    start = date(last_prev.year, last_prev.month, 1)
    end = date(last_prev.year, last_prev.month, monthrange(last_prev.year, last_prev.month)[1])
    period = f"{start.year:04d}-{start.month:02d}"
    return period, start, end


def aggregate_period(db: Session, period: str, start: date, end: date) -> int:
    """Insert snapshot rows for period if missing. Returns number of lines written."""
    exists = db.scalar(
        select(MonthlySales.id).where(MonthlySales.period == period).limit(1)
    )
    if exists is not None:
        return 0

    start_dt = datetime(start.year, start.month, start.day, tzinfo=timezone.utc)
    end_dt = datetime(
        end.year, end.month, end.day, 23, 59, 59, 999999, tzinfo=timezone.utc
    )

    # Prefer paid_at in range; fall back to created_at for older rows without paid_at.
    paid_in_range = Order.paid_at.isnot(None) & Order.paid_at.between(start_dt, end_dt)
    created_fallback = Order.paid_at.is_(None) & Order.created_at.between(
        start_dt, end_dt
    )

    rows = db.execute(
        select(
            OrderItem.product_id,
            OrderItem.sku,
            OrderItem.product_name,
            Product.unit_code,
            func.sum(OrderItem.qty),
        )
        .join(Order, Order.id == OrderItem.order_id)
        .join(Product, Product.id == OrderItem.product_id)
        .where(
            Order.status.in_(_SOLD_STATUSES),
            Order.stock_deducted.is_(True),
            paid_in_range | created_fallback,
        )
        .group_by(
            OrderItem.product_id,
            OrderItem.sku,
            OrderItem.product_name,
            Product.unit_code,
        )
        .order_by(OrderItem.sku)
    ).all()

    generated = utc_now()
    for product_id, sku, product_name, unit_code, qty in rows:
        db.add(
            MonthlySales(
                period=period,
                product_id=product_id,
                sku=sku,
                product_name=product_name,
                unit_code=unit_code,
                quantity_sold=Decimal(qty or 0),
                generated_at=generated,
            )
        )
    db.flush()
    return len(rows)


def run_monthly_sales_aggregate(db: Session) -> str:
    now = utc_now()
    period, start, end = _previous_calendar_month(now)
    written = aggregate_period(db, period, start, end)
    if written == 0:
        return f"period={period} skipped=exists_or_empty written=0"
    return f"period={period} written={written}"
