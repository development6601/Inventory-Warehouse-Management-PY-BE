from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class NotificationResponse(BaseModel):
    id: UUID
    event_type: str
    title: str
    message: str
    # Product / warehouse identity once (not repeated inside payload).
    product_id: UUID | None = None
    product_sku: str | None = None
    product_name: str | None = None
    warehouse_id: UUID | None = None
    warehouse_code: str | None = None
    warehouse_name: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    is_read: bool
    created_at: datetime


class NotificationListResponse(BaseModel):
    items: list[NotificationResponse]
    total: int
    page: int
    page_size: int
    unread_count: int


class NotificationReadResponse(BaseModel):
    message: str
    notification: NotificationResponse


class NotificationReadAllResponse(BaseModel):
    message: str
    updated: int
