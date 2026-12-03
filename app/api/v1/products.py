from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import JSONResponse, Response
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_permission
from app.database.connection import get_db
from app.schemas.products import (
    ProductCreateRequest,
    ProductCsvImportResponse,
    ProductDeleteResponse,
    ProductImageMutationResponse,
    ProductListResponse,
    ProductResponse,
    ProductStatusRequest,
    ProductUpdateRequest,
    ProductUnitCode,
)
from app.services import cloudinary_service, product_csv_service, product_service
from app.services.product_csv_service import CsvImportError

router = APIRouter(prefix="/products", tags=["Products"])

# ---------------------------------------------------------------------------
# Product create / add-images use multipart/form-data (files), not JSON URLs.
# CSV import re-hosts sheet image URLs onto Cloudinary, then stores CDN URLs.
# List / get / patch / delete product metadata stay JSON as before.
# ---------------------------------------------------------------------------


def _blank_to_none(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


def _parse_optional_uuid(value: str | None) -> UUID | None:
    cleaned = _blank_to_none(value)
    if cleaned is None:
        return None
    try:
        return UUID(cleaned)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid category_id.",
        ) from exc


def _parse_decimal(value: str, *, field_name: str) -> Decimal:
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, AttributeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid {field_name}.",
        ) from exc


def _parse_optional_decimal(value: str | None, *, field_name: str) -> Decimal | None:
    cleaned = _blank_to_none(value)
    if cleaned is None:
        return None
    return _parse_decimal(cleaned, field_name=field_name)


@router.post(
    "",
    response_model=ProductResponse,
    status_code=201,
    summary="Create product",
)
async def create_product(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("product.create"))],
    sku: Annotated[str, Form(min_length=1, max_length=100)],
    name: Annotated[str, Form(min_length=1, max_length=255)],
    unit_code: Annotated[ProductUnitCode, Form()],
    minimum_stock_threshold: Annotated[str, Form()],
    images: Annotated[list[UploadFile], File()],
    description: Annotated[str | None, Form()] = None,
    category_id: Annotated[str | None, Form()] = None,
    category_name: Annotated[str | None, Form()] = None,
    price: Annotated[str | None, Form()] = None,
    primary_image_index: Annotated[int, Form(ge=0)] = 0,
):
    # 1) Validate text fields (Form values arrive as strings).
    try:
        payload = ProductCreateRequest(
            sku=sku,
            name=name,
            description=_blank_to_none(description),
            category_id=_parse_optional_uuid(category_id),
            category_name=_blank_to_none(category_name),
            unit_code=unit_code,
            minimum_stock_threshold=_parse_decimal(
                minimum_stock_threshold, field_name="minimum_stock_threshold"
            ),
            price=_parse_optional_decimal(price, field_name="price"),
        )
    except ValidationError as exc:
        first = exc.errors()[0] if exc.errors() else {}
        msg = str(first.get("msg") or "Invalid product fields.")
        if msg.lower().startswith("value error, "):
            msg = msg[len("value error, ") :]
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=msg,
        ) from exc

    # 2) Upload files to Cloudinary → collect CDN URLs (not stored as binaries).
    uploaded = cloudinary_service.upload_image_files(images)
    image_urls = [item.url for item in uploaded]
    try:
        # 3) Persist product + image URL rows.
        return product_service.create_product(
            db,
            current,
            payload,
            image_urls=image_urls,
            primary_image_index=primary_image_index,
        )
    except Exception:
        # If DB insert fails after cloud upload, clean up orphaned Cloudinary assets.
        for item in uploaded:
            cloudinary_service.destroy_by_public_id(item.public_id)
        raise


@router.get("", response_model=ProductListResponse, summary="List products")
def list_products(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("product.list"))],
    is_active: Annotated[bool | None, Query()] = None,
    category_id: Annotated[UUID | None, Query()] = None,
    category_name: Annotated[str | None, Query(max_length=150)] = None,
    unit_code: Annotated[ProductUnitCode | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=255)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
):
    return product_service.list_products(
        db,
        current,
        is_active=is_active,
        category_id=category_id,
        category_name=category_name,
        unit_code=unit_code.value if unit_code else None,
        q=q,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/import",
    response_model=ProductCsvImportResponse,
    status_code=201,
    summary="Import products from CSV",
)
async def import_products_csv(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("product.create"))],
    file: Annotated[UploadFile, File()],
):
    try:
        return product_csv_service.import_products_csv(db, current, file)
    except CsvImportError as exc:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={
                "detail": "CSV import failed. Fix the listed rows and retry.",
                "errors": [item.model_dump() for item in exc.errors],
            },
        )


@router.get("/export.csv", summary="Export products CSV")
def export_products_csv(
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("product.list"))],
    is_active: Annotated[bool | None, Query()] = None,
    category_id: Annotated[UUID | None, Query()] = None,
    category_name: Annotated[str | None, Query(max_length=150)] = None,
    unit_code: Annotated[ProductUnitCode | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=255)] = None,
):
    content = product_csv_service.export_products_csv(
        db,
        current,
        is_active=is_active,
        category_id=category_id,
        category_name=category_name,
        unit_code=unit_code.value if unit_code else None,
        q=q,
    )
    return Response(
        content=content,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="products_export.csv"'},
    )


@router.get("/{product_id}", response_model=ProductResponse)
def get_product(
    product_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("product.view"))],
):
    return product_service.get_product(db, current, product_id)


@router.patch("/{product_id}", response_model=ProductResponse)
def update_product(
    product_id: UUID,
    payload: ProductUpdateRequest,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("product.update"))],
):
    return product_service.update_product(db, current, product_id, payload)


@router.patch("/{product_id}/status", response_model=ProductResponse)
def set_product_status(
    product_id: UUID,
    payload: ProductStatusRequest,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("product.status"))],
):
    return product_service.set_product_status(
        db,
        current,
        product_id,
        payload.is_active,
    )


@router.delete("/{product_id}", response_model=ProductDeleteResponse)
def delete_product(
    product_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("product.delete"))],
):
    return product_service.delete_product(db, current, product_id)


@router.post(
    "/{product_id}/images",
    response_model=ProductImageMutationResponse,
    summary="Add product images",
)
async def add_product_images(
    product_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("product.update"))],
    images: Annotated[list[UploadFile], File()],
    set_primary_index: Annotated[int | None, Form(ge=0)] = None,
):
    # Same pattern as create: files → Cloudinary → URLs → DB rows.
    uploaded = cloudinary_service.upload_image_files(images)
    image_urls = [item.url for item in uploaded]
    try:
        return product_service.add_product_images(
            db,
            current,
            product_id,
            image_urls=image_urls,
            set_primary_index=set_primary_index,
        )
    except Exception:
        for item in uploaded:
            cloudinary_service.destroy_by_public_id(item.public_id)
        raise


@router.delete(
    "/{product_id}/images/{image_id}",
    response_model=ProductImageMutationResponse,
)
def delete_product_image(
    product_id: UUID,
    image_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("product.update"))],
):
    return product_service.delete_product_image(db, current, product_id, image_id)


@router.patch(
    "/{product_id}/images/{image_id}/primary",
    response_model=ProductImageMutationResponse,
)
def set_primary_image(
    product_id: UUID,
    image_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: Annotated[CurrentUser, Depends(require_permission("product.update"))],
):
    return product_service.set_primary_image(db, current, product_id, image_id)
