"""Daily Admin low-stock digest notification (F2 job 2)."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import Inventory, Notification, Product, Role, User, Warehouse
from app.models.constants import NotificationEventType, RoleCode
from app.models.mixins import utc_now
from app.realtime.socket import emit_notifications_after_commit


def _admin_ids(db: Session) -> list:
    return list(
        db.scalars(
            select(User.id)
            .join(Role, Role.id == User.role_id)
            .where(User.is_active.is_(True), Role.code == RoleCode.ADMIN)
        ).all()
    )


def run_low_stock_digest(db: Session) -> str:
    now = utc_now()
    digest_date = now.date().isoformat()

    # Idempotent: skip if this digest_date was already sent (any recipient).
    existing = db.scalars(
        select(Notification).where(
            Notification.event_type == NotificationEventType.LOW_STOCK_DIGEST,
        )
    ).all()
    if any(row.payload_json.get("digest_date") == digest_date for row in existing):
        return f"digest_date={digest_date} skipped=already_sent"

    rows = db.scalars(
        select(Inventory)
        .join(Product, Product.id == Inventory.product_id)
        .join(Warehouse, Warehouse.id == Inventory.warehouse_id)
        .where(
            Product.is_active.is_(True),
            Warehouse.is_active.is_(True),
            (Inventory.current_stock - Inventory.reserved_qty)
            <= Product.minimum_stock_threshold,
        )
        .options(
            joinedload(Inventory.product),
            joinedload(Inventory.warehouse),
        )
        .order_by(Warehouse.warehouse_code, Product.sku)
    ).unique().all()

    lines = []
    warehouses: set[str] = set()
    for inv in rows:
        available = inv.current_stock - inv.reserved_qty
        wh = inv.warehouse
        prod = inv.product
        warehouses.add(wh.warehouse_code)
        lines.append(
            {
                "warehouse_code": wh.warehouse_code,
                "warehouse_name": wh.name,
                "sku": prod.sku,
                "product_name": prod.name,
                "available_qty": str(Decimal(available)),
                "threshold": str(Decimal(prod.minimum_stock_threshold)),
                "unit_code": prod.unit_code,
            }
        )

    admin_ids = _admin_ids(db)
    if not admin_ids:
        return f"digest_date={digest_date} admins=0 lines={len(lines)}"

    title = "Daily low-stock digest"
    if not lines:
        message = "No products are below stock thresholds today."
    else:
        message = (
            f"{len(lines)} product line(s) across {len(warehouses)} warehouse(s) "
            "are below threshold."
        )
    payload = {
        "digest_date": digest_date,
        "total_lines": len(lines),
        "warehouse_count": len(warehouses),
        "lines": lines[:50],
        "target": {"screen": "low_stock_report"},
    }

    created_ids = []
    for uid in admin_ids:
        row = Notification(
            recipient_user_id=uid,
            event_type=NotificationEventType.LOW_STOCK_DIGEST,
            title=title,
            message=message,
            payload_json=payload,
            warehouse_id=None,
            product_id=None,
            is_read=False,
        )
        db.add(row)
        db.flush()
        created_ids.append(row.id)

    # Caller commits; emit after commit from scheduler when possible.
    run_low_stock_digest._pending_emit_ids = created_ids  # type: ignore[attr-defined]
    return (
        f"digest_date={digest_date} notified={len(created_ids)} lines={len(lines)}"
    )


def emit_pending_digest_notifications() -> None:
    ids = getattr(run_low_stock_digest, "_pending_emit_ids", None)
    if ids:
        emit_notifications_after_commit(ids)
        run_low_stock_digest._pending_emit_ids = []  # type: ignore[attr-defined]
