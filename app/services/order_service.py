"""Customer orders: snapshot the cart, create a Stripe Checkout Session, cancel unpaid."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.deps import CurrentUser, ensure_permission
from app.models import Customer, Order, OrderItem, Payment, User, Warehouse
from app.models.constants import (
    OrderStatus,
    PaymentProvider,
    PaymentStatus,
    RoleCode,
    UnitCode,
)
from app.schemas.orders import (
    OrderCancelRequest,
    OrderCreateResponse,
    OrderItemResponse,
    OrderListItem,
    OrderListResponse,
    OrderPaymentSummary,
    OrderResponse,
)
from app.services import cart_service, customer_service, store_service, stripe_service

CURRENCY = "INR"


def _gen_order_number(db: Session) -> str:
    """Server-side id, e.g. ORD-20261207-A1B2C3 (client never sends this)."""
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    for _ in range(5):
        number = f"ORD-{day}-{uuid4().hex[:6].upper()}"
        exists = db.scalar(select(Order.id).where(Order.order_number == number))
        if exists is None:
            return number
    # Extremely unlikely; fall back to a longer suffix (still within 32 chars).
    return f"ORD-{day}-{uuid4().hex[:10].upper()}"


def _order_load_options():
    return (
        joinedload(Order.warehouse),
        joinedload(Order.customer),
        selectinload(Order.items),
    )


def _latest_payment(db: Session, order_id: UUID) -> Payment | None:
    return db.scalar(
        select(Payment)
        .where(Payment.order_id == order_id)
        .order_by(Payment.created_at.desc())
        .limit(1)
    )


def _is_customer(current: CurrentUser) -> bool:
    return current.role_code == RoleCode.CUSTOMER


def serialize_order(
    order: Order,
    payment: Payment | None,
    *,
    include_internal: bool,
) -> OrderResponse:
    items = sorted(order.items, key=lambda item: (item.product_name, item.sku))
    return OrderResponse(
        id=order.id,
        order_number=order.order_number,
        customer_id=order.customer_id,
        customer_name=order.customer.name,
        warehouse_id=order.warehouse_id,
        warehouse_code=order.warehouse.warehouse_code,
        warehouse_name=order.warehouse.name,
        status=order.status,
        currency=order.currency,
        subtotal=order.subtotal,
        total=order.total,
        cancel_reason=order.cancel_reason,
        refund_reason=order.refund_reason,
        paid_at=order.paid_at,
        cancelled_at=order.cancelled_at,
        stock_deducted=order.stock_deducted if include_internal else None,
        stock_deduct_error=order.stock_deduct_error if include_internal else None,
        items=[
            OrderItemResponse(
                id=item.id,
                product_id=item.product_id,
                product_name=item.product_name,
                sku=item.sku,
                unit_price=item.unit_price,
                qty=item.qty,
                line_total=item.line_total,
            )
            for item in items
        ],
        payment=(
            OrderPaymentSummary(
                id=payment.id,
                status=payment.status,
                amount=payment.amount,
                currency=payment.currency,
                paid_at=payment.paid_at,
            )
            if payment is not None
            else None
        ),
        created_at=order.created_at,
        updated_at=order.updated_at,
    )


def _build_stripe_line_items(order_items: list[OrderItem], unit_codes: dict[UUID, str]):
    """Stripe wants integer quantities; fractional qty becomes one priced line."""
    lines = []
    for item in order_items:
        if item.qty == item.qty.to_integral_value():
            quantity = int(item.qty)
            unit_amount = stripe_service.to_paise(item.unit_price)
            name = item.product_name
        else:
            quantity = 1
            unit_amount = stripe_service.to_paise(item.line_total)
            abbr = UnitCode.ABBREVIATIONS.get(unit_codes.get(item.product_id, ""), "")
            name = f"{item.product_name} ({item.qty.normalize():f} {abbr})".strip()
        lines.append(
            {
                "quantity": quantity,
                "price_data": {
                    "currency": stripe_service.CURRENCY,
                    "unit_amount": unit_amount,
                    "product_data": {"name": name[:250], "metadata": {"sku": item.sku}},
                },
            }
        )
    return lines


def create_order(db: Session, current: CurrentUser) -> OrderCreateResponse:
    """Cart → PENDING_PAYMENT order + PENDING payment + Stripe Checkout Session."""
    stripe_service.ensure_configured()
    customer = customer_service.get_customer_for_user(db, current.id)

    cart_service.lock_cart(db, customer)
    cart = cart_service.load_cart_for_customer(db, customer)
    if not cart.items:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Your cart is empty. Add items before placing an order.",
        )
    if not cart.warehouse.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Warehouse is inactive. Please choose another warehouse.",
        )

    order = Order(
        id=uuid4(),
        order_number=_gen_order_number(db),
        customer_id=customer.id,
        warehouse_id=cart.warehouse_id,
        status=OrderStatus.PENDING_PAYMENT,
        currency=CURRENCY,
        subtotal=Decimal("0.00"),
        total=Decimal("0.00"),
        stock_deducted=False,
    )
    unit_codes: dict[UUID, str] = {}
    subtotal = Decimal("0.00")
    for cart_item in sorted(cart.items, key=lambda i: (i.product.name, i.product.sku)):
        found = store_service.find_sellable(
            db,
            product_id=cart_item.product_id,
            warehouse_id=cart.warehouse_id,
        )
        sku = cart_item.product.sku
        if found is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"{cart_item.product.name} ({sku}) is no longer available in "
                    "this warehouse. Remove it from your cart and try again."
                ),
            )
        product, inventory = found
        if cart_item.qty > inventory.current_stock:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"{product.name} ({sku}) is not available in sufficient quantity. "
                    f"Currently available stock: {inventory.current_stock}. "
                    f"Requested: {cart_item.qty}."
                ),
            )
        assert product.price is not None
        total = cart_service.line_total(product.price, cart_item.qty)
        subtotal += total
        unit_codes[product.id] = product.unit_code
        order.items.append(
            OrderItem(
                product_id=product.id,
                product_name=product.name,
                sku=product.sku,
                unit_price=product.price,
                qty=cart_item.qty,
                line_total=total,
            )
        )

    # subtotal = sum of line totals; total = payable amount (same until tax/shipping).
    order.subtotal = cart_service.money(subtotal)
    order.total = order.subtotal
    db.add(order)
    db.flush()

    # Money row mirrors order.total; Stripe ids filled after Checkout Session create.
    payment = Payment(
        order_id=order.id,
        customer_id=customer.id,
        status=PaymentStatus.PENDING,
        amount=order.total,
        currency=CURRENCY,
        provider=PaymentProvider.STRIPE,
    )
    db.add(payment)
    db.flush()

    try:
        if not customer.stripe_customer_id:
            customer.stripe_customer_id = stripe_service.create_customer(
                email=customer.user.email,
                name=customer.name,
                phone=customer.phone,
                customer_id=str(customer.id),
            )
            db.add(customer)
        metadata = {
            "order_id": str(order.id),
            "payment_id": str(payment.id),
            "order_number": order.order_number,
        }
        session_id, checkout_url = stripe_service.create_checkout_session(
            line_items=_build_stripe_line_items(list(order.items), unit_codes),
            metadata=metadata,
            client_reference_id=order.order_number,
            stripe_customer_id=customer.stripe_customer_id,
            customer_email=customer.user.email,
            idempotency_key=f"checkout-{payment.id}",
        )
    except HTTPException:
        db.rollback()
        raise

    payment.stripe_checkout_session_id = session_id
    db.add(payment)
    db.commit()

    loaded = _load_order(db, order.id)
    assert loaded is not None
    return OrderCreateResponse(
        order=serialize_order(
            loaded,
            _latest_payment(db, loaded.id),
            include_internal=False,
        ),
        payment_id=payment.id,
        checkout_url=checkout_url,
    )


def _load_order(db: Session, order_id: UUID) -> Order | None:
    return db.scalar(
        select(Order)
        .where(Order.id == order_id)
        .options(*_order_load_options())
        .execution_options(populate_existing=True)
    )


def _scope_customer(
    db: Session,
    current: CurrentUser,
    *,
    own_permission: str,
    any_permission: str,
) -> Customer | None:
    """Customer → own scope (Customer row); staff → None (all) after permission check."""
    if _is_customer(current):
        ensure_permission(current, own_permission)
        return customer_service.get_customer_for_user(db, current.id)
    ensure_permission(current, any_permission)
    return None


def list_orders(
    db: Session,
    current: CurrentUser,
    *,
    status_filter: str | None = None,
    customer_id: UUID | None = None,
    warehouse_id: UUID | None = None,
    warehouse_code: str | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> OrderListResponse:
    customer = _scope_customer(
        db,
        current,
        own_permission="order.view_own",
        any_permission="order.list_all",
    )

    filters = []
    if customer is not None:
        # Shoppers only see their own orders (ignore staff-only filters).
        filters.append(Order.customer_id == customer.id)
    else:
        if customer_id is not None:
            filters.append(Order.customer_id == customer_id)
        if warehouse_id is not None:
            filters.append(Order.warehouse_id == warehouse_id)
        if warehouse_code and warehouse_code.strip():
            wh = db.scalar(
                select(Warehouse.id).where(
                    func.lower(Warehouse.warehouse_code)
                    == warehouse_code.strip().lower()
                )
            )
            if wh is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Warehouse '{warehouse_code.strip().upper()}' not found.",
                )
            filters.append(Order.warehouse_id == wh)

    if status_filter:
        if status_filter not in OrderStatus.ALL:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid status. Use one of: {', '.join(OrderStatus.ALL)}.",
            )
        filters.append(Order.status == status_filter)

    if q and q.strip():
        pattern = f"%{q.strip()}%"
        if customer is not None:
            filters.append(Order.order_number.ilike(pattern))
        else:
            # Staff: order number, customer name, or customer login email.
            filters.append(
                or_(
                    Order.order_number.ilike(pattern),
                    Customer.name.ilike(pattern),
                    User.email.ilike(pattern),
                )
            )

    count_stmt = select(func.count()).select_from(Order)
    stmt = select(Order).options(*_order_load_options())
    if customer is None and q and q.strip():
        count_stmt = (
            count_stmt.join(Customer, Customer.id == Order.customer_id).join(
                User, User.id == Customer.user_id
            )
        )
        stmt = stmt.join(Customer, Customer.id == Order.customer_id).join(
            User, User.id == Customer.user_id
        )
    if filters:
        count_stmt = count_stmt.where(*filters)
        stmt = stmt.where(*filters)

    total = db.scalar(count_stmt) or 0

    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    stmt = (
        stmt.order_by(Order.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = db.scalars(stmt).unique().all()

    return OrderListResponse(
        items=[
            OrderListItem(
                id=row.id,
                order_number=row.order_number,
                customer_id=row.customer_id,
                customer_name=row.customer.name,
                warehouse_id=row.warehouse_id,
                warehouse_code=row.warehouse.warehouse_code,
                status=row.status,
                currency=row.currency,
                total=row.total,
                items_count=len(row.items),
                paid_at=row.paid_at,
                created_at=row.created_at,
            )
            for row in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_order(db: Session, current: CurrentUser, order_id: UUID) -> OrderResponse:
    customer = _scope_customer(
        db,
        current,
        own_permission="order.view_own",
        any_permission="order.view_any",
    )
    order = _load_order(db, order_id)
    # Other customers' orders look like "not found" (no existence leak).
    if order is None or (customer is not None and order.customer_id != customer.id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found.",
        )
    return serialize_order(
        order,
        _latest_payment(db, order.id),
        include_internal=customer is None,
    )


def cancel_order(
    db: Session,
    current: CurrentUser,
    order_id: UUID,
    payload: OrderCancelRequest | None,
) -> OrderResponse:
    """Explicit cancel only — own PENDING_PAYMENT orders."""
    ensure_permission(current, "order.cancel_own")
    customer = customer_service.get_customer_for_user(db, current.id)

    # Lock order first (same order as the webhook) to avoid cancel/paid races.
    order = db.scalar(
        select(Order)
        .where(Order.id == order_id, Order.customer_id == customer.id)
        .with_for_update()
    )
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found.",
        )
    if order.status != OrderStatus.PENDING_PAYMENT:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only orders that are waiting for payment can be cancelled.",
        )

    pending_payments = db.scalars(
        select(Payment)
        .where(
            Payment.order_id == order.id,
            Payment.status.in_([PaymentStatus.PENDING, PaymentStatus.FAILED]),
        )
        .with_for_update()
    ).all()
    session_ids: list[str] = []
    for payment in pending_payments:
        payment.status = PaymentStatus.CANCELLED
        db.add(payment)
        if payment.stripe_checkout_session_id:
            session_ids.append(payment.stripe_checkout_session_id)

    order.status = OrderStatus.CANCELLED
    order.cancel_reason = payload.reason if payload else None
    order.cancelled_at = datetime.now(timezone.utc)
    db.add(order)
    db.commit()

    for session_id in session_ids:
        stripe_service.expire_checkout_session(session_id)

    loaded = _load_order(db, order_id)
    assert loaded is not None
    return serialize_order(
        loaded,
        _latest_payment(db, order_id),
        include_internal=False,
    )
