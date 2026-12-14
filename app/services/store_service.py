"""Customer store: warehouse picker + warehouse-scoped sellable catalog.

Sellable = product.is_active AND price IS NOT NULL AND available stock > 0
(current_stock - reserved_qty) for the chosen warehouse.

Customers keep a separate cart per warehouse; ``active_warehouse_id`` selects
which cart and catalog apply. Switching warehouse does not clear other carts.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.deps import CurrentUser
from app.models import Cart, Customer, Inventory, Product, Warehouse
from app.models.constants import RoleCode, UnitCode
from app.schemas.store import (
    StoreProductImage,
    StoreProductListItem,
    StoreProductListResponse,
    StoreProductResponse,
    StoreWarehouseItem,
    StoreWarehouseListResponse,
    StoreWarehouseSelectRequest,
    StoreWarehouseSelectResponse,
)
from app.services import customer_service

SELECT_WAREHOUSE_HINT = (
    "Select a warehouse first using PUT /api/v1/store/warehouse."
)


def _to_warehouse_item(warehouse: Warehouse) -> StoreWarehouseItem:
    return StoreWarehouseItem(
        id=warehouse.id,
        warehouse_code=warehouse.warehouse_code,
        name=warehouse.name,
        location=warehouse.location,
    )


def primary_image_url(product: Product) -> str | None:
    for image in product.images:
        if image.is_primary:
            return image.image_url
    if product.images:
        ordered = sorted(product.images, key=lambda item: (item.sort_order, str(item.id)))
        return ordered[0].image_url
    return None


def _to_list_item(product: Product, inventory: Inventory) -> StoreProductListItem:
    images = sorted(product.images, key=lambda item: (item.sort_order, str(item.id)))
    assert product.price is not None
    return StoreProductListItem(
        id=product.id,
        sku=product.sku,
        name=product.name,
        category_id=product.category_id,
        category_name=product.category.name,
        unit_code=product.unit_code,
        unit_label=UnitCode.LABELS.get(product.unit_code, product.unit_code),
        price=product.price,
        available_qty=inventory.available_qty,
        primary_image_url=primary_image_url(product),
        images=[
            StoreProductImage(
                id=image.id,
                image_url=image.image_url,
                is_primary=image.is_primary,
                sort_order=image.sort_order,
            )
            for image in images
        ],
    )


def get_active_warehouse(db: Session, warehouse_id: UUID) -> Warehouse:
    warehouse = db.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Warehouse not found.",
        )
    if not warehouse.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Warehouse is inactive. Please choose another warehouse.",
        )
    return warehouse


def sellable_filters(warehouse_id: UUID) -> list:
    """SQL conditions for a sellable product × warehouse inventory row."""
    return [
        Inventory.warehouse_id == warehouse_id,
        Product.is_active.is_(True),
        Product.price.is_not(None),
        (Inventory.current_stock - Inventory.reserved_qty) > 0,
    ]


def find_sellable(
    db: Session,
    *,
    product_id: UUID,
    warehouse_id: UUID,
) -> tuple[Product, Inventory] | None:
    """Return (product, inventory) when sellable in that warehouse, else None."""
    row = db.execute(
        select(Product, Inventory)
        .join(
            Inventory,
            and_(
                Inventory.product_id == Product.id,
                Inventory.warehouse_id == warehouse_id,
            ),
        )
        .where(Product.id == product_id, *sellable_filters(warehouse_id))
        .options(joinedload(Product.category), selectinload(Product.images))
    ).unique().first()
    if row is None:
        return None
    return row[0], row[1]


def list_warehouses(db: Session) -> StoreWarehouseListResponse:
    from app.core import cache as redis_cache

    cache_key = redis_cache.key_store_warehouses()
    cached = redis_cache.cache_get(cache_key)
    if cached is not None:
        return StoreWarehouseListResponse.model_validate(cached)

    rows = db.scalars(
        select(Warehouse)
        .where(Warehouse.is_active.is_(True))
        .order_by(Warehouse.warehouse_code, Warehouse.name)
    ).all()
    response = StoreWarehouseListResponse(items=[_to_warehouse_item(w) for w in rows])
    redis_cache.cache_set(
        cache_key,
        response.model_dump(mode="json"),
        redis_cache.TTL_STORE_WAREHOUSES,
    )
    return response


def select_warehouse(
    db: Session,
    current: CurrentUser,
    payload: StoreWarehouseSelectRequest,
) -> StoreWarehouseSelectResponse:
    """Set active shopping warehouse; ensure a cart exists for it (others kept)."""
    customer = customer_service.get_customer_for_user(db, current.id)
    warehouse = get_active_warehouse(db, payload.warehouse_id)

    # Lock customer row so concurrent warehouse switches stay consistent.
    customer = db.scalar(
        select(Customer).where(Customer.id == customer.id).with_for_update()
    )
    assert customer is not None

    cart = db.scalar(
        select(Cart)
        .where(
            Cart.customer_id == customer.id,
            Cart.warehouse_id == warehouse.id,
        )
        .with_for_update()
    )
    created = False
    if cart is None:
        cart = Cart(customer_id=customer.id, warehouse_id=warehouse.id)
        db.add(cart)
        created = True

    switched = customer.active_warehouse_id != warehouse.id
    customer.active_warehouse_id = warehouse.id
    db.add(customer)
    db.commit()
    db.refresh(cart)

    if created and switched:
        message = "Warehouse selected. A new cart was created for this warehouse."
    elif switched:
        message = (
            "Warehouse changed. Your other warehouse carts are still saved."
        )
    else:
        message = "Warehouse already selected."

    return StoreWarehouseSelectResponse(
        cart_id=cart.id,
        warehouse=_to_warehouse_item(warehouse),
        # Kept for API compatibility; multi-WH carts never wipe other warehouses.
        cart_cleared=False,
        message=message,
    )


def _resolve_catalog_warehouse(
    db: Session,
    current: CurrentUser,
    warehouse_id: UUID | None,
) -> Warehouse:
    active_id: UUID | None = None
    if current.role_code == RoleCode.CUSTOMER:
        customer = customer_service.get_customer_for_user(db, current.id)
        active_id = customer.active_warehouse_id

    if warehouse_id is None:
        if active_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"warehouse_id is required. {SELECT_WAREHOUSE_HINT}",
            )
        warehouse_id = active_id
    elif active_id is not None and warehouse_id != active_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Browse uses your active shopping warehouse. "
                "Change it with PUT /api/v1/store/warehouse first."
            ),
        )
    return get_active_warehouse(db, warehouse_id)


def list_products(
    db: Session,
    current: CurrentUser,
    *,
    warehouse_id: UUID | None = None,
    q: str | None = None,
    category_id: UUID | None = None,
    page: int = 1,
    page_size: int = 20,
) -> StoreProductListResponse:
    from app.services.order_service import lazy_expire_unpaid_orders

    lazy_expire_unpaid_orders(db)
    warehouse = _resolve_catalog_warehouse(db, current, warehouse_id)

    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)

    from app.core import cache as redis_cache

    cache_key = redis_cache.key_store_catalog(
        warehouse.id,
        page=page,
        page_size=page_size,
        q=q,
        category_id=category_id,
    )
    cached = redis_cache.cache_get(cache_key)
    if cached is not None:
        return StoreProductListResponse.model_validate(cached)

    filters = sellable_filters(warehouse.id)
    if q:
        pattern = f"%{q.strip()}%"
        filters.append(or_(Product.sku.ilike(pattern), Product.name.ilike(pattern)))
    if category_id is not None:
        filters.append(Product.category_id == category_id)

    join_on = and_(
        Inventory.product_id == Product.id,
        Inventory.warehouse_id == warehouse.id,
    )
    total = (
        db.scalar(
            select(func.count())
            .select_from(Product)
            .join(Inventory, join_on)
            .where(*filters)
        )
        or 0
    )

    rows = (
        db.execute(
            select(Product, Inventory)
            .join(Inventory, join_on)
            .where(*filters)
            .options(joinedload(Product.category), selectinload(Product.images))
            .order_by(Product.name, Product.sku)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .unique()
        .all()
    )
    response = StoreProductListResponse(
        warehouse_id=warehouse.id,
        warehouse_code=warehouse.warehouse_code,
        warehouse_name=warehouse.name,
        items=[_to_list_item(product, inv) for product, inv in rows],
        total=total,
        page=page,
        page_size=page_size,
    )
    redis_cache.cache_set(
        cache_key,
        response.model_dump(mode="json"),
        redis_cache.TTL_STORE_CATALOG,
    )
    return response


def get_product(
    db: Session,
    current: CurrentUser,
    product_id: UUID,
    *,
    warehouse_id: UUID | None = None,
) -> StoreProductResponse:
    from app.services.order_service import lazy_expire_unpaid_orders

    lazy_expire_unpaid_orders(db)
    warehouse = _resolve_catalog_warehouse(db, current, warehouse_id)
    found = find_sellable(db, product_id=product_id, warehouse_id=warehouse.id)
    if found is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product is not available in this warehouse.",
        )
    product, inventory = found
    base = _to_list_item(product, inventory)
    return StoreProductResponse(
        **base.model_dump(),
        description=product.description,
        warehouse_id=warehouse.id,
        warehouse_code=warehouse.warehouse_code,
        warehouse_name=warehouse.name,
    )


def available_qty_map(
    db: Session,
    *,
    warehouse_id: UUID,
    product_ids: list[UUID],
) -> dict[UUID, Decimal]:
    if not product_ids:
        return {}
    rows = db.execute(
        select(
            Inventory.product_id,
            Inventory.current_stock - Inventory.reserved_qty,
        ).where(
            Inventory.warehouse_id == warehouse_id,
            Inventory.product_id.in_(product_ids),
        )
    ).all()
    return {product_id: avail for product_id, avail in rows}
