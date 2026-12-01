from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_permission
from app.database.connection import get_db
from app.models.constants import AlertStatus
from app.schemas.stock_alerts import StockAlertListResponse, StockAlertResponse
from app.services import stock_alert_service

router = APIRouter(prefix="/stock-alerts", tags=["Stock Alerts"])


@router.get(
    "",
    response_model=StockAlertListResponse,
    summary="List low-stock alerts",
    description=(
        "In-app low-stock alerts. Default status filter is ACTIVE. "
        "Inactive products/warehouses are hidden. "
        "Admin: all warehouses. Manager: own warehouse only."
    ),
)
def list_stock_alerts(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("alert.list"))],
    status: Annotated[
        str | None,
        Query(description="ACTIVE or RESOLVED. Default ACTIVE."),
    ] = AlertStatus.ACTIVE,
    warehouse_code: Annotated[str | None, Query(max_length=30)] = None,
    product_id: Annotated[UUID | None, Query()] = None,
    sku: Annotated[str | None, Query(max_length=100)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return stock_alert_service.list_alerts(
        db,
        current,
        status_filter=status,
        warehouse_code=warehouse_code,
        product_id=product_id,
        sku=sku,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{alert_id}",
    response_model=StockAlertResponse,
    summary="Get one low-stock alert",
)
def get_stock_alert(
    alert_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("alert.view"))],
):
    return stock_alert_service.get_alert(db, current, alert_id)
