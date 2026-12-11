from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_current_user
from app.database.connection import get_db
from app.schemas.support import (
    SupportChatListResponse,
    SupportChatOpenRequest,
    SupportChatResponse,
    SupportMessageCreateRequest,
    SupportMessageListResponse,
    SupportMessageResponse,
)
from app.services import support_chat_service

router = APIRouter(prefix="/support", tags=["Support Chat"])


@router.post(
    "/chats/open",
    response_model=SupportChatResponse,
    summary="Open or reuse chat with a warehouse (customer)",
)
def open_chat(
    payload: SupportChatOpenRequest,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
):
    return support_chat_service.open_or_get_chat(db, current, payload)


@router.get(
    "/chats",
    response_model=SupportChatListResponse,
    summary="List support chats (own for customer; warehouse for staff)",
)
def list_chats(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
    warehouse_id: Annotated[UUID | None, Query()] = None,
    q: Annotated[
        str | None,
        Query(max_length=255, description="Search customer name/email or warehouse"),
    ] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return support_chat_service.list_chats(
        db,
        current,
        warehouse_id=warehouse_id,
        q=q,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/chats/{chat_id}",
    response_model=SupportChatResponse,
    summary="Get one support chat",
)
def get_chat(
    chat_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
):
    return support_chat_service.get_chat(db, current, chat_id)


@router.get(
    "/chats/{chat_id}/messages",
    response_model=SupportMessageListResponse,
    summary="List messages in a support chat",
)
def list_messages(
    chat_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
):
    return support_chat_service.list_messages(
        db,
        current,
        chat_id,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/chats/{chat_id}/messages",
    response_model=SupportMessageResponse,
    summary="Send a support message (also pushed over Socket.IO)",
)
def send_message(
    chat_id: UUID,
    payload: SupportMessageCreateRequest,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(get_current_user)],
):
    return support_chat_service.send_message(db, current, chat_id, payload)
