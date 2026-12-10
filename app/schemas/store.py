from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field


class StoreWarehouseItem(BaseModel):
    id: UUID
    warehouse_code: str
    name: str
    location: str


class StoreWarehouseListResponse(BaseModel):
    items: list[StoreWarehouseItem]


class StoreWarehouseSelectRequest(BaseModel):
    warehouse_id: UUID


class StoreWarehouseSelectResponse(BaseModel):
    cart_id: UUID
    warehouse: StoreWarehouseItem
    cart_cleared: bool = Field(
        description=(
            "Always false for multi-warehouse carts (other warehouse carts are kept). "
            "Retained for API compatibility."
        ),
    )
    message: str


class StoreProductImage(BaseModel):
    id: UUID
    image_url: str
    is_primary: bool
    sort_order: int


class StoreProductListItem(BaseModel):
    id: UUID
    sku: str
    name: str
    category_id: UUID
    category_name: str
    unit_code: str
    unit_label: str
    price: Decimal
    currency: str = "INR"
    available_qty: Decimal
    primary_image_url: str | None
    images: list[StoreProductImage]


class StoreProductResponse(StoreProductListItem):
    description: str | None = None
    warehouse_id: UUID
    warehouse_code: str
    warehouse_name: str


class StoreProductListResponse(BaseModel):
    warehouse_id: UUID
    warehouse_code: str
    warehouse_name: str
    items: list[StoreProductListItem]
    total: int
    page: int
    page_size: int
