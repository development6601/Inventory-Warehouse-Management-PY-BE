"""Socket.IO server: JWT connect, rooms, emit notification_created after DB commit.

Delivery room per recipient: user:<uuid> (precise inbox push).
Also join admins / warehouse:<id> rooms for presence/scoping (plan).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from uuid import UUID

import socketio
from jwt import PyJWTError
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.core.config import settings
from app.core.security import decode_access_token
from app.database.connection import SessionLocal
from app.models import Notification, User, UserWarehouse
from app.models.constants import RoleCode

logger = logging.getLogger(__name__)

sio = socketio.AsyncServer(
    async_mode="asgi",
    cors_allowed_origins=settings.socket_cors_origins,
    logger=False,
    engineio_logger=False,
)

# Uvicorn's main asyncio loop (set from FastAPI lifespan). Sync route handlers
# run in a threadpool and cannot use get_running_loop() — emit via this instead.
_main_loop: asyncio.AbstractEventLoop | None = None


def bind_event_loop(loop: asyncio.AbstractEventLoop | None) -> None:
    """Remember the ASGI event loop so sync stock routes can push Socket.IO events."""
    global _main_loop
    _main_loop = loop


def _serialize_notification(row: Notification) -> dict[str, Any]:
    from app.services.notification_service import _to_response

    data = _to_response(row).model_dump(mode="json")
    data["recipient_user_id"] = str(row.recipient_user_id)
    return data


def _auth_user_from_token(token: str) -> tuple[UUID, str, UUID | None] | None:
    try:
        payload = decode_access_token(token)
        user_id = UUID(payload["sub"])
        token_version = int(payload.get("tv", 0))
    except (PyJWTError, KeyError, ValueError, TypeError):
        return None

    with SessionLocal() as db:
        user = db.scalar(
            select(User)
            .where(User.id == user_id)
            .options(
                joinedload(User.role),
                joinedload(User.warehouse_assignment),
            )
        )
        if user is None or not user.is_active:
            return None
        if token_version != int(user.token_version or 0):
            return None
        role_code = user.role.code if user.role else ""
        warehouse_id = None
        if user.warehouse_assignment is not None:
            warehouse_id = user.warehouse_assignment.warehouse_id
        return user.id, role_code, warehouse_id


@sio.event
async def connect(sid: str, environ: dict, auth: dict | None = None):
    token = None
    if isinstance(auth, dict):
        token = auth.get("token") or auth.get("access_token")
    if not token:
        # Fallback: query string ?token=
        query = environ.get("QUERY_STRING") or ""
        for part in query.split("&"):
            if part.startswith("token="):
                token = part.split("=", 1)[1]
                break
    if not token:
        logger.info("Socket connect rejected: missing token sid=%s", sid)
        return False

    authed = _auth_user_from_token(token)
    if authed is None:
        logger.info("Socket connect rejected: invalid token sid=%s", sid)
        return False

    user_id, role_code, warehouse_id = authed
    await sio.save_session(
        sid,
        {
            "user_id": str(user_id),
            "role_code": role_code,
            "warehouse_id": str(warehouse_id) if warehouse_id else None,
        },
    )
    await sio.enter_room(sid, f"user:{user_id}")
    if role_code == RoleCode.ADMIN:
        await sio.enter_room(sid, "admins")
    if warehouse_id is not None:
        await sio.enter_room(sid, f"warehouse:{warehouse_id}")
    logger.info(
        "Socket connected sid=%s user=%s role=%s",
        sid,
        user_id,
        role_code,
    )
    return True


@sio.event
async def disconnect(sid: str):
    logger.info("Socket disconnected sid=%s", sid)


async def _emit_notifications(
    notification_ids: list[UUID],
    event: str = "notification_created",
) -> None:
    if not notification_ids:
        return
    with SessionLocal() as db:
        from sqlalchemy.orm import joinedload

        rows = (
            db.scalars(
                select(Notification)
                .where(Notification.id.in_(notification_ids))
                .options(
                    joinedload(Notification.product),
                    joinedload(Notification.warehouse),
                )
            )
            .unique()
            .all()
        )
        payloads = [_serialize_notification(row) for row in rows]

    for payload in payloads:
        room = f"user:{payload['recipient_user_id']}"
        try:
            await sio.emit(event, payload, room=room)
        except Exception:  # noqa: BLE001
            logger.exception(
                "Failed to emit %s for %s",
                event,
                payload.get("id"),
            )


def emit_notifications_after_commit(
    notifications: list[Notification],
    *,
    event: str = "notification_created",
) -> None:
    """Schedule Socket.IO push after successful DB commit (sync callers).

    FastAPI sync endpoints run in a threadpool (no running loop there). Prefer the
    ASGI loop bound at startup via run_coroutine_threadsafe so toasts arrive live.
    """
    ids = [n.id for n in notifications if n is not None and getattr(n, "id", None)]
    if not ids:
        return

    # Already on the asyncio loop (rare for our sync routes).
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_emit_notifications(ids, event))
        return
    except RuntimeError:
        pass

    # Sync threadpool worker → schedule onto uvicorn's main loop.
    loop = _main_loop
    if loop is not None and loop.is_running():
        asyncio.run_coroutine_threadsafe(_emit_notifications(ids, event), loop)
        return

    # Scripts / tests without socket_app lifespan — DB rows still saved.
    logger.warning(
        "No ASGI event loop for Socket.IO emit; skipped live push (%s row(s), event=%s)",
        len(ids),
        event,
    )


async def _emit_order_status(
    payload: dict[str, Any],
    *,
    customer_user_id: UUID | None,
    warehouse_id: UUID | None,
) -> None:
    """Push order_status_updated to the shopper and the warehouse staff room."""
    rooms: list[str] = []
    if customer_user_id is not None:
        rooms.append(f"user:{customer_user_id}")
    if warehouse_id is not None:
        rooms.append(f"warehouse:{warehouse_id}")
    for room in rooms:
        try:
            await sio.emit("order_status_updated", payload, room=room)
        except Exception:  # noqa: BLE001
            logger.exception(
                "Failed to emit order_status_updated to %s for %s",
                room,
                payload.get("order_id"),
            )


def emit_order_status_after_commit(
    payload: dict[str, Any],
    *,
    customer_user_id: UUID | None,
    warehouse_id: UUID | None,
) -> None:
    """Schedule order status Socket.IO push after DB commit (sync route handlers)."""
    if not payload:
        return

    try:
        loop = asyncio.get_running_loop()
        loop.create_task(
            _emit_order_status(
                payload,
                customer_user_id=customer_user_id,
                warehouse_id=warehouse_id,
            )
        )
        return
    except RuntimeError:
        pass

    loop = _main_loop
    if loop is not None and loop.is_running():
        asyncio.run_coroutine_threadsafe(
            _emit_order_status(
                payload,
                customer_user_id=customer_user_id,
                warehouse_id=warehouse_id,
            ),
            loop,
        )
        return

    logger.warning(
        "No ASGI event loop for order_status_updated; skipped live push order=%s",
        payload.get("order_id"),
    )


def _support_chat_room(chat_id: UUID | str) -> str:
    return f"support_chat:{chat_id}"


async def _emit_support_message(payload: dict[str, Any], *, chat_id: UUID) -> None:
    room = _support_chat_room(chat_id)
    try:
        await sio.emit("support_message", payload, room=room)
    except Exception:  # noqa: BLE001
        logger.exception(
            "Failed to emit support_message to %s for message=%s",
            room,
            payload.get("id"),
        )


def emit_support_message_after_commit(
    payload: dict[str, Any],
    *,
    chat_id: UUID,
) -> None:
    """Schedule support_message Socket.IO push after DB commit (sync route handlers)."""
    if not payload or chat_id is None:
        return

    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_emit_support_message(payload, chat_id=chat_id))
        return
    except RuntimeError:
        pass

    loop = _main_loop
    if loop is not None and loop.is_running():
        asyncio.run_coroutine_threadsafe(
            _emit_support_message(payload, chat_id=chat_id),
            loop,
        )
        return

    logger.warning(
        "No ASGI event loop for support_message; skipped live push chat=%s",
        chat_id,
    )


def _current_user_from_session(
    db,
    session: dict[str, Any],
):
    """Rebuild CurrentUser from socket session for authz checks."""
    from app.core.deps import CurrentUser, get_user_permission_names

    user_id = session.get("user_id")
    if not user_id:
        return None
    try:
        uid = UUID(str(user_id))
    except (TypeError, ValueError):
        return None
    user = db.scalar(
        select(User)
        .where(User.id == uid)
        .options(
            joinedload(User.role),
            joinedload(User.warehouse_assignment),
        )
    )
    if user is None or not user.is_active or user.role is None:
        return None
    warehouse_id = None
    if user.warehouse_assignment is not None:
        warehouse_id = user.warehouse_assignment.warehouse_id
    return CurrentUser(
        user=user,
        role_code=user.role.code,
        warehouse_id=warehouse_id,
        permission_names=get_user_permission_names(db, user.role_id),
    )


@sio.event
async def support_join(sid: str, data: dict | None = None):
    """Join support_chat:<id> after verifying the caller may access that chat."""
    session = await sio.get_session(sid)
    chat_id_raw = (data or {}).get("chat_id")
    if not chat_id_raw:
        return {"ok": False, "error": "chat_id is required."}
    try:
        chat_id = UUID(str(chat_id_raw))
    except (TypeError, ValueError):
        return {"ok": False, "error": "Invalid chat_id."}

    from fastapi import HTTPException

    from app.services import support_chat_service

    with SessionLocal() as db:
        current = _current_user_from_session(db, session)
        if current is None:
            return {"ok": False, "error": "Unauthorized."}
        chat = support_chat_service._load_chat(db, chat_id)
        if chat is None:
            return {"ok": False, "error": "Chat not found."}
        try:
            support_chat_service.assert_can_access_chat(db, current, chat)
        except HTTPException as exc:
            return {"ok": False, "error": exc.detail}

    await sio.enter_room(sid, _support_chat_room(chat_id))
    return {"ok": True, "chat_id": str(chat_id)}


@sio.event
async def support_leave(sid: str, data: dict | None = None):
    chat_id_raw = (data or {}).get("chat_id")
    if not chat_id_raw:
        return {"ok": False, "error": "chat_id is required."}
    try:
        chat_id = UUID(str(chat_id_raw))
    except (TypeError, ValueError):
        return {"ok": False, "error": "Invalid chat_id."}
    await sio.leave_room(sid, _support_chat_room(chat_id))
    return {"ok": True, "chat_id": str(chat_id)}


@sio.event
async def support_send(sid: str, data: dict | None = None):
    """Optional realtime send path; persists via the same service as REST."""
    session = await sio.get_session(sid)
    payload = data or {}
    chat_id_raw = payload.get("chat_id")
    body = payload.get("body")
    if not chat_id_raw:
        return {"ok": False, "error": "chat_id is required."}
    try:
        chat_id = UUID(str(chat_id_raw))
    except (TypeError, ValueError):
        return {"ok": False, "error": "Invalid chat_id."}

    from fastapi import HTTPException

    from app.schemas.support import SupportMessageCreateRequest
    from app.services import support_chat_service

    with SessionLocal() as db:
        current = _current_user_from_session(db, session)
        if current is None:
            return {"ok": False, "error": "Unauthorized."}
        try:
            message = support_chat_service.send_message(
                db,
                current,
                chat_id,
                SupportMessageCreateRequest(body=str(body or "")),
            )
        except HTTPException as exc:
            return {"ok": False, "error": exc.detail}
        except Exception as exc:  # noqa: BLE001
            logger.exception("support_send failed sid=%s", sid)
            return {"ok": False, "error": str(exc) or "Send failed."}

    # Ensure sender is in the room so they also see fan-out if needed.
    await sio.enter_room(sid, _support_chat_room(chat_id))
    return {"ok": True, "message": message.model_dump(mode="json")}
