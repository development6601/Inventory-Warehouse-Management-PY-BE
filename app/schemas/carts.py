from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field


class CartItemAddRequest(BaseModel):
    product_id: UUID
    qty: Decimal = Field(
        gt=0,
        max_digits=14,
        decimal_places=3,
        description="For UNIT products, must be a whole number.",
    )


class CartItemUpdateRequest(BaseModel):
    qty: Decimal = Field(
        gt=0,
        max_digits=14,
        decimal_places=3,
        description="For UNIT products, must be a whole number.",
    )


class CartWarehouse(BaseModel):
    id: UUID
    warehouse_code: str
    name: str


class CartItemResponse(BaseModel):
    product_id: UUID
    sku: str
    name: str
    unit_code: str
    unit_label: str
    unit_price: Decimal | None
    qty: Decimal
    line_total: Decimal
    available_qty: Decimal
    is_available: bool = Field(
        description="False when the product is no longer sellable or stock is below qty.",
    )
    primary_image_url: str | None = None


class CartResponse(BaseModel):
    id: UUID
    warehouse: CartWarehouse
    currency: str = "INR"
    items: list[CartItemResponse]
    items_count: int
    subtotal: Decimal
    total: Decimal
    has_unavailable_items: bool
