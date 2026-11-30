from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel


class InventoryTransactionResponse(BaseModel):
    id: UUID
    transaction_type: str
    product_id: UUID
    sku: str
    product_name: str
    warehouse_id: UUID
    warehouse_code: str
    quantity_before: Decimal
    quantity_after: Decimal
    quantity_delta: Decimal
    reference_number: str
    reason: str | None
    transfer_id: UUID | None
    transfer_direction: str | None
    performed_by_id: UUID
    performed_by_name: str
    created_at: datetime


class InventoryTransactionListResponse(BaseModel):
    items: list[InventoryTransactionResponse]
    total: int
    page: int
    page_size: int
