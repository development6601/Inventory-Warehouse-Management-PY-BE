"""Warehouse-scoped customer support chat (human ↔ human, Socket.IO + DB history).

Isolation rule:
  - One ``support_chats`` row per (customer, warehouse).
  - W1 Staff/Manager see only W1 chats; W2 cannot see W1.
  - Admin may access any warehouse chat.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.deps import CurrentUser, ensure_permission
from app.models import (
    Customer,
    SupportChat,
    SupportMessage,
    User,
    Warehouse,
)
from app.models.constants import RoleCode
from app.realtime.socket import emit_support_message_after_commit
from app.schemas.support import (
    SupportChatListResponse,
    SupportChatOpenRequest,
    SupportChatResponse,
    SupportCustomerBrief,
    SupportMessageCreateRequest,
    SupportMessageListResponse,
    SupportMessageResponse,
    SupportWarehouseBrief,
)
from app.services import customer_service


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _preview(body: str, limit: int = 80) -> str:
    text = " ".join(body.split())
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _warehouse_brief(warehouse: Warehouse) -> SupportWarehouseBrief:
    return SupportWarehouseBrief(
        id=warehouse.id,
        warehouse_code=warehouse.warehouse_code,
        name=warehouse.name,
    )


def _customer_brief(customer: Customer) -> SupportCustomerBrief:
    return SupportCustomerBrief(id=customer.id, name=customer.name)


def _latest_preview(db: Session, chat_id: UUID) -> str | None:
    row = db.scalar(
        select(SupportMessage)
        .where(SupportMessage.chat_id == chat_id)
        .order_by(SupportMessage.created_at.desc())
        .limit(1)
    )
    return _preview(row.body) if row is not None else None


def serialize_chat(db: Session, chat: SupportChat) -> SupportChatResponse:
    return SupportChatResponse(
        id=chat.id,
        warehouse=_warehouse_brief(chat.warehouse),
        customer=_customer_brief(chat.customer),
        last_message_at=chat.last_message_at,
        last_message_preview=_latest_preview(db, chat.id),
        created_at=chat.created_at,
    )


def serialize_message(message: SupportMessage) -> SupportMessageResponse:
    sender = message.sender
    role = sender.role.code if sender is not None and sender.role is not None else ""
    return SupportMessageResponse(
        id=message.id,
        chat_id=message.chat_id,
        sender_user_id=message.sender_user_id,
        sender_name=sender.name if sender is not None else "Unknown",
        sender_role=role,
        body=message.body,
        created_at=message.created_at,
    )


def _load_chat(db: Session, chat_id: UUID) -> SupportChat | None:
    return db.scalar(
        select(SupportChat)
        .where(SupportChat.id == chat_id)
        .options(
            joinedload(SupportChat.warehouse),
            joinedload(SupportChat.customer),
        )
    )


def assert_can_access_chat(db: Session, current: CurrentUser, chat: SupportChat) -> None:
    """Raise 404-style denial so we do not leak chat existence across warehouses."""
    if current.role_code == RoleCode.CUSTOMER:
        ensure_permission(current, "support.chat.own")
        customer = customer_service.get_customer_for_user(db, current.id)
        if chat.customer_id != customer.id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Chat not found.",
            )
        return

    ensure_permission(current, "support.chat.warehouse")
    if current.is_admin:
        return
    if current.warehouse_id is None or chat.warehouse_id != current.warehouse_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Chat not found.",
        )


def open_or_get_chat(
    db: Session,
    current: CurrentUser,
    payload: SupportChatOpenRequest,
) -> SupportChatResponse:
    """Customer opens (or reuses) the individual chat with one warehouse."""
    ensure_permission(current, "support.chat.own")
    if current.role_code != RoleCode.CUSTOMER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only customers open support chats with a warehouse.",
        )
    customer = customer_service.get_customer_for_user(db, current.id)
    warehouse = db.get(Warehouse, payload.warehouse_id)
    if warehouse is None or not warehouse.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Warehouse not found or inactive.",
        )

    chat = db.scalar(
        select(SupportChat)
        .where(
            SupportChat.customer_id == customer.id,
            SupportChat.warehouse_id == warehouse.id,
        )
        .with_for_update()
    )
    if chat is None:
        chat = SupportChat(
            customer_id=customer.id,
            warehouse_id=warehouse.id,
        )
        db.add(chat)
        db.commit()
    else:
        db.commit()

    loaded = _load_chat(db, chat.id)
    assert loaded is not None
    return serialize_chat(db, loaded)


def list_chats(
    db: Session,
    current: CurrentUser,
    *,
    warehouse_id: UUID | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> SupportChatListResponse:
    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    filters = []
    needs_customer_join = False
    needs_warehouse_join = False

    if current.role_code == RoleCode.CUSTOMER:
        ensure_permission(current, "support.chat.own")
        customer = customer_service.get_customer_for_user(db, current.id)
        filters.append(SupportChat.customer_id == customer.id)
        if warehouse_id is not None:
            filters.append(SupportChat.warehouse_id == warehouse_id)
    else:
        ensure_permission(current, "support.chat.warehouse")
        if current.is_admin:
            if warehouse_id is not None:
                filters.append(SupportChat.warehouse_id == warehouse_id)
        else:
            if current.warehouse_id is None:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Assign a warehouse before using support chat.",
                )
            # Staff/Manager: hard lock to assigned warehouse (ignore foreign filters).
            if warehouse_id is not None and warehouse_id != current.warehouse_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You can only list support chats for your warehouse.",
                )
            filters.append(SupportChat.warehouse_id == current.warehouse_id)

    if q and q.strip():
        pattern = f"%{q.strip()}%"
        needs_customer_join = True
        needs_warehouse_join = True
        filters.append(
            or_(
                Customer.name.ilike(pattern),
                Customer.phone.ilike(pattern),
                User.email.ilike(pattern),
                Warehouse.warehouse_code.ilike(pattern),
                Warehouse.name.ilike(pattern),
            )
        )

    count_stmt = select(func.count()).select_from(SupportChat)
    stmt = select(SupportChat).options(
        joinedload(SupportChat.warehouse),
        joinedload(SupportChat.customer),
    )
    if needs_customer_join:
        count_stmt = (
            count_stmt.join(Customer, Customer.id == SupportChat.customer_id).join(
                User, User.id == Customer.user_id
            )
        )
        stmt = stmt.join(Customer, Customer.id == SupportChat.customer_id).join(
            User, User.id == Customer.user_id
        )
    if needs_warehouse_join:
        count_stmt = count_stmt.join(
            Warehouse, Warehouse.id == SupportChat.warehouse_id
        )
        stmt = stmt.join(Warehouse, Warehouse.id == SupportChat.warehouse_id)
    if filters:
        count_stmt = count_stmt.where(*filters)
        stmt = stmt.where(*filters)

    total = db.scalar(count_stmt) or 0
    rows = db.scalars(
        stmt.order_by(
            SupportChat.last_message_at.desc().nullslast(),
            SupportChat.created_at.desc(),
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).unique().all()

    return SupportChatListResponse(
        items=[serialize_chat(db, row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


def list_messages(
    db: Session,
    current: CurrentUser,
    chat_id: UUID,
    *,
    page: int = 1,
    page_size: int = 50,
) -> SupportMessageListResponse:
    chat = _load_chat(db, chat_id)
    if chat is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat not found.")
    assert_can_access_chat(db, current, chat)

    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    total = (
        db.scalar(
            select(func.count()).select_from(SupportMessage).where(
                SupportMessage.chat_id == chat_id
            )
        )
        or 0
    )
    # Newest page first for "load older" UIs; reverse to chronological for display.
    rows = list(
        db.scalars(
            select(SupportMessage)
            .where(SupportMessage.chat_id == chat_id)
            .options(joinedload(SupportMessage.sender).joinedload(User.role))
            .order_by(SupportMessage.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).unique().all()
    )
    rows.reverse()
    return SupportMessageListResponse(
        chat_id=chat_id,
        items=[serialize_message(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


def send_message(
    db: Session,
    current: CurrentUser,
    chat_id: UUID,
    payload: SupportMessageCreateRequest,
) -> SupportMessageResponse:
    from app.realtime.socket import emit_notifications_after_commit
    from app.services import notification_service

    chat = _load_chat(db, chat_id)
    if chat is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat not found.")
    assert_can_access_chat(db, current, chat)

    msg = SupportMessage(
        chat_id=chat.id,
        sender_user_id=current.id,
        body=payload.body,
    )
    chat.last_message_at = _now()
    db.add(msg)
    db.add(chat)
    db.flush()

    created_notifs: list = []
    updated_notifs: list = []
    warehouse = chat.warehouse
    warehouse_code = warehouse.warehouse_code if warehouse is not None else "WH"
    if current.role_code == RoleCode.CUSTOMER:
        created_notifs, updated_notifs = notification_service.notify_support_customer_message(
            db,
            chat_id=chat.id,
            warehouse_id=chat.warehouse_id,
            warehouse_code=warehouse_code,
            customer_name=current.user.name,
            body=payload.body,
        )
    else:
        customer = chat.customer
        customer_user_id = customer.user_id if customer is not None else None
        if customer_user_id is not None:
            created_notifs, updated_notifs = notification_service.notify_support_staff_reply(
                db,
                chat_id=chat.id,
                warehouse_id=chat.warehouse_id,
                warehouse_code=warehouse_code,
                customer_user_id=customer_user_id,
                staff_name=current.user.name,
                body=payload.body,
            )

    db.commit()

    loaded = db.scalar(
        select(SupportMessage)
        .where(SupportMessage.id == msg.id)
        .options(joinedload(SupportMessage.sender).joinedload(User.role))
    )
    assert loaded is not None
    response = serialize_message(loaded)
    # Realtime fan-out to everyone currently in this chat room.
    emit_support_message_after_commit(
        response.model_dump(mode="json"),
        chat_id=chat.id,
    )
    emit_notifications_after_commit(created_notifs)
    emit_notifications_after_commit(updated_notifs, event="notification_updated")
    return response


def get_chat(
    db: Session,
    current: CurrentUser,
    chat_id: UUID,
) -> SupportChatResponse:
    chat = _load_chat(db, chat_id)
    if chat is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat not found.")
    assert_can_access_chat(db, current, chat)
    return serialize_chat(db, chat)
