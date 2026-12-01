from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel


class StockAlertResponse(BaseModel):
    id: UUID
    product_id: UUID
    sku: str
    product_name: str
    unit_code: str
    warehouse_id: UUID
    warehouse_code: str
    warehouse_name: str
    current_quantity: Decimal
    minimum_stock_threshold: Decimal
    status: str
    triggered_at: datetime
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class StockAlertListResponse(BaseModel):
    items: list[StockAlertResponse]
    total: int
    page: int
    page_size: int
