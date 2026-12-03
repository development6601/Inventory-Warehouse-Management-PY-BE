"""Product CSV template / import / export.

Import re-hosts sheet image URLs (Drive or public links) onto Cloudinary,
then stores only Cloudinary URLs — same hosting rule as multipart create.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from fastapi import HTTPException, UploadFile, status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser
from app.models import Product
from app.schemas.products import (
    ProductCreateRequest,
    ProductCsvImportErrorItem,
    ProductCsvImportResponse,
    ProductListItem,
    ProductUnitCode,
)
from app.services import cloudinary_service, product_service

CSV_HEADERS = [
    "sku",
    "name",
    "description",
    "category_name",
    "unit_code",
    "minimum_stock_threshold",
    "price",
    "image_url",
    "image_url_2",
    "image_url_3",
]
IMAGE_COLUMNS = ("image_url", "image_url_2", "image_url_3")
MAX_IMPORT_ROWS = 100


class CsvImportError(Exception):
    """All-or-nothing import failed; includes per-row details."""

    def __init__(self, errors: list[ProductCsvImportErrorItem]):
        self.errors = errors
        super().__init__("CSV import failed.")


@dataclass
class _PreparedRow:
    row_number: int
    payload: ProductCreateRequest
    source_image_urls: list[str]
    uploaded: list[cloudinary_service.UploadedImage]


def _blank(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


def _parse_decimal(value: str | None, *, field_name: str, required: bool) -> Decimal | None:
    cleaned = _blank(value)
    if cleaned is None:
        if required:
            raise ValueError(f"{field_name} is required.")
        return None
    try:
        return Decimal(cleaned)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid {field_name}.") from exc


def _row_error(row_number: int, sku: str | None, detail: str) -> ProductCsvImportErrorItem:
    return ProductCsvImportErrorItem(row=row_number, sku=sku, detail=detail)


def _read_csv_rows(raw: bytes) -> list[dict[str, str]]:
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="CSV file is empty.",
        )
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="CSV must be UTF-8 encoded.",
        ) from exc

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="CSV header row is missing.",
        )
    normalized = [((name or "").strip().lower()) for name in reader.fieldnames]
    missing = [h for h in CSV_HEADERS if h not in normalized]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"CSV is missing required columns: {', '.join(missing)}.",
        )
    # Map original header → canonical lowercase name
    alias = {
        (name or "").strip().lower(): (name or "").strip()
        for name in reader.fieldnames
        if (name or "").strip()
    }

    rows: list[dict[str, str]] = []
    for raw_row in reader:
        if raw_row is None:
            continue
        if all(not _blank(v) for v in raw_row.values()):
            continue
        row = {header: _blank(raw_row.get(alias[header])) or "" for header in CSV_HEADERS}
        rows.append(row)

    if not rows:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="CSV has no data rows.",
        )
    if len(rows) > MAX_IMPORT_ROWS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"CSV may contain at most {MAX_IMPORT_ROWS} data rows.",
        )
    return rows


def _build_payload(row: dict[str, str]) -> ProductCreateRequest:
    unit_raw = (_blank(row.get("unit_code")) or "").upper()
    try:
        unit_code = ProductUnitCode(unit_raw)
    except ValueError as exc:
        raise ValueError("unit_code must be one of G, KG, L, UNIT.") from exc

    threshold = _parse_decimal(
        row.get("minimum_stock_threshold"),
        field_name="minimum_stock_threshold",
        required=True,
    )
    price = _parse_decimal(row.get("price"), field_name="price", required=False)
    return ProductCreateRequest(
        sku=_blank(row.get("sku")) or "",
        name=_blank(row.get("name")) or "",
        description=_blank(row.get("description")),
        category_id=None,
        category_name=_blank(row.get("category_name")),
        unit_code=unit_code,
        minimum_stock_threshold=threshold if threshold is not None else Decimal("0"),
        price=price,
    )


def _collect_image_urls(row: dict[str, str]) -> list[str]:
    urls: list[str] = []
    for column in IMAGE_COLUMNS:
        value = _blank(row.get(column))
        if value:
            urls.append(value)
    if not urls:
        raise ValueError("image_url is required.")
    return urls


def import_products_csv(
    db: Session,
    current: CurrentUser,
    upload: UploadFile,
) -> ProductCsvImportResponse:
    filename = (upload.filename or "").lower()
    if filename and not filename.endswith(".csv"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Upload a .csv file.",
        )

    raw = upload.file.read()
    rows = _read_csv_rows(raw)

    errors: list[ProductCsvImportErrorItem] = []
    prepared: list[_PreparedRow] = []
    seen_skus: dict[str, int] = {}

    # Pass 1: validate fields + SKU uniqueness in file / DB.
    for offset, row in enumerate(rows):
        row_number = offset + 2  # header is row 1
        sku_hint = _blank(row.get("sku"))
        try:
            payload = _build_payload(row)
            source_urls = _collect_image_urls(row)
        except ValidationError as exc:
            first = exc.errors()[0] if exc.errors() else {}
            msg = str(first.get("msg") or "Invalid product fields.")
            if msg.lower().startswith("value error, "):
                msg = msg[len("value error, ") :]
            errors.append(_row_error(row_number, sku_hint, msg))
            continue
        except ValueError as exc:
            errors.append(_row_error(row_number, sku_hint, str(exc)))
            continue

        sku_key = payload.sku.casefold()
        if sku_key in seen_skus:
            errors.append(
                _row_error(
                    row_number,
                    payload.sku,
                    f"Duplicate SKU in CSV (also on row {seen_skus[sku_key]}).",
                )
            )
            continue
        seen_skus[sku_key] = row_number

        existing = db.scalar(
            select(Product.id).where(Product.sku == payload.sku).limit(1)
        )
        if existing is not None:
            errors.append(
                _row_error(row_number, payload.sku, "SKU already exists in the catalog.")
            )
            continue

        prepared.append(
            _PreparedRow(
                row_number=row_number,
                payload=payload,
                source_image_urls=source_urls,
                uploaded=[],
            )
        )

    if errors:
        raise CsvImportError(errors)

    uploaded_all: list[cloudinary_service.UploadedImage] = []
    try:
        # Pass 2: download remote/Drive URLs and re-host on Cloudinary.
        for item in prepared:
            for index, source_url in enumerate(item.source_image_urls):
                try:
                    uploaded = cloudinary_service.upload_image_from_url(
                        source_url,
                        index=index,
                    )
                except HTTPException as exc:
                    detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
                    raise CsvImportError(
                        [
                            _row_error(item.row_number, item.payload.sku, detail),
                        ]
                    ) from exc
                item.uploaded.append(uploaded)
                uploaded_all.append(uploaded)

        # Pass 3: one DB transaction for all products.
        created_items: list[ProductListItem] = []
        for item in prepared:
            response = product_service.create_product(
                db,
                current,
                item.payload,
                image_urls=[u.url for u in item.uploaded],
                primary_image_index=0,
                commit=False,
            )
            created_items.append(
                ProductListItem(
                    id=response.id,
                    sku=response.sku,
                    name=response.name,
                    category_id=response.category_id,
                    category_name=response.category_name,
                    unit_code=response.unit_code,
                    unit_label=response.unit_label,
                    minimum_stock_threshold=response.minimum_stock_threshold,
                    price=response.price,
                    is_active=response.is_active,
                    primary_image_url=next(
                        (img.image_url for img in response.images if img.is_primary),
                        response.images[0].image_url if response.images else None,
                    ),
                    images_count=len(response.images),
                )
            )
        db.commit()
        return ProductCsvImportResponse(created=len(created_items), items=created_items)
    except CsvImportError:
        db.rollback()
        for uploaded in uploaded_all:
            cloudinary_service.destroy_by_public_id(uploaded.public_id)
        raise
    except Exception:
        db.rollback()
        for uploaded in uploaded_all:
            cloudinary_service.destroy_by_public_id(uploaded.public_id)
        raise


def export_products_csv(
    db: Session,
    current: CurrentUser,
    *,
    is_active: bool | None = None,
    category_id: UUID | None = None,
    category_name: str | None = None,
    unit_code: str | None = None,
    q: str | None = None,
) -> str:
    """Export catalog rows with Cloudinary image URLs currently stored in DB."""
    listed = product_service.list_products(
        db,
        current,
        is_active=is_active,
        category_id=category_id,
        category_name=category_name,
        unit_code=unit_code,
        q=q,
        page=1,
        page_size=100,
    )
    # Export up to 500 by paging if needed.
    items = list(listed.items)
    page = 2
    while len(items) < listed.total and page <= 5:
        more = product_service.list_products(
            db,
            current,
            is_active=is_active,
            category_id=category_id,
            category_name=category_name,
            unit_code=unit_code,
            q=q,
            page=page,
            page_size=100,
        )
        items.extend(more.items)
        page += 1

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_HEADERS, lineterminator="\n")
    writer.writeheader()
    for item in items:
        product = product_service.get_product(db, current, item.id)
        image_urls = [img.image_url for img in sorted(product.images, key=lambda i: i.sort_order)]
        writer.writerow(
            {
                "sku": product.sku,
                "name": product.name,
                "description": product.description or "",
                "category_name": product.category_name,
                "unit_code": product.unit_code,
                "minimum_stock_threshold": str(product.minimum_stock_threshold),
                "price": "" if product.price is None else str(product.price),
                "image_url": image_urls[0] if len(image_urls) > 0 else "",
                "image_url_2": image_urls[1] if len(image_urls) > 1 else "",
                "image_url_3": image_urls[2] if len(image_urls) > 2 else "",
            }
        )
    return buffer.getvalue()
