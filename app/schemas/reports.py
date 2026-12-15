from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel


class ReportSummaryResponse(BaseModel):
    products_active: int
    warehouses_active: int
    low_stock_rows: int
    active_alerts: int


class ValuationLineItem(BaseModel):
    sku: str
    product_name: str
    warehouse_code: str
    current_stock: Decimal
    unit_code: str
    price: Decimal
    line_value: Decimal


class ValuationReportResponse(BaseModel):
    total_valuation: Decimal
    currency_note: str
    included_rows: int
    excluded_no_price_count: int
    message: str | None
    excluded_skus: list[str]
    items: list[ValuationLineItem]


class LowStockReportItem(BaseModel):
    sku: str
    product_name: str
    unit_code: str
    warehouse_code: str
    current_stock: Decimal
    minimum_stock_threshold: Decimal
    active_alert_id: UUID | None


class LowStockReportResponse(BaseModel):
    items: list[LowStockReportItem]
    total: int
    page: int
    page_size: int


class WarehouseStockLineItem(BaseModel):
    sku: str
    product_name: str
    unit_code: str
    current_stock: Decimal
    minimum_stock_threshold: Decimal
    is_low_stock: bool


class WarehouseStockGroup(BaseModel):
    warehouse_code: str
    warehouse_name: str
    items: list[WarehouseStockLineItem]


class WarehouseStockReportResponse(BaseModel):
    warehouses: list[WarehouseStockGroup]


class MovementReportFilters(BaseModel):
    date_from: date
    date_to: date
    warehouse_code: str | None
    transaction_type: str | None


class MovementReportSummary(BaseModel):
    in_qty: Decimal
    out_qty: Decimal
    adjustment_qty: Decimal
    transfer_qty: Decimal
    transaction_count: int


class MovementReportItem(BaseModel):
    id: UUID
    transaction_type: str
    sku: str
    product_name: str
    warehouse_code: str
    quantity_before: Decimal
    quantity_after: Decimal
    quantity_delta: Decimal
    reference_number: str
    transfer_direction: str | None
    performed_by_name: str
    created_at: datetime


class MovementReportResponse(BaseModel):
    filters: MovementReportFilters
    summary: MovementReportSummary
    items: list[MovementReportItem]
    total: int
    page: int
    page_size: int


class MonthlySalesPeriodItem(BaseModel):
    period: str
    generated_at: datetime
    line_count: int


class MonthlySalesPeriodsResponse(BaseModel):
    periods: list[MonthlySalesPeriodItem]
    total: int


class MonthlySalesLineItem(BaseModel):
    sku: str
    product_name: str
    unit_code: str
    quantity_sold: Decimal


class MonthlySalesDetailResponse(BaseModel):
    period: str
    generated_at: datetime
    items: list[MonthlySalesLineItem]
    total: int
    page: int
    page_size: int
