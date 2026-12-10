from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class SupportChatOpenRequest(BaseModel):
    warehouse_id: UUID


class SupportMessageCreateRequest(BaseModel):
    body: str = Field(min_length=1, max_length=2000)

    @field_validator("body")
    @classmethod
    def strip_body(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("Message cannot be empty.")
        return cleaned


class SupportWarehouseBrief(BaseModel):
    id: UUID
    warehouse_code: str
    name: str


class SupportCustomerBrief(BaseModel):
    id: UUID
    name: str


class SupportChatResponse(BaseModel):
    id: UUID
    warehouse: SupportWarehouseBrief
    customer: SupportCustomerBrief
    last_message_at: datetime | None = None
    last_message_preview: str | None = None
    created_at: datetime


class SupportChatListResponse(BaseModel):
    items: list[SupportChatResponse]
    total: int
    page: int
    page_size: int


class SupportMessageResponse(BaseModel):
    id: UUID
    chat_id: UUID
    sender_user_id: UUID
    sender_name: str
    sender_role: str
    body: str
    created_at: datetime


class SupportMessageListResponse(BaseModel):
    chat_id: UUID
    items: list[SupportMessageResponse]
    total: int
    page: int
    page_size: int
