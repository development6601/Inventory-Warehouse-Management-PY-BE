"""F2 scheduled job callables (invoked by scheduler_service)."""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy.orm import Session

from app.jobs.hold_expiry import run_hold_expiry
from app.jobs.low_stock_digest import run_low_stock_digest
from app.jobs.monthly_sales import run_monthly_sales_aggregate
from app.jobs.support_notify_cleanup import run_support_notify_cleanup

JOB_HANDLERS: dict[str, Callable[[Session], str]] = {
    "hold_expiry": run_hold_expiry,
    "low_stock_digest": run_low_stock_digest,
    "support_notify_cleanup": run_support_notify_cleanup,
    "monthly_sales_aggregate": run_monthly_sales_aggregate,
}
