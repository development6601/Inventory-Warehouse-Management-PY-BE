from __future__ import annotations

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_permission
from app.database.connection import get_db
from app.schemas.reports import (
    LowStockReportResponse,
    MonthlySalesDetailResponse,
    MonthlySalesPeriodsResponse,
    MovementReportResponse,
    ReportSummaryResponse,
    ValuationReportResponse,
    WarehouseStockReportResponse,
)
from app.services import report_service

router = APIRouter(prefix="/reports", tags=["Reports"])


@router.get(
    "/summary",
    response_model=ReportSummaryResponse,
    summary="Dashboard totals",
)
def report_summary(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("report.summary"))],
):
    _ = current
    return report_service.summary_report(db)


@router.get(
    "/valuation",
    response_model=ValuationReportResponse,
    summary="Current stock valuation",
)
def report_valuation(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("report.valuation"))],
    warehouse_code: Annotated[str | None, Query(max_length=30)] = None,
):
    _ = current
    return report_service.valuation_report(db, warehouse_code=warehouse_code)


@router.get(
    "/low-stock",
    response_model=LowStockReportResponse,
    summary="Low-stock product report",
)
def report_low_stock(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("report.low_stock"))],
    warehouse_code: Annotated[str | None, Query(max_length=30)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    _ = current
    return report_service.low_stock_report(
        db,
        warehouse_code=warehouse_code,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/warehouse-stock",
    response_model=WarehouseStockReportResponse,
    summary="Warehouse-wise current stock",
)
def report_warehouse_stock(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[
        CurrentUser,
        Depends(require_permission("report.warehouse_stock")),
    ],
    warehouse_code: Annotated[str | None, Query(max_length=30)] = None,
):
    _ = current
    return report_service.warehouse_stock_report(db, warehouse_code=warehouse_code)


@router.get(
    "/movements",
    response_model=MovementReportResponse,
    summary="Inventory movement report",
)
def report_movements(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("report.movements"))],
    date_from: Annotated[date, Query()],
    date_to: Annotated[date, Query()],
    warehouse_code: Annotated[str | None, Query(max_length=30)] = None,
    product_id: Annotated[UUID | None, Query()] = None,
    transaction_type: Annotated[str | None, Query(max_length=30)] = None,
    q: Annotated[str | None, Query(max_length=255)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    _ = current
    return report_service.movements_report(
        db,
        date_from=date_from,
        date_to=date_to,
        warehouse_code=warehouse_code,
        product_id=product_id,
        transaction_type=transaction_type,
        q=q,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/monthly-sales",
    response_model=MonthlySalesPeriodsResponse | MonthlySalesDetailResponse,
    summary="Monthly sales snapshots",
    description=(
        "Admin only. Without `period`, lists available YYYY-MM snapshots. "
        "With `period`, returns company-wide product quantities sold that month."
    ),
)
def report_monthly_sales(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[
        CurrentUser, Depends(require_permission("report.monthly_sales"))
    ],
    period: Annotated[
        str | None,
        Query(max_length=7, description="YYYY-MM; omit to list periods"),
    ] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    _ = current
    return report_service.monthly_sales_report(
        db,
        period=period,
        page=page,
        page_size=page_size,
    )
