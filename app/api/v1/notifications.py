from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_permission
from app.database.connection import get_db
from app.schemas.notifications import (
    NotificationListResponse,
    NotificationReadAllResponse,
    NotificationReadResponse,
    NotificationResponse,
)
from app.services import notification_service

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get("", response_model=NotificationListResponse, summary="List my notifications")
def list_my_notifications(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("notification.list"))],
    unread_only: Annotated[bool | None, Query()] = None,
    event_type: Annotated[
        str | None,
        Query(
            description=(
                "Filter by operation: STOCK_IN, STOCK_OUT, STOCK_ADJUST, "
                "STOCK_TRANSFER, LOW_STOCK"
            ),
        ),
    ] = None,
    alert_status: Annotated[
        str | None,
        Query(description="For low-stock cards: ACTIVE or RESOLVED"),
    ] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return notification_service.list_notifications(
        db,
        current,
        unread_only=unread_only,
        event_type=event_type,
        alert_status=alert_status,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/read-all",
    response_model=NotificationReadAllResponse,
    summary="Mark all notifications read",
)
def mark_all_notifications_read(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("notification.list"))],
):
    return notification_service.mark_all_read(db, current)


@router.get(
    "/{notification_id}",
    response_model=NotificationResponse,
    summary="Get one notification",
)
def get_my_notification(
    notification_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("notification.list"))],
):
    return notification_service.get_notification(db, current, notification_id)


@router.post(
    "/{notification_id}/read",
    response_model=NotificationReadResponse,
    summary="Mark notification read",
)
def mark_notification_read(
    notification_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("notification.list"))],
):
    return notification_service.mark_read(db, current, notification_id)
