"""Customer cart: one saved cart per customer × warehouse.

``customers.active_warehouse_id`` picks which cart GET/checkout use.
Hard-deleting a customer cascades carts (FK ON DELETE CASCADE).
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.deps import CurrentUser
from app.models import Cart, CartItem, Customer, Product
from app.models.constants import UnitCode
from app.schemas.carts import (
    CartItemAddRequest,
    CartItemResponse,
    CartItemUpdateRequest,
    CartResponse,
    CartWarehouse,
)
from app.services import customer_service, store_service

_MONEY = Decimal("0.01")


def money(value: Decimal) -> Decimal:
    return value.quantize(_MONEY, rounding=ROUND_HALF_UP)


def line_total(unit_price: Decimal, qty: Decimal) -> Decimal:
    return money(unit_price * qty)


def _no_warehouse_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"No warehouse selected for your cart. {store_service.SELECT_WAREHOUSE_HINT}",
    )


def _require_active_warehouse_id(customer: Customer) -> UUID:
    if customer.active_warehouse_id is None:
        raise _no_warehouse_error()
    return customer.active_warehouse_id


def lock_cart(db: Session, customer: Customer) -> Cart:
    """Row-lock the customer's cart for the active shopping warehouse."""
    warehouse_id = _require_active_warehouse_id(customer)
    cart = db.scalar(
        select(Cart)
        .where(
            Cart.customer_id == customer.id,
            Cart.warehouse_id == warehouse_id,
        )
        .with_for_update()
    )
    if cart is None:
        raise _no_warehouse_error()
    return cart


def _load_cart(db: Session, customer: Customer) -> Cart:
    warehouse_id = _require_active_warehouse_id(customer)
    cart = db.scalar(
        select(Cart)
        .where(
            Cart.customer_id == customer.id,
            Cart.warehouse_id == warehouse_id,
        )
        .options(
            joinedload(Cart.warehouse),
            selectinload(Cart.items)
            .joinedload(CartItem.product)
            .selectinload(Product.images),
        )
        .execution_options(populate_existing=True)
    )
    if cart is None:
        raise _no_warehouse_error()
    return cart


def load_cart_for_customer(db: Session, customer: Customer) -> Cart:
    """Active warehouse cart with items/products loaded (used by order creation)."""
    return _load_cart(db, customer)


def _insufficient_stock_error(available: Decimal, requested: Decimal) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            "Product is not available in sufficient quantity. "
            f"Currently available stock: {available}. Requested: {requested}."
        ),
    )


def validate_qty_for_unit(product: Product, qty: Decimal) -> None:
    if product.unit_code == UnitCode.UNIT and qty != qty.to_integral_value():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Quantity for {product.sku} must be a whole number.",
        )


def serialize_cart(db: Session, cart: Cart) -> CartResponse:
    items = sorted(cart.items, key=lambda item: (item.product.name, item.product.sku))
    stock = store_service.available_qty_map(
        db,
        warehouse_id=cart.warehouse_id,
        product_ids=[item.product_id for item in items],
    )

    rows: list[CartItemResponse] = []
    subtotal = Decimal("0")
    any_unavailable = False
    for item in items:
        product = item.product
        available = stock.get(product.id, Decimal("0"))
        sellable = (
            product.is_active
            and product.price is not None
            and available > 0
            and item.qty <= available
        )
        any_unavailable = any_unavailable or not sellable
        unit_price = product.price
        total = line_total(unit_price, item.qty) if unit_price is not None else Decimal("0.00")
        if sellable:
            subtotal += total
        rows.append(
            CartItemResponse(
                product_id=product.id,
                sku=product.sku,
                name=product.name,
                unit_code=product.unit_code,
                unit_label=UnitCode.LABELS.get(product.unit_code, product.unit_code),
                unit_price=unit_price,
                qty=item.qty,
                line_total=total,
                available_qty=available,
                is_available=sellable,
                primary_image_url=store_service.primary_image_url(product),
            )
        )

    subtotal = money(subtotal)
    warehouse = cart.warehouse
    return CartResponse(
        id=cart.id,
        warehouse=CartWarehouse(
            id=warehouse.id,
            warehouse_code=warehouse.warehouse_code,
            name=warehouse.name,
        ),
        items=rows,
        items_count=len(rows),
        subtotal=subtotal,
        total=subtotal,
        has_unavailable_items=any_unavailable,
    )


def get_cart(db: Session, current: CurrentUser) -> CartResponse:
    from app.services.order_service import lazy_expire_unpaid_orders

    lazy_expire_unpaid_orders(db)
    customer = customer_service.get_customer_for_user(db, current.id)
    return serialize_cart(db, _load_cart(db, customer))


def _assert_cart_warehouse_active(cart: Cart) -> None:
    if not cart.warehouse.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Warehouse is inactive. Please choose another warehouse.",
        )


def add_item(
    db: Session,
    current: CurrentUser,
    payload: CartItemAddRequest,
) -> CartResponse:
    from app.services.order_service import lazy_expire_unpaid_orders

    lazy_expire_unpaid_orders(db)
    customer = customer_service.get_customer_for_user(db, current.id)
    cart = lock_cart(db, customer)
    _assert_cart_warehouse_active(cart)

    found = store_service.find_sellable(
        db,
        product_id=payload.product_id,
        warehouse_id=cart.warehouse_id,
    )
    if found is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Product is not available in your selected warehouse.",
        )
    product, inventory = found
    validate_qty_for_unit(product, payload.qty)

    existing = db.scalar(
        select(CartItem).where(
            CartItem.cart_id == cart.id,
            CartItem.product_id == product.id,
        )
    )
    new_qty = payload.qty + (existing.qty if existing is not None else Decimal("0"))
    if new_qty > inventory.available_qty:
        raise _insufficient_stock_error(inventory.available_qty, new_qty)

    if existing is None:
        db.add(CartItem(cart_id=cart.id, product_id=product.id, qty=new_qty))
    else:
        existing.qty = new_qty
        db.add(existing)
    db.commit()
    return serialize_cart(db, _load_cart(db, customer))


def update_item(
    db: Session,
    current: CurrentUser,
    product_id: UUID,
    payload: CartItemUpdateRequest,
) -> CartResponse:
    from app.services.order_service import lazy_expire_unpaid_orders

    lazy_expire_unpaid_orders(db)
    customer = customer_service.get_customer_for_user(db, current.id)
    cart = lock_cart(db, customer)
    _assert_cart_warehouse_active(cart)

    item = db.scalar(
        select(CartItem).where(
            CartItem.cart_id == cart.id,
            CartItem.product_id == product_id,
        )
    )
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Item not found in your cart.",
        )

    found = store_service.find_sellable(
        db,
        product_id=product_id,
        warehouse_id=cart.warehouse_id,
    )
    if found is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Product is not available in your selected warehouse.",
        )
    product, inventory = found
    validate_qty_for_unit(product, payload.qty)
    if payload.qty > inventory.available_qty:
        raise _insufficient_stock_error(inventory.available_qty, payload.qty)

    item.qty = payload.qty
    db.add(item)
    db.commit()
    return serialize_cart(db, _load_cart(db, customer))


def remove_item(
    db: Session,
    current: CurrentUser,
    product_id: UUID,
) -> CartResponse:
    customer = customer_service.get_customer_for_user(db, current.id)
    cart = lock_cart(db, customer)
    item = db.scalar(
        select(CartItem).where(
            CartItem.cart_id == cart.id,
            CartItem.product_id == product_id,
        )
    )
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Item not found in your cart.",
        )
    db.delete(item)
    db.commit()
    return serialize_cart(db, _load_cart(db, customer))


def clear_cart(db: Session, current: CurrentUser) -> CartResponse:
    """Remove all items from the active warehouse cart; selection stays."""
    customer = customer_service.get_customer_for_user(db, current.id)
    cart = lock_cart(db, customer)
    for item in list(cart.items):
        db.delete(item)
    db.commit()
    return serialize_cart(db, _load_cart(db, customer))
