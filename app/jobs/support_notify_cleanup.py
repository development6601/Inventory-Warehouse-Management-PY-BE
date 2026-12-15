"""Mark old unread support notifications as read (F2 job 3 — required)."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import Notification
from app.models.constants import NotificationEventType
from app.models.mixins import utc_now


def run_support_notify_cleanup(db: Session) -> str:
    days = max(int(settings.support_notify_retention_days), 1)
    cutoff = utc_now() - timedelta(days=days)
    support_types = (
        NotificationEventType.SUPPORT_CHAT_NEW,
        NotificationEventType.SUPPORT_MESSAGE,
    )
    ids = list(
        db.scalars(
            select(Notification.id).where(
                Notification.event_type.in_(support_types),
                Notification.is_read.is_(False),
                Notification.created_at < cutoff,
            )
        ).all()
    )
    if not ids:
        return "cleaned=0"
    db.execute(
        update(Notification)
        .where(Notification.id.in_(ids))
        .values(is_read=True)
    )
    db.flush()
    return f"cleaned={len(ids)}"
