from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_customer_permission
from app.database.connection import get_db
from app.schemas.carts import (
    CartItemAddRequest,
    CartItemUpdateRequest,
    CartResponse,
)
from app.services import cart_service

router = APIRouter(prefix="/cart", tags=["Cart"])

CustomerCart = Annotated[
    CurrentUser,
    Depends(require_customer_permission("cart.manage")),
]


@router.get(
    "",
    response_model=CartResponse,
    summary="Get my cart",
    description="400 if no warehouse is selected yet (PUT /store/warehouse).",
)
def get_cart(db: Annotated[Session, Depends(get_db)], current: CustomerCart):
    return cart_service.get_cart(db, current)


@router.post(
    "/items",
    response_model=CartResponse,
    status_code=201,
    summary="Add item to cart",
    description="Adds qty to the existing line when the product is already in the cart.",
)
def add_cart_item(
    payload: CartItemAddRequest,
    db: Annotated[Session, Depends(get_db)],
    current: CustomerCart,
):
    return cart_service.add_item(db, current, payload)


@router.patch(
    "/items/{product_id}",
    response_model=CartResponse,
    summary="Set cart item quantity",
)
def update_cart_item(
    product_id: UUID,
    payload: CartItemUpdateRequest,
    db: Annotated[Session, Depends(get_db)],
    current: CustomerCart,
):
    return cart_service.update_item(db, current, product_id, payload)


@router.delete(
    "/items/{product_id}",
    response_model=CartResponse,
    summary="Remove cart item",
)
def remove_cart_item(
    product_id: UUID,
    db: Annotated[Session, Depends(get_db)],
    current: CustomerCart,
):
    return cart_service.remove_item(db, current, product_id)


@router.delete(
    "",
    response_model=CartResponse,
    summary="Clear cart items",
    description="Removes all items; the selected warehouse is kept.",
)
def clear_cart(db: Annotated[Session, Depends(get_db)], current: CustomerCart):
    return cart_service.clear_cart(db, current)
