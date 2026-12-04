"""Inventory HTTP routes — thin wrappers; rules live in inventory_service."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_permission
from app.database.connection import get_db
from app.schemas.inventories import (
    InventoryListResponse,
    InventoryResponse,
    StockAdjustRequest,
    StockInRequest,
    StockMutationResponse,
    StockOutRequest,
    StockTransferCreateRequest,
    StockTransferListResponse,
    StockTransferResponse,
)
from app.services import idempotency_service, inventory_service

router = APIRouter(prefix="/inventories", tags=["Inventory"])

# Static paths (transfers, stock-in, …) are registered before /{inventory_id}
# so FastAPI does not treat those segments as UUIDs.

_IDEMPOTENCY_HEADER = (
    "Optional. Send a unique key (8–128 chars, e.g. UUID) per user action so "
    "retries/double-clicks replay the same result instead of mutating stock twice."
)


class _IdemHold:
    __slots__ = ("context", "response")

    def __init__(self) -> None:
        self.context = None
        self.response: JSONResponse | None = None


def _begin_idempotency(
    db: Session,
    *,
    user_id: UUID,
    key: str | None,
    route: str,
    body: dict[str, Any],
) -> _IdemHold:
    hold = _IdemHold()
    begun = idempotency_service.begin(
        db,
        user_id=user_id,
        key=key,
        route=route,
        body=body,
    )
    if begun.replay is not None:
        hold.response = JSONResponse(
            content=begun.replay.body,
            status_code=begun.replay.status_code,
            headers={"Idempotency-Replayed": "true"},
        )
        return hold
    hold.context = begun.context
    return hold


@router.get(
    "",
    response_model=InventoryListResponse,
    summary="List on-hand inventory",
)
def list_inventories(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("inventory.list"))],
    warehouse_code: Annotated[str | None, Query(max_length=30)] = None,
    product_id: Annotated[UUID | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=255)] = None,
    low_stock_only: Annotated[bool | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return inventory_service.list_inventories(
        db,
        current,
        warehouse_code=warehouse_code,
        product_id=product_id,
        q=q,
        low_stock_only=low_stock_only,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/transfers",
    response_model=StockTransferListResponse,
    summary="List stock transfers",
)
def list_transfers(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("inventory.list"))],
    q: Annotated[str | None, Query(max_length=255)] = None,
    source_warehouse_code: Annotated[str | None, Query(max_length=30)] = None,
    destination_warehouse_code: Annotated[str | None, Query(max_length=30)] = None,
    date_from: Annotated[datetime | None, Query()] = None,
    date_to: Annotated[datetime | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return inventory_service.list_transfers(
        db,
        current,
        q=q,
        source_warehouse_code=source_warehouse_code,
        destination_warehouse_code=destination_warehouse_code,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/transfers",
    response_model=StockTransferResponse,
    status_code=201,
    summary="Create stock transfer",
    responses={409: {"description": "Idempotency-Key conflict or insufficient stock"}},
)
def create_transfer(
    payload: StockTransferCreateRequest,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("inventory.transfer"))],
    idempotency_key: Annotated[
        str | None,
        Header(alias="Idempotency-Key", description=_IDEMPOTENCY_HEADER),
    ] = None,
):
    hold = _begin_idempotency(
        db,
        user_id=current.id,
        key=idempotency_key,
        route=idempotency_service.ROUTE_TRANSFER,
        body=payload.model_dump(mode="json"),
    )
    if hold.response is not None:
        return hold.response
    return inventory_service.create_transfer(
        db, current, payload, idempotency=hold.context
    )


@router.get(
    "/transfers/{transfer_id}",
    response_model=StockTransferResponse,
    summary="Get stock transfer",
    description="Transfer detail including product lines.",
)
def get_transfer(
    transfer_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("inventory.view"))],
):
    return inventory_service.get_transfer(db, current, transfer_id)


@router.post(
    "/stock-in",
    response_model=StockMutationResponse,
    status_code=201,
    summary="Stock-in",
    responses={409: {"description": "Idempotency-Key conflict"}},
)
def stock_in(
    payload: StockInRequest,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("inventory.stock_in"))],
    idempotency_key: Annotated[
        str | None,
        Header(alias="Idempotency-Key", description=_IDEMPOTENCY_HEADER),
    ] = None,
):
    hold = _begin_idempotency(
        db,
        user_id=current.id,
        key=idempotency_key,
        route=idempotency_service.ROUTE_STOCK_IN,
        body=payload.model_dump(mode="json"),
    )
    if hold.response is not None:
        return hold.response
    return inventory_service.stock_in(db, current, payload, idempotency=hold.context)


@router.post(
    "/stock-out",
    response_model=StockMutationResponse,
    summary="Stock-out",
    responses={409: {"description": "Idempotency-Key conflict or insufficient stock"}},
)
def stock_out(
    payload: StockOutRequest,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("inventory.stock_out"))],
    idempotency_key: Annotated[
        str | None,
        Header(alias="Idempotency-Key", description=_IDEMPOTENCY_HEADER),
    ] = None,
):
    hold = _begin_idempotency(
        db,
        user_id=current.id,
        key=idempotency_key,
        route=idempotency_service.ROUTE_STOCK_OUT,
        body=payload.model_dump(mode="json"),
    )
    if hold.response is not None:
        return hold.response
    return inventory_service.stock_out(db, current, payload, idempotency=hold.context)


@router.post(
    "/adjust",
    response_model=StockMutationResponse,
    summary="Stock adjustment",
    responses={409: {"description": "Idempotency-Key conflict or invalid adjustment"}},
)
def adjust_stock(
    payload: StockAdjustRequest,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("inventory.adjust"))],
    idempotency_key: Annotated[
        str | None,
        Header(alias="Idempotency-Key", description=_IDEMPOTENCY_HEADER),
    ] = None,
):
    hold = _begin_idempotency(
        db,
        user_id=current.id,
        key=idempotency_key,
        route=idempotency_service.ROUTE_ADJUST,
        body=payload.model_dump(mode="json"),
    )
    if hold.response is not None:
        return hold.response
    return inventory_service.adjust_stock(
        db, current, payload, idempotency=hold.context
    )


@router.get(
    "/{inventory_id}",
    response_model=InventoryResponse,
    summary="Get inventory row",
)
def get_inventory(
    inventory_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("inventory.view"))],
):
    return inventory_service.get_inventory(db, current, inventory_id)
