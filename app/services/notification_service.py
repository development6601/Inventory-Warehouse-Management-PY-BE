"""Notification inbox: create per-recipient rows, list, mark read, resolve recipients.

Recipients (seed defaults):
  STOCK_*            → Admin (receive.stock_*)
  LOW_STOCK          → Admin + Manager of that warehouse
  ORDER_STATUS       → Customer (targeted owner row; receive.order_status)
  ORDER_NEW          → Admin + Manager/Staff of the order warehouse (receive.order_new)
  SUPPORT_CHAT_NEW   → Admin + Manager/Staff of the chat warehouse (upsert one open row)
  SUPPORT_MESSAGE    → Customer who owns the chat (staff reply ping)
Emit Socket.IO only after the caller commits (see emit helpers in realtime).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, joinedload
from sqlalchemy.orm.attributes import flag_modified

from app.core.deps import CurrentUser
from app.models import Notification, Permission, Role, RolePermission, User, UserWarehouse
from app.models.constants import AlertSyncResult, NotificationEventType, RoleCode
from app.models.mixins import utc_now
from app.models.product import Product
from app.models.warehouse import Warehouse
from app.schemas.notifications import (
    NotificationListResponse,
    NotificationReadAllResponse,
    NotificationReadResponse,
    NotificationResponse,
)

# Identity fields live on the response row — strip if found in older payloads.
_PAYLOAD_IDENTITY_KEYS = (
    "sku",
    "product_name",
    "product_id",
    "warehouse_code",
    "warehouse_name",
    "warehouse_id",
)


def _clean_payload(raw: dict[str, Any] | None) -> dict[str, Any]:
    payload = dict(raw or {})
    for key in _PAYLOAD_IDENTITY_KEYS:
        payload.pop(key, None)
    target = payload.get("target")
    if isinstance(target, dict):
        target = {
            k: v
            for k, v in target.items()
            if k not in ("product_id", "warehouse_id", "stock_alert_id")
        }
        payload["target"] = target
    return _compact_payload(payload)


def _to_response(row: Notification) -> NotificationResponse:
    product = row.product
    warehouse = row.warehouse
    return NotificationResponse(
        id=row.id,
        event_type=row.event_type,
        title=row.title,
        message=row.message,
        product_id=row.product_id,
        product_sku=product.sku if product is not None else None,
        product_name=product.name if product is not None else None,
        warehouse_id=row.warehouse_id,
        warehouse_code=warehouse.warehouse_code if warehouse is not None else None,
        warehouse_name=warehouse.name if warehouse is not None else None,
        payload=_clean_payload(row.payload_json),
        is_read=row.is_read,
        created_at=row.created_at,
    )


def _notif_load_options():
    return (
        joinedload(Notification.product),
        joinedload(Notification.warehouse),
    )


def resolve_recipient_ids(
    db: Session,
    *,
    event_type: str,
    warehouse_ids: list[UUID],
) -> list[UUID]:
    """Users who should receive this event (active only), ordered stably."""
    perm_name = NotificationEventType.RECEIVE_PERMISSION.get(event_type)
    if not perm_name:
        return []

    warehouse_set = {wid for wid in warehouse_ids if wid is not None}

    # Active users whose role has the receive permission.
    rows = db.execute(
        select(User.id, Role.code, UserWarehouse.warehouse_id)
        .join(Role, Role.id == User.role_id)
        .join(RolePermission, RolePermission.role_id == Role.id)
        .join(Permission, Permission.id == RolePermission.permission_id)
        .outerjoin(UserWarehouse, UserWarehouse.user_id == User.id)
        .where(
            User.is_active.is_(True),
            Permission.name == perm_name,
        )
    ).all()

    recipients: set[UUID] = set()
    for user_id, role_code, assigned_wh in rows:
        if role_code == RoleCode.ADMIN:
            recipients.add(user_id)
            continue
        # Manager/Staff: warehouse-scoped events only when assigned warehouse matches.
        if assigned_wh is not None and assigned_wh in warehouse_set:
            recipients.add(user_id)

    return sorted(recipients, key=lambda uid: str(uid))


def _compact_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Drop null/empty optional fields so responses stay tight."""
    return {k: v for k, v in payload.items() if v is not None and v != ""}


def _deep_link_target(
    *,
    screen: str,
    transfer_id: UUID | None = None,
) -> dict[str, Any]:
    """Click-through screen only.

    product_id / warehouse_id stay on the notification row (top-level response fields),
    not repeated inside payload.target.
    """
    target: dict[str, Any] = {"screen": screen}
    if transfer_id is not None:
        target["transfer_id"] = str(transfer_id)
    return target


def create_notifications(
    db: Session,
    *,
    event_type: str,
    title: str,
    message: str,
    warehouse_ids: list[UUID],
    product_id: UUID | None = None,
    warehouse_id: UUID | None = None,
    payload: dict[str, Any] | None = None,
) -> list[Notification]:
    """Insert one inbox row per recipient. Caller must commit, then emit."""
    recipient_ids = resolve_recipient_ids(
        db,
        event_type=event_type,
        warehouse_ids=warehouse_ids,
    )
    if not recipient_ids:
        return []

    body = dict(payload or {})
    created: list[Notification] = []
    for uid in recipient_ids:
        row = Notification(
            recipient_user_id=uid,
            event_type=event_type,
            title=title,
            message=message,
            payload_json=body,
            warehouse_id=warehouse_id,
            product_id=product_id,
            is_read=False,
        )
        db.add(row)
        created.append(row)
    db.flush()
    return created


def notify_stock_line(
    db: Session,
    *,
    event_type: str,
    product: Product,
    warehouse: Warehouse,
    quantity: Decimal,
    reference_number: str,
    reason: str | None = None,
) -> list[Notification]:
    """STOCK_IN / STOCK_OUT / STOCK_ADJUST for one product × warehouse."""
    qty_label = f"{quantity:+f}" if event_type == NotificationEventType.STOCK_ADJUST else str(quantity)
    verb = {
        NotificationEventType.STOCK_IN: "Stock-in",
        NotificationEventType.STOCK_OUT: "Stock-out",
        NotificationEventType.STOCK_ADJUST: "Stock adjustment",
    }.get(event_type, "Stock event")

    title = f"{verb}: {product.sku} @ {warehouse.warehouse_code}"
    message = f"qty {qty_label} · ref {reference_number}"
    if reason:
        message = f"{message} · {reason}"

    # Product/warehouse id+name exposed once on the response row — not in payload.
    payload = _compact_payload(
        {
            "quantity": str(quantity),
            "reference_number": reference_number,
            "reason": reason,
            "target": _deep_link_target(screen="inventory"),
        }
    )
    return create_notifications(
        db,
        event_type=event_type,
        title=title,
        message=message,
        warehouse_ids=[warehouse.id],
        product_id=product.id,
        warehouse_id=warehouse.id,
        payload=payload,
    )


def notify_stock_transfer(
    db: Session,
    *,
    source: Warehouse,
    destination: Warehouse,
    reference_number: str,
    transfer_id: UUID,
    lines: list[tuple[Product, Decimal]],
    reason: str | None = None,
) -> list[Notification]:
    """One STOCK_TRANSFER summary for Admin (and anyone with receive.stock_transfer)."""
    line_bits = [f"{p.sku}×{q}" for p, q in lines]
    summary = ", ".join(line_bits[:8])
    if len(line_bits) > 8:
        summary = f"{summary}, +{len(line_bits) - 8} more"

    title = f"Transfer: {source.warehouse_code} → {destination.warehouse_code}"
    message = f"{len(lines)} line(s) · {summary} · ref {reference_number}"
    if reason:
        message = f"{message} · {reason}"

    # Source warehouse is the row warehouse_*; dest + lines stay in payload (transfer-specific).
    payload = _compact_payload(
        {
            "reference_number": reference_number,
            "transfer_id": str(transfer_id),
            "source_warehouse_code": source.warehouse_code,
            "destination_warehouse_code": destination.warehouse_code,
            "lines": [{"sku": p.sku, "quantity": str(q)} for p, q in lines],
            "reason": reason,
            "target": _deep_link_target(
                screen="transfer",
                transfer_id=transfer_id,
            ),
        }
    )
    return create_notifications(
        db,
        event_type=NotificationEventType.STOCK_TRANSFER,
        title=title,
        message=message,
        warehouse_ids=[source.id, destination.id],
        product_id=None,
        warehouse_id=source.id,
        payload=payload,
    )


def notify_low_stock(
    db: Session,
    *,
    product: Product,
    warehouse: Warehouse,
    current_stock: Decimal,
    stock_alert_id: UUID,
    reference_number: str | None = None,
) -> list[Notification]:
    """LOW_STOCK for newly ACTIVE alert — one logical event, per-recipient rows."""
    threshold = product.minimum_stock_threshold
    title = f"Low stock: {product.sku} @ {warehouse.warehouse_code}"
    message = f"qty {current_stock} ≤ min {threshold}"
    payload = _compact_payload(
        {
            "stock_alert_id": str(stock_alert_id),
            "current_stock": str(current_stock),
            "minimum_stock_threshold": str(threshold),
            "reference_number": reference_number,
            "alert_status": "ACTIVE",
            "target": _deep_link_target(screen="low_stock"),
        }
    )
    return create_notifications(
        db,
        event_type=NotificationEventType.LOW_STOCK,
        title=title,
        message=message,
        warehouse_ids=[warehouse.id],
        product_id=product.id,
        warehouse_id=warehouse.id,
        payload=payload,
    )


def notify_order_status(
    db: Session,
    *,
    recipient_user_id: UUID,
    order_id: UUID,
    order_number: str,
    status: str,
    warehouse_id: UUID,
    warehouse_code: str | None = None,
) -> list[Notification]:
    """One ORDER_STATUS inbox row for the customer who owns the order.

    Targeted at the order owner (not warehouse staff resolve_recipient_ids).
    """
    from app.core.deps import get_user_permission_names
    from app.models import User

    user = db.get(User, recipient_user_id)
    if user is None or not user.is_active:
        return []
    perm = NotificationEventType.RECEIVE_PERMISSION[NotificationEventType.ORDER_STATUS]
    if perm not in get_user_permission_names(db, user.role_id):
        return []

    status_labels = {
        "PREPARING": "is being prepared",
        "OUT_FOR_DELIVERY": "is out for delivery",
        "DELIVERED": "has been delivered",
        "PAID": "payment was confirmed",
        "CANCELLED": "was cancelled",
        "REFUNDED": "was refunded",
    }
    label = status_labels.get(status, f"is now {status}")
    title = f"Order {order_number} update"
    message = f"Your order {order_number} {label}."
    payload = _compact_payload(
        {
            "order_id": str(order_id),
            "order_number": order_number,
            "status": status,
            "target": {
                "screen": "orders",
                "order_id": str(order_id),
            },
        }
    )
    row = Notification(
        recipient_user_id=recipient_user_id,
        event_type=NotificationEventType.ORDER_STATUS,
        title=title,
        message=message,
        payload_json=payload,
        warehouse_id=warehouse_id,
        product_id=None,
        is_read=False,
    )
    db.add(row)
    db.flush()
    return [row]


def notify_new_paid_order(
    db: Session,
    *,
    order_id: UUID,
    order_number: str,
    warehouse_id: UUID,
    warehouse_code: str,
    total: str | Decimal,
    currency: str = "INR",
) -> list[Notification]:
    """ORDER_NEW for Admin + Manager/Staff of the order's warehouse (ready to prepare)."""
    title = f"New order {order_number}"
    message = (
        f"Order {order_number} at {warehouse_code} is paid and ready to prepare "
        f"({currency} {total})."
    )
    payload = _compact_payload(
        {
            "order_id": str(order_id),
            "order_number": order_number,
            "status": "PAID",
            "total": str(total),
            "currency": currency,
            "target": {
                "screen": "orders",
                "order_id": str(order_id),
            },
        }
    )
    return create_notifications(
        db,
        event_type=NotificationEventType.ORDER_NEW,
        title=title,
        message=message,
        warehouse_ids=[warehouse_id],
        product_id=None,
        warehouse_id=warehouse_id,
        payload=payload,
    )


def _support_preview(body: str, limit: int = 100) -> str:
    text = " ".join((body or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _open_support_chat_new_rows(
    db: Session,
    *,
    chat_id: UUID,
    recipient_user_id: UUID | None = None,
) -> list[Notification]:
    """Unread SUPPORT_CHAT_NEW rows for this chat (optionally one recipient)."""
    filters = [
        Notification.event_type == NotificationEventType.SUPPORT_CHAT_NEW,
        Notification.is_read.is_(False),
        Notification.payload_json.contains({"chat_id": str(chat_id)}),
    ]
    if recipient_user_id is not None:
        filters.append(Notification.recipient_user_id == recipient_user_id)
    return list(db.scalars(select(Notification).where(*filters)).all())


def notify_support_customer_message(
    db: Session,
    *,
    chat_id: UUID,
    warehouse_id: UUID,
    warehouse_code: str,
    customer_name: str,
    body: str,
) -> tuple[list[Notification], list[Notification]]:
    """Upsert one open SUPPORT_CHAT_NEW per staff recipient for this chat.

    Returns (created, updated). Caller commits then emits created / updated.
    """
    preview = _support_preview(body)
    title = f"Support waiting · {warehouse_code}"
    message = f"{customer_name}: {preview}"
    payload = _compact_payload(
        {
            "chat_id": str(chat_id),
            "preview": preview,
            "customer_name": customer_name,
            "target": {
                "screen": "support_chat",
                "chat_id": str(chat_id),
            },
        }
    )

    recipient_ids = resolve_recipient_ids(
        db,
        event_type=NotificationEventType.SUPPORT_CHAT_NEW,
        warehouse_ids=[warehouse_id],
    )
    created: list[Notification] = []
    updated: list[Notification] = []
    for uid in recipient_ids:
        open_rows = _open_support_chat_new_rows(
            db, chat_id=chat_id, recipient_user_id=uid
        )
        if open_rows:
            row = open_rows[0]
            row.title = title
            row.message = message
            row.payload_json = payload
            row.is_read = False
            flag_modified(row, "payload_json")
            # Bump updated_at so inbox sorts by latest customer activity.
            row.updated_at = utc_now()
            db.add(row)
            updated.append(row)
            continue
        row = Notification(
            recipient_user_id=uid,
            event_type=NotificationEventType.SUPPORT_CHAT_NEW,
            title=title,
            message=message,
            payload_json=payload,
            warehouse_id=warehouse_id,
            product_id=None,
            is_read=False,
        )
        db.add(row)
        created.append(row)

    db.flush()
    return created, updated


def notify_support_staff_reply(
    db: Session,
    *,
    chat_id: UUID,
    warehouse_id: UUID,
    warehouse_code: str,
    customer_user_id: UUID,
    staff_name: str,
    body: str,
) -> tuple[list[Notification], list[Notification]]:
    """Create customer SUPPORT_MESSAGE and mark open staff SUPPORT_CHAT_NEW read.

    Returns (created, updated). Caller commits then emits.
    """
    from app.core.deps import get_user_permission_names
    from app.models import User

    preview = _support_preview(body)
    created: list[Notification] = []
    updated: list[Notification] = []

    # Clear waiting alerts for this chat (all recipients).
    for row in _open_support_chat_new_rows(db, chat_id=chat_id):
        row.is_read = True
        db.add(row)
        updated.append(row)

    user = db.get(User, customer_user_id)
    if user is None or not user.is_active:
        db.flush()
        return created, updated
    perm = NotificationEventType.RECEIVE_PERMISSION[
        NotificationEventType.SUPPORT_MESSAGE
    ]
    if perm not in get_user_permission_names(db, user.role_id):
        db.flush()
        return created, updated

    title = f"Support reply · {warehouse_code}"
    message = f"{staff_name}: {preview}"
    payload = _compact_payload(
        {
            "chat_id": str(chat_id),
            "preview": preview,
            "target": {
                "screen": "support_chat",
                "chat_id": str(chat_id),
            },
        }
    )
    row = Notification(
        recipient_user_id=customer_user_id,
        event_type=NotificationEventType.SUPPORT_MESSAGE,
        title=title,
        message=message,
        payload_json=payload,
        warehouse_id=warehouse_id,
        product_id=None,
        is_read=False,
    )
    db.add(row)
    created.append(row)
    db.flush()
    return created, updated


def _open_low_stock_rows(
    db: Session,
    *,
    product_id: UUID,
    warehouse_id: UUID,
    stock_alert_id: UUID | None = None,
) -> list[Notification]:
    """Unread-cycle LOW_STOCK rows still ACTIVE for this product × warehouse."""
    rows = db.scalars(
        select(Notification).where(
            Notification.event_type == NotificationEventType.LOW_STOCK,
            Notification.product_id == product_id,
            Notification.warehouse_id == warehouse_id,
        )
    ).all()
    open_rows: list[Notification] = []
    alert_key = str(stock_alert_id) if stock_alert_id is not None else None
    for row in rows:
        payload = dict(row.payload_json or {})
        if payload.get("alert_status", "ACTIVE") == "RESOLVED":
            continue
        if alert_key and payload.get("stock_alert_id") not in (None, alert_key):
            continue
        open_rows.append(row)
    return open_rows


def refresh_open_low_stock(
    db: Session,
    *,
    product: Product,
    warehouse: Warehouse,
    current_stock: Decimal,
    stock_alert_id: UUID,
    reference_number: str | None = None,
) -> list[Notification]:
    """Still low: update qty on open LOW_STOCK cards — do not create duplicates."""
    threshold = product.minimum_stock_threshold
    title = f"Low stock: {product.sku} @ {warehouse.warehouse_code}"
    message = f"qty {current_stock} ≤ min {threshold}"
    updated: list[Notification] = []
    for row in _open_low_stock_rows(
        db,
        product_id=product.id,
        warehouse_id=warehouse.id,
        stock_alert_id=stock_alert_id,
    ):
        payload = dict(row.payload_json or {})
        payload["current_stock"] = str(current_stock)
        payload["minimum_stock_threshold"] = str(threshold)
        payload["alert_status"] = "ACTIVE"
        payload["stock_alert_id"] = str(stock_alert_id)
        if reference_number:
            payload["reference_number"] = reference_number
        payload.pop("resolved_at", None)
        payload["target"] = _deep_link_target(screen="low_stock")
        row.title = title
        row.message = message
        row.payload_json = _clean_payload(payload)
        flag_modified(row, "payload_json")
        db.add(row)
        updated.append(row)
    db.flush()
    return updated


def resolve_low_stock_notifications(
    db: Session,
    *,
    product: Product,
    warehouse: Warehouse,
    current_stock: Decimal,
    stock_alert_id: UUID,
    reference_number: str | None = None,
) -> list[Notification]:
    """Stock healthy again: flip open LOW_STOCK cards to RESOLVED (same rows)."""
    threshold = product.minimum_stock_threshold
    resolved_at = utc_now().isoformat()
    title = f"Resolved: {product.sku} @ {warehouse.warehouse_code}"
    message = f"qty {current_stock} > min {threshold}"
    updated: list[Notification] = []
    for row in _open_low_stock_rows(
        db,
        product_id=product.id,
        warehouse_id=warehouse.id,
        stock_alert_id=stock_alert_id,
    ):
        payload = dict(row.payload_json or {})
        payload["current_stock"] = str(current_stock)
        payload["minimum_stock_threshold"] = str(threshold)
        payload["alert_status"] = "RESOLVED"
        payload["resolved_at"] = resolved_at
        payload["stock_alert_id"] = str(stock_alert_id)
        if reference_number:
            payload["reference_number"] = reference_number
        payload["target"] = _deep_link_target(screen="inventory")
        row.title = title
        row.message = message
        row.payload_json = _clean_payload(payload)
        flag_modified(row, "payload_json")
        db.add(row)
        updated.append(row)
    db.flush()
    return updated


def apply_low_stock_alert_sync(
    db: Session,
    *,
    sync_result: str,
    alert,
    product: Product,
    warehouse: Warehouse,
    current_stock: Decimal,
    reference_number: str | None = None,
) -> list[Notification]:
    """Map alert sync outcome → create / refresh / resolve LOW_STOCK inbox rows."""
    if alert is None:
        return []
    if sync_result == AlertSyncResult.CREATED:
        return notify_low_stock(
            db,
            product=product,
            warehouse=warehouse,
            current_stock=current_stock,
            stock_alert_id=alert.id,
            reference_number=reference_number,
        )
    if sync_result == AlertSyncResult.REFRESHED:
        return refresh_open_low_stock(
            db,
            product=product,
            warehouse=warehouse,
            current_stock=current_stock,
            stock_alert_id=alert.id,
            reference_number=reference_number,
        )
    if sync_result == AlertSyncResult.RESOLVED:
        return resolve_low_stock_notifications(
            db,
            product=product,
            warehouse=warehouse,
            current_stock=current_stock,
            stock_alert_id=alert.id,
            reference_number=reference_number,
        )
    return []


def list_notifications(
    db: Session,
    current: CurrentUser,
    *,
    q: str | None = None,
    unread_only: bool | None = None,
    event_type: str | None = None,
    alert_status: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> NotificationListResponse:
    if "notification.list" not in current.permission_names:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to view notifications.",
        )

    if event_type is not None and event_type not in NotificationEventType.ALL:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "Invalid event_type. Use one of: "
                + ", ".join(NotificationEventType.ALL)
            ),
        )
    if alert_status is not None and alert_status not in ("ACTIVE", "RESOLVED"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid alert_status. Use ACTIVE or RESOLVED.",
        )

    filters = [Notification.recipient_user_id == current.id]
    if q:
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Notification.title.ilike(pattern),
                Notification.message.ilike(pattern),
            )
        )
    if unread_only is True:
        filters.append(Notification.is_read.is_(False))
    elif unread_only is False:
        filters.append(Notification.is_read.is_(True))
    if event_type is not None:
        filters.append(Notification.event_type == event_type)
    if alert_status is not None:
        # LOW_STOCK cycle status lives in payload.alert_status (missing ⇒ ACTIVE).
        status_txt = Notification.payload_json["alert_status"].as_string()
        if alert_status == "ACTIVE":
            filters.append(Notification.event_type == NotificationEventType.LOW_STOCK)
            filters.append(or_(status_txt == "ACTIVE", status_txt.is_(None)))
        else:
            filters.append(Notification.event_type == NotificationEventType.LOW_STOCK)
            filters.append(status_txt == "RESOLVED")

    total = db.scalar(
        select(func.count()).select_from(Notification).where(*filters)
    ) or 0
    unread_count = db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(
            Notification.recipient_user_id == current.id,
            Notification.is_read.is_(False),
        )
    ) or 0

    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    offset = (page - 1) * page_size
    rows = db.scalars(
        select(Notification)
        .where(*filters)
        .options(*_notif_load_options())
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .offset(offset)
        .limit(page_size)
    ).unique().all()

    return NotificationListResponse(
        items=[_to_response(r) for r in rows],
        total=int(total),
        page=page,
        page_size=page_size,
        unread_count=int(unread_count),
    )


def get_notification(
    db: Session,
    current: CurrentUser,
    notification_id: UUID,
) -> NotificationResponse:
    if "notification.list" not in current.permission_names:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to view notifications.",
        )
    row = db.scalars(
        select(Notification)
        .where(
            Notification.id == notification_id,
            Notification.recipient_user_id == current.id,
        )
        .options(*_notif_load_options())
    ).unique().first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notification not found.",
        )
    return _to_response(row)


def mark_read(
    db: Session,
    current: CurrentUser,
    notification_id: UUID,
) -> NotificationReadResponse:
    if "notification.list" not in current.permission_names:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to update notifications.",
        )
    row = db.scalars(
        select(Notification)
        .where(
            Notification.id == notification_id,
            Notification.recipient_user_id == current.id,
        )
        .options(*_notif_load_options())
    ).unique().first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notification not found.",
        )
    row.is_read = True
    db.add(row)
    db.commit()
    row = db.scalars(
        select(Notification)
        .where(Notification.id == notification_id)
        .options(*_notif_load_options())
    ).unique().first()
    assert row is not None
    return NotificationReadResponse(
        message="Notification marked as read.",
        notification=_to_response(row),
    )


def mark_all_read(
    db: Session,
    current: CurrentUser,
) -> NotificationReadAllResponse:
    if "notification.list" not in current.permission_names:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to update notifications.",
        )
    result = db.execute(
        update(Notification)
        .where(
            Notification.recipient_user_id == current.id,
            Notification.is_read.is_(False),
        )
        .values(is_read=True)
    )
    db.commit()
    return NotificationReadAllResponse(
        message="All notifications marked as read.",
        updated=int(result.rowcount or 0),
    )
