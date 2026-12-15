"""Server-side scheduled job registry (F2)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin, utc_now


class ScheduledTask(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One row per background job the interval scheduler may run."""

    __tablename__ = "scheduled_tasks"

    task_key: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    interval_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="idle", server_default="idle"
    )
    last_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_run_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("task_key", name="uq_scheduled_tasks_task_key"),
        CheckConstraint(
            "interval_seconds > 0",
            name="ck_scheduled_tasks_interval_positive",
        ),
        CheckConstraint(
            "status IN ('idle', 'running', 'success', 'failed')",
            name="ck_scheduled_tasks_status",
        ),
    )

    def __repr__(self) -> str:
        return f"<ScheduledTask key={self.task_key!r} status={self.status!r}>"
