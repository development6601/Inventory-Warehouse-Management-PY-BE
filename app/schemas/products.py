from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import Enum
from uuid import UUID

from pydantic import (
    BaseModel,
    Field,
    field_validator,
    model_validator,
)

from app.models.constants import UnitCode


class ProductUnitCode(str, Enum):
    G = UnitCode.G
    KG = UnitCode.KG
    L = UnitCode.L
    UNIT = UnitCode.UNIT


class ProductImageResponse(BaseModel):
    id: UUID
    image_url: str
    is_primary: bool
    sort_order: int
    created_at: datetime


class ProductCreateRequest(BaseModel):
    """Text/metadata fields for product create.

    Images are *not* here anymore — they arrive as multipart files on the route,
    get uploaded to Cloudinary, then URLs are passed into the service layer.
    Category: provide exactly one of `category_id` or `category_name`.
    """

    sku: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    category_id: UUID | None = Field(
        default=None,
        description=(
            "Existing category UUID. Provide **either** `category_id` **or** "
            "`category_name` — not both."
        ),
    )
    category_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=150,
        description=(
            "Category name (creates if missing, when allowed). Provide **either** "
            "`category_name` **or** `category_id` — not both."
        ),
    )
    unit_code: ProductUnitCode
    minimum_stock_threshold: Decimal = Field(ge=0, max_digits=14, decimal_places=3)
    # Required selling price in INR rupees (same unit as store/orders).
    price: Decimal = Field(ge=0, max_digits=14, decimal_places=2)

    @field_validator("sku", "name")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("This field is required.")
        return cleaned

    @field_validator("category_name")
    @classmethod
    def strip_category_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Category name cannot be empty.")
        return cleaned

    @field_validator("description")
    @classmethod
    def strip_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def validate_category(self) -> ProductCreateRequest:
        if self.category_id is None and self.category_name is None:
            raise ValueError("Either category_id or category_name is required.")
        if self.category_id is not None and self.category_name is not None:
            raise ValueError("Provide only one of category_id or category_name.")
        detail = UnitCode.fractional_value_error(
            self.unit_code.value,
            self.minimum_stock_threshold,
            field="Minimum stock threshold",
        )
        if detail:
            raise ValueError(detail)
        return self


class ProductUpdateRequest(BaseModel):
    """Partial product update."""

    sku: str | None = Field(default=None, min_length=1, max_length=100)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    category_id: UUID | None = None
    category_name: str | None = Field(default=None, min_length=1, max_length=150)
    unit_code: ProductUnitCode | None = None
    minimum_stock_threshold: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=14,
        decimal_places=3,
    )
    # If sent, must be a real price — cannot clear price to null.
    price: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)

    @field_validator("sku", "name")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("This field cannot be empty.")
        return cleaned

    @field_validator("category_name")
    @classmethod
    def strip_category_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Category name cannot be empty.")
        return cleaned

    @field_validator("description")
    @classmethod
    def strip_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def validate_update_fields(self) -> ProductUpdateRequest:
        if self.category_id is not None and self.category_name is not None:
            raise ValueError("Provide only one of category_id or category_name.")
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        # Price may be omitted on PATCH, but cannot be sent as null to clear it.
        if "price" in self.model_fields_set and self.price is None:
            raise ValueError("Price is required and cannot be cleared.")
        # When both unit and threshold are in this payload, enforce UNIT wholeness here.
        # Service layer still checks when only one field is patched against DB state.
        if (
            self.unit_code is not None
            and self.minimum_stock_threshold is not None
        ):
            detail = UnitCode.fractional_value_error(
                self.unit_code.value,
                self.minimum_stock_threshold,
                field="Minimum stock threshold",
            )
            if detail:
                raise ValueError(detail)
        return self


class ProductStatusRequest(BaseModel):
    is_active: bool


class ProductResponse(BaseModel):
    id: UUID
    sku: str
    name: str
    description: str | None
    category_id: UUID
    category_name: str
    unit_code: str
    unit_label: str
    minimum_stock_threshold: Decimal
    price: Decimal
    is_active: bool
    images: list[ProductImageResponse]
    created_by_id: UUID | None
    created_at: datetime
    updated_at: datetime


class ProductListItem(BaseModel):
    id: UUID
    sku: str
    name: str
    category_id: UUID
    category_name: str
    unit_code: str
    unit_label: str
    minimum_stock_threshold: Decimal
    price: Decimal
    is_active: bool
    primary_image_url: str | None
    images_count: int


class ProductListResponse(BaseModel):
    items: list[ProductListItem]
    total: int
    page: int
    page_size: int


class ProductImageMutationResponse(BaseModel):
    message: str
    product: ProductResponse


class ProductDeleteResponse(BaseModel):
    message: str
    id: UUID


class ProductCsvImportErrorItem(BaseModel):
    row: int
    sku: str | None = None
    detail: str


class ProductCsvImportResponse(BaseModel):
    created: int
    items: list[ProductListItem]
