from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class InventoryResponse(BaseModel):
    id: UUID
    product_id: UUID
    sku: str
    product_name: str
    unit_code: str
    warehouse_id: UUID
    warehouse_code: str
    warehouse_name: str
    current_stock: Decimal
    minimum_stock_threshold: Decimal
    is_low_stock: bool
    created_at: datetime
    updated_at: datetime


class InventoryListResponse(BaseModel):
    items: list[InventoryResponse]
    total: int
    page: int
    page_size: int


class StockMutationResponse(BaseModel):
    inventory: InventoryResponse
    reference_number: str
    transaction_id: UUID
    message: str


class StockInRequest(BaseModel):
    """Receive stock into a warehouse.

    Identify the product with **exactly one** of `product_id` or `sku` (not both).
    """

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "warehouse_code": "W1",
                    "sku": "RICE-1KG",
                    "quantity": "25.000",
                    "notes": "PO-1001 delivery",
                },
                {
                    "warehouse_code": "W1",
                    "product_id": "00000000-0000-0000-0000-000000000001",
                    "quantity": "10.000",
                    "notes": None,
                },
            ]
        }
    )

    warehouse_code: str = Field(
        min_length=1,
        max_length=30,
        description="Warehouse short code, e.g. W1.",
    )
    product_id: UUID | None = Field(
        default=None,
        description="Product UUID. Send this **OR** sku — not both.",
    )
    sku: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        description="Product SKU. Send this **OR** product_id — not both.",
    )
    quantity: Decimal = Field(gt=0, max_digits=14, decimal_places=3)
    notes: str | None = Field(
        default=None,
        description="Optional note (stored on the IN history row).",
    )

    @field_validator("warehouse_code")
    @classmethod
    def normalize_warehouse_code(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned:
            raise ValueError("Warehouse code is required.")
        return cleaned

    @field_validator("sku")
    @classmethod
    def strip_sku(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("SKU cannot be empty.")
        return cleaned

    @field_validator("notes")
    @classmethod
    def strip_notes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def require_product_identity(self) -> StockInRequest:
        if self.product_id is None and self.sku is None:
            raise ValueError("Either product_id or sku is required (exactly one).")
        if self.product_id is not None and self.sku is not None:
            raise ValueError("Provide only one of product_id or sku — not both.")
        return self


class StockOutRequest(StockInRequest):
    """Issue/consume stock from a warehouse.

    Identify the product with **exactly one** of `product_id` or `sku` (not both).
    """

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "warehouse_code": "W1",
                    "sku": "RICE-1KG",
                    "quantity": "2.000",
                    "notes": "Kitchen issue",
                }
            ]
        }
    )


class StockAdjustRequest(BaseModel):
    """Signed stock correction. `reason` is required.

    Identify the product with **exactly one** of `product_id` or `sku` (not both).
    """

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "warehouse_code": "W1",
                    "sku": "RICE-1KG",
                    "quantity_delta": "-1.500",
                    "reason": "Damaged bag — write-off",
                }
            ]
        }
    )

    warehouse_code: str = Field(
        min_length=1,
        max_length=30,
        description="Warehouse short code, e.g. W1.",
    )
    product_id: UUID | None = Field(
        default=None,
        description="Product UUID. Send this **OR** sku — not both.",
    )
    sku: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        description="Product SKU. Send this **OR** product_id — not both.",
    )
    quantity_delta: Decimal = Field(
        max_digits=14,
        decimal_places=3,
        description="Signed change (+ add / − remove). Must not be zero.",
    )
    reason: str = Field(
        min_length=1,
        description="Required explanation for the adjustment.",
    )

    @field_validator("warehouse_code")
    @classmethod
    def normalize_warehouse_code(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned:
            raise ValueError("Warehouse code is required.")
        return cleaned

    @field_validator("sku")
    @classmethod
    def strip_sku(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("SKU cannot be empty.")
        return cleaned

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Reason is required for stock adjustment.")
        return cleaned

    @model_validator(mode="after")
    def validate_adjust(self) -> StockAdjustRequest:
        if self.product_id is None and self.sku is None:
            raise ValueError("Either product_id or sku is required (exactly one).")
        if self.product_id is not None and self.sku is not None:
            raise ValueError("Provide only one of product_id or sku — not both.")
        if self.quantity_delta == 0:
            raise ValueError("quantity_delta must not be zero.")
        return self


class TransferItemRequest(BaseModel):
    """One product line on a transfer.

    Identify the product with **exactly one** of `product_id` or `sku` (not both).
    """

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"sku": "RICE-1KG", "quantity": "5.000"},
                {
                    "product_id": "00000000-0000-0000-0000-000000000001",
                    "quantity": "3.000",
                },
            ]
        }
    )

    product_id: UUID | None = Field(
        default=None,
        description="Product UUID. Send this **OR** sku — not both.",
    )
    sku: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        description="Product SKU. Send this **OR** product_id — not both.",
    )
    quantity: Decimal = Field(gt=0, max_digits=14, decimal_places=3)

    @field_validator("sku")
    @classmethod
    def strip_sku(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("SKU cannot be empty.")
        return cleaned

    @model_validator(mode="after")
    def require_product_identity(self) -> TransferItemRequest:
        if self.product_id is None and self.sku is None:
            raise ValueError(
                "Either product_id or sku is required for each item (exactly one)."
            )
        if self.product_id is not None and self.sku is not None:
            raise ValueError(
                "Provide only one of product_id or sku per item — not both."
            )
        return self


class StockTransferCreateRequest(BaseModel):
    """Move stock between warehouses (one or more product lines).

    Each item must use **exactly one** of `product_id` or `sku`.
    """

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "source_warehouse_code": "W1",
                    "destination_warehouse_code": "W2",
                    "reason": "Rebalance",
                    "items": [{"sku": "RICE-1KG", "quantity": "5.000"}],
                }
            ]
        }
    )

    source_warehouse_code: str = Field(min_length=1, max_length=30)
    destination_warehouse_code: str = Field(min_length=1, max_length=30)
    reason: str | None = Field(
        default=None,
        description="Optional why for the transfer (stored with who).",
    )
    items: list[TransferItemRequest] = Field(
        min_length=1,
        description="Product lines. Each line: product_id OR sku (exactly one).",
    )

    @field_validator("source_warehouse_code", "destination_warehouse_code")
    @classmethod
    def normalize_warehouse_code(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned:
            raise ValueError("Warehouse code is required.")
        return cleaned

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def validate_transfer(self) -> StockTransferCreateRequest:
        if self.source_warehouse_code == self.destination_warehouse_code:
            raise ValueError("Source and destination warehouses must be different.")
        return self


class TransferItemResponse(BaseModel):
    id: UUID
    product_id: UUID
    sku: str
    product_name: str
    quantity: Decimal


class StockTransferResponse(BaseModel):
    id: UUID
    reference_number: str
    source_warehouse_id: UUID
    source_warehouse_code: str
    destination_warehouse_id: UUID
    destination_warehouse_code: str
    reason: str | None
    transferred_by_id: UUID
    transferred_by_name: str
    items: list[TransferItemResponse]
    created_at: datetime
    updated_at: datetime


class StockTransferListItem(BaseModel):
    id: UUID
    reference_number: str
    source_warehouse_code: str
    destination_warehouse_code: str
    reason: str | None
    transferred_by_name: str
    items_count: int
    created_at: datetime


class StockTransferListResponse(BaseModel):
    items: list[StockTransferListItem]
    total: int
    page: int
    page_size: int
