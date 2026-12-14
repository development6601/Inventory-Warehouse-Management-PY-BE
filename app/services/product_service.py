from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, inspect, or_, select, text
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.deps import CurrentUser
from app.models import Category, Product, ProductImage
from app.models.constants import UnitCode
from app.schemas.products import (
    ProductCreateRequest,
    ProductDeleteResponse,
    ProductImageMutationResponse,
    ProductImageResponse,
    ProductListItem,
    ProductListResponse,
    ProductResponse,
    ProductUpdateRequest,
)
from app.services import cloudinary_service


def _unit_label(unit_code: str) -> str:
    return UnitCode.LABELS.get(unit_code, unit_code)


def _validate_threshold_for_unit(unit_code: str, threshold: Decimal) -> None:
    detail = UnitCode.fractional_value_error(
        unit_code, threshold, field="Minimum stock threshold"
    )
    if detail:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def _primary_image_url(product: Product) -> str | None:
    for image in product.images:
        if image.is_primary:
            return image.image_url
    if product.images:
        return product.images[0].image_url
    return None


def _to_image_response(image: ProductImage) -> ProductImageResponse:
    return ProductImageResponse(
        id=image.id,
        image_url=image.image_url,
        is_primary=image.is_primary,
        sort_order=image.sort_order,
        created_at=image.created_at,
    )


def _to_product_response(product: Product) -> ProductResponse:
    images = sorted(product.images, key=lambda item: (item.sort_order, str(item.id)))
    return ProductResponse(
        id=product.id,
        sku=product.sku,
        name=product.name,
        description=product.description,
        category_id=product.category_id,
        category_name=product.category.name,
        unit_code=product.unit_code,
        unit_label=_unit_label(product.unit_code),
        minimum_stock_threshold=product.minimum_stock_threshold,
        price=product.price,
        is_active=product.is_active,
        images=[_to_image_response(image) for image in images],
        created_by_id=product.created_by_id,
        created_at=product.created_at,
        updated_at=product.updated_at,
    )


def _product_load_options():
    return (
        joinedload(Product.category),
        selectinload(Product.images),
    )


def _load_product(db: Session, product_id: UUID) -> Product | None:
    return db.scalar(
        select(Product)
        .where(Product.id == product_id)
        .options(*_product_load_options())
    )


def _get_product_or_404(db: Session, product_id: UUID) -> Product:
    product = _load_product(db, product_id)
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found.",
        )
    return product


def _assert_unit_change_allowed(
    db: Session,
    product_id: UUID,
    current_unit: str,
    new_unit: str,
) -> None:
    """Block unit changes when stock remains or any movement history exists."""
    if current_unit == new_unit:
        return
    bind = db.get_bind()
    table_names = set(inspect(bind).get_table_names())
    params = {"pid": str(product_id)}

    if "inventory_transactions" in table_names:
        has_history = db.execute(
            text(
                "select 1 from inventory_transactions "
                "where product_id = cast(:pid as uuid) limit 1"
            ),
            params,
        ).scalar()
        if has_history:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Cannot change unit after inventory transactions exist for "
                    "this product. Historical quantities stay in the original unit."
                ),
            )

    if "inventories" not in table_names:
        return
    qty = db.execute(
        text(
            "select coalesce(sum(current_stock), 0) "
            "from inventories where product_id = cast(:pid as uuid)"
        ),
        params,
    ).scalar()
    if qty and float(qty) > 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Cannot change unit while this product has stock in a warehouse. "
                "Clear stock first, or keep the current unit."
            ),
        )


def _assert_unique_sku(
    db: Session,
    sku: str,
    *,
    exclude_id: UUID | None = None,
) -> None:
    stmt = select(Product).where(func.lower(Product.sku) == sku.lower())
    if exclude_id is not None:
        stmt = stmt.where(Product.id != exclude_id)
    existing = db.scalar(stmt)
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="SKU already exists.",
        )


def _assert_product_deletable(db: Session, product_id: UUID) -> None:
    """Hard delete only when product has no stock and no transaction history."""
    bind = db.get_bind()
    table_names = set(inspect(bind).get_table_names())

    if "inventories" in table_names:
        qty = db.execute(
            text(
            "select coalesce(sum(current_stock), 0) "
            "from inventories where product_id = cast(:pid as uuid)"
        ),
        {"pid": str(product_id)},
    ).scalar()
        if qty and float(qty) > 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Cannot delete product while stock remains in a warehouse. "
                    "Clear stock first, or deactivate the product instead."
                ),
            )
        inv_count = db.execute(
            text(
                "select count(*) from inventories "
                "where product_id = cast(:pid as uuid)"
            ),
            {"pid": str(product_id)},
        ).scalar()
        if inv_count and int(inv_count) > 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Cannot delete product while inventory rows exist. "
                    "Remove warehouse stock records first, or deactivate instead."
                ),
            )

    if "inventory_transactions" in table_names:
        tx_count = db.execute(
            text(
                "select count(*) from inventory_transactions "
                "where product_id = cast(:pid as uuid)"
            ),
            {"pid": str(product_id)},
        ).scalar()
        if tx_count and int(tx_count) > 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Cannot delete product with transaction history. "
                    "Deactivate the product instead."
                ),
            )


def _resolve_category(
    db: Session,
    *,
    category_id: UUID | None,
    category_name: str | None,
    require_active: bool,
) -> Category:
    if category_id is not None:
        category = db.get(Category, category_id)
    else:
        assert category_name is not None
        category = db.scalar(
            select(Category).where(
                func.lower(Category.name) == category_name.lower()
            )
        )

    if category is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Category not found.",
        )
    if require_active and not category.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Category is inactive and cannot be assigned.",
        )
    return category


def create_product(
    db: Session,
    current: CurrentUser,
    payload: ProductCreateRequest,
    *,
    image_urls: list[str],
    primary_image_index: int = 0,
    commit: bool = True,
) -> ProductResponse:
    """Create product + image rows.

    `image_urls` are already Cloudinary CDN links from the route layer
    (multipart files or CSV re-host). This function never receives raw files.
    Pass `commit=False` for batch CSV import (caller commits once).
    """
    if not image_urls:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="At least one image file is required.",
        )
    if primary_image_index < 0 or primary_image_index >= len(image_urls):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="primary_image_index is out of range for uploaded images.",
        )

    category = _resolve_category(
        db,
        category_id=payload.category_id,
        category_name=payload.category_name,
        require_active=True,
    )
    _assert_unique_sku(db, payload.sku)
    _validate_threshold_for_unit(
        payload.unit_code.value, payload.minimum_stock_threshold
    )

    product = Product(
        category_id=category.id,
        unit_code=payload.unit_code.value,
        sku=payload.sku,
        name=payload.name,
        description=payload.description,
        minimum_stock_threshold=payload.minimum_stock_threshold,
        price=payload.price,
        is_active=True,
        created_by_id=current.id,
    )
    db.add(product)
    db.flush()

    for index, url in enumerate(image_urls):
        db.add(
            ProductImage(
                product_id=product.id,
                image_url=url,
                is_primary=(index == primary_image_index),
                sort_order=index,
            )
        )

    if commit:
        db.commit()
        from app.core.cache import invalidate_after_product_change

        invalidate_after_product_change()
    else:
        db.flush()
    return _to_product_response(_get_product_or_404(db, product.id))


def list_products(
    db: Session,
    current: CurrentUser,
    *,
    is_active: bool | None = None,
    category_id: UUID | None = None,
    unit_code: str | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> ProductListResponse:
    _ = current  # catalog is company-wide; permission gate is on the route
    filters = []
    if is_active is not None:
        filters.append(Product.is_active.is_(is_active))
    if category_id is not None:
        filters.append(Product.category_id == category_id)
    if unit_code:
        filters.append(Product.unit_code == unit_code.upper())
    if q:
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Product.sku.ilike(pattern),
                Product.name.ilike(pattern),
                Category.name.ilike(pattern),
            )
        )

    count_stmt = (
        select(func.count())
        .select_from(Product)
        .join(Category, Category.id == Product.category_id)
    )
    if filters:
        count_stmt = count_stmt.where(*filters)
    total = db.scalar(count_stmt) or 0

    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    offset = (page - 1) * page_size

    stmt = (
        select(Product)
        .join(Category, Category.id == Product.category_id)
        .options(*_product_load_options())
        .order_by(Product.name, Product.sku)
        .offset(offset)
        .limit(page_size)
    )
    if filters:
        stmt = stmt.where(*filters)

    products = db.scalars(stmt).unique().all()
    items = [
        ProductListItem(
            id=product.id,
            sku=product.sku,
            name=product.name,
            category_id=product.category_id,
            category_name=product.category.name,
            unit_code=product.unit_code,
            unit_label=_unit_label(product.unit_code),
            minimum_stock_threshold=product.minimum_stock_threshold,
            price=product.price,
            is_active=product.is_active,
            primary_image_url=_primary_image_url(product),
            images_count=len(product.images),
        )
        for product in products
    ]
    return ProductListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )


def get_product(
    db: Session,
    current: CurrentUser,
    product_id: UUID,
) -> ProductResponse:
    _ = current
    product = _get_product_or_404(db, product_id)
    return _to_product_response(product)


def update_product(
    db: Session,
    current: CurrentUser,
    product_id: UUID,
    payload: ProductUpdateRequest,
) -> ProductResponse:
    _ = current
    product = _get_product_or_404(db, product_id)
    data = payload.model_dump(exclude_unset=True)

    if "sku" in data and data["sku"] is not None:
        _assert_unique_sku(db, data["sku"], exclude_id=product.id)
        product.sku = data["sku"]
    if "name" in data and data["name"] is not None:
        product.name = data["name"]
    if "description" in data:
        product.description = data["description"]
    if "unit_code" in data and data["unit_code"] is not None:
        unit = data["unit_code"]
        new_unit = unit.value if hasattr(unit, "value") else unit
        _assert_unit_change_allowed(
            db,
            product.id,
            product.unit_code,
            new_unit,
        )
        product.unit_code = new_unit
    threshold_changed = False
    if "minimum_stock_threshold" in data and data["minimum_stock_threshold"] is not None:
        product.minimum_stock_threshold = data["minimum_stock_threshold"]
        threshold_changed = True
    # UNIT products cannot keep a fractional min threshold (covers partial PATCH).
    if "unit_code" in data or "minimum_stock_threshold" in data:
        _validate_threshold_for_unit(
            product.unit_code, product.minimum_stock_threshold
        )
    if "price" in data:
        product.price = data["price"]

    if "category_id" in data or "category_name" in data:
        category = _resolve_category(
            db,
            category_id=data.get("category_id"),
            category_name=data.get("category_name"),
            require_active=True,
        )
        product.category_id = category.id

    db.add(product)
    db.flush()
    # Raising/lowering minimum can open or auto-resolve alerts with no stock move.
    created_notifs = []
    if threshold_changed:
        from app.models.constants import AlertSyncResult
        from app.services import notification_service
        from app.services.stock_alert_service import sync_alerts_for_product_threshold

        outcomes = sync_alerts_for_product_threshold(db, product)
        updated_notifs = []
        for warehouse, sync_result, alert in outcomes:
            rows = notification_service.apply_low_stock_alert_sync(
                db,
                sync_result=sync_result,
                alert=alert,
                product=product,
                warehouse=warehouse,
                current_stock=alert.current_quantity if alert is not None else product.minimum_stock_threshold,
            )
            if sync_result == AlertSyncResult.CREATED:
                created_notifs.extend(rows)
            else:
                updated_notifs.extend(rows)
    else:
        updated_notifs = []
    db.commit()
    from app.core.cache import invalidate_after_product_change

    invalidate_after_product_change()
    if created_notifs or updated_notifs:
        from app.realtime.socket import emit_notifications_after_commit

        emit_notifications_after_commit(created_notifs)
        emit_notifications_after_commit(updated_notifs, event="notification_updated")
    return _to_product_response(_get_product_or_404(db, product_id))


def set_product_status(
    db: Session,
    current: CurrentUser,
    product_id: UUID,
    is_active: bool,
) -> ProductResponse:
    _ = current
    product = _get_product_or_404(db, product_id)
    product.is_active = is_active
    db.add(product)
    db.commit()
    from app.core.cache import invalidate_after_product_change

    invalidate_after_product_change()
    return _to_product_response(_get_product_or_404(db, product_id))


def delete_product(
    db: Session,
    current: CurrentUser,
    product_id: UUID,
) -> ProductDeleteResponse:
    _ = current
    product = _get_product_or_404(db, product_id)
    _assert_product_deletable(db, product.id)

    db.delete(product)
    db.commit()
    from app.core.cache import invalidate_after_product_change

    invalidate_after_product_change()
    return ProductDeleteResponse(
        message="Product deleted successfully.",
        id=product_id,
    )


def add_product_images(
    db: Session,
    current: CurrentUser,
    product_id: UUID,
    *,
    image_urls: list[str],
    set_primary_index: int | None = None,
) -> ProductImageMutationResponse:
    _ = current
    if not image_urls:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="At least one image file is required.",
        )
    if set_primary_index is not None and (
        set_primary_index < 0 or set_primary_index >= len(image_urls)
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="set_primary_index is out of range for uploaded images.",
        )

    product = _get_product_or_404(db, product_id)
    next_order = max((image.sort_order for image in product.images), default=-1) + 1

    created: list[ProductImage] = []
    for offset, url in enumerate(image_urls):
        image = ProductImage(
            product_id=product.id,
            image_url=url,
            is_primary=False,
            sort_order=next_order + offset,
        )
        db.add(image)
        created.append(image)

    db.flush()

    if set_primary_index is not None:
        for image in product.images:
            image.is_primary = False
            db.add(image)
        created[set_primary_index].is_primary = True
        db.add(created[set_primary_index])
    elif not any(image.is_primary for image in product.images):
        created[0].is_primary = True
        db.add(created[0])

    db.commit()
    from app.core.cache import invalidate_after_product_change

    invalidate_after_product_change()
    refreshed = _get_product_or_404(db, product_id)
    return ProductImageMutationResponse(
        message="Image(s) added successfully.",
        product=_to_product_response(refreshed),
    )


def delete_product_image(
    db: Session,
    current: CurrentUser,
    product_id: UUID,
    image_id: UUID,
) -> ProductImageMutationResponse:
    _ = current
    product = _get_product_or_404(db, product_id)
    image = next((item for item in product.images if item.id == image_id), None)
    if image is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Image not found for this product.",
        )
    if len(product.images) <= 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Product must have at least one image.",
        )

    was_primary = image.is_primary
    image_url = image.image_url
    db.delete(image)
    db.flush()

    remaining = (
        db.scalars(
            select(ProductImage)
            .where(ProductImage.product_id == product_id)
            .order_by(ProductImage.sort_order, ProductImage.id)
        ).all()
    )
    if was_primary and remaining:
        for item in remaining:
            item.is_primary = False
            db.add(item)
        remaining[0].is_primary = True
        db.add(remaining[0])

    db.commit()
    from app.core.cache import invalidate_after_product_change

    invalidate_after_product_change()

    # Best-effort cloud cleanup after DB commit.
    public_id = cloudinary_service.public_id_from_url(image_url)
    if public_id:
        cloudinary_service.destroy_by_public_id(public_id)

    refreshed = _get_product_or_404(db, product_id)
    return ProductImageMutationResponse(
        message="Image removed successfully.",
        product=_to_product_response(refreshed),
    )


def set_primary_image(
    db: Session,
    current: CurrentUser,
    product_id: UUID,
    image_id: UUID,
) -> ProductImageMutationResponse:
    _ = current
    product = _get_product_or_404(db, product_id)
    target = next((item for item in product.images if item.id == image_id), None)
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Image not found for this product.",
        )

    for image in product.images:
        image.is_primary = image.id == image_id
        db.add(image)

    db.commit()
    from app.core.cache import invalidate_after_product_change

    invalidate_after_product_change()
    refreshed = _get_product_or_404(db, product_id)
    return ProductImageMutationResponse(
        message="Primary image updated.",
        product=_to_product_response(refreshed),
    )
