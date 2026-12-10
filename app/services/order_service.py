"""Customer orders: cart snapshot, soft holds, Stripe Checkout, cancel / retry / TTL."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.deps import CurrentUser, ensure_permission
from app.models import Cart, Customer, Inventory, Order, OrderItem, Payment, User, Warehouse
from app.models.constants import (
    HoldStatus,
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
from app.services import (
    cart_service,
    customer_service,
    hold_service,
    store_service,
    stripe_service,
)

CURRENCY = "INR"
STRIPE_CHECKOUT_RETRY_DETAIL = (
    "Your order was saved but checkout could not be started. "
    "Call POST /api/v1/orders/{order_id}/pay to try again."
)

logger = logging.getLogger(__name__)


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
        joinedload(Order.customer).joinedload(Customer.user),
        selectinload(Order.items).joinedload(OrderItem.product),
    )


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _snapshot_qty_key(qty: Decimal) -> str:
    return format(qty.normalize(), "f")


def _cart_snapshot_from_cart(cart: Cart) -> list[dict]:
    lines = [
        {"product_id": str(item.product_id), "qty": _snapshot_qty_key(item.qty)}
        for item in cart.items
    ]
    return sorted(lines, key=lambda row: row["product_id"])


def _normalize_stored_snapshot(raw: list | dict | None) -> list[dict]:
    if raw is None:
        return []
    lines = raw.get("lines", []) if isinstance(raw, dict) else list(raw)
    return sorted(
        [
            {"product_id": str(row["product_id"]), "qty": str(row["qty"])}
            for row in lines
        ],
        key=lambda row: row["product_id"],
    )


def _snapshots_equal(stored: list | dict | None, live: list[dict]) -> bool:
    return _normalize_stored_snapshot(stored) == _normalize_stored_snapshot(live)


def _detach_snapshot_lines(db: Session, cart: Cart, snapshot: list[dict]) -> None:
    product_ids = {UUID(row["product_id"]) for row in snapshot}
    for item in list(cart.items):
        if item.product_id in product_ids:
            db.delete(item)


def _find_active_unpaid_order(
    db: Session,
    *,
    customer_id: UUID,
    warehouse_id: UUID,
) -> Order | None:
    now = _now()
    return db.scalar(
        select(Order)
        .where(
            Order.customer_id == customer_id,
            Order.warehouse_id == warehouse_id,
            Order.status == OrderStatus.PENDING_PAYMENT,
            Order.hold_status == HoldStatus.ACTIVE,
            Order.hold_expires_at.isnot(None),
            Order.hold_expires_at > now,
        )
        .with_for_update()
    )


def _latest_pending_payment(db: Session, order_id: UUID) -> Payment | None:
    return db.scalar(
        select(Payment)
        .where(
            Payment.order_id == order_id,
            Payment.status == PaymentStatus.PENDING,
        )
        .order_by(Payment.created_at.desc())
        .limit(1)
    )


def _order_has_succeeded_payment(db: Session, order_id: UUID) -> bool:
    found = db.scalar(
        select(Payment.id).where(
            Payment.order_id == order_id,
            Payment.status == PaymentStatus.SUCCEEDED,
        )
    )
    return found is not None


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
        prepared_at=order.prepared_at,
        dispatched_at=order.dispatched_at,
        delivered_at=order.delivered_at,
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


def _unit_codes_from_order(order: Order) -> dict[UUID, str]:
    codes: dict[UUID, str] = {}
    for item in order.items:
        if item.product is not None:
            codes[item.product_id] = item.product.unit_code
    return codes


def _stripe_checkout_retry_http(order_id: UUID) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=STRIPE_CHECKOUT_RETRY_DETAIL.replace("{order_id}", str(order_id)),
    )


def _ensure_checkout_session(
    db: Session,
    order: Order,
    payment: Payment,
    customer: Customer,
    *,
    unit_codes: dict[UUID, str] | None = None,
) -> str:
    """Create or reuse an open Stripe Checkout Session; commit session_id on payment."""
    if payment.stripe_checkout_session_id:
        try:
            session = stripe_service.retrieve_checkout_session(
                payment.stripe_checkout_session_id
            )
            if stripe_service.checkout_session_is_open(session):
                url = stripe_service._stripe_value(session, "url")
                if url:
                    return str(url)
        except HTTPException:
            pass

    if not customer.stripe_customer_id:
        customer.stripe_customer_id = stripe_service.create_customer(
            email=customer.user.email,
            name=customer.name,
            phone=customer.phone,
            customer_id=str(customer.id),
        )
        db.add(customer)
        db.flush()

    codes = unit_codes or _unit_codes_from_order(order)
    metadata = {
        "order_id": str(order.id),
        "payment_id": str(payment.id),
        "order_number": order.order_number,
    }
    line_items = _build_stripe_line_items(list(order.items), codes)
    # Include a short nonce so a previous failed/partial attempt (same payment id,
    # different success/cancel URLs) does not trip Stripe idempotency reuse rules.
    idem_key = f"checkout-{payment.id}-{uuid4().hex[:10]}"
    session_id, checkout_url = stripe_service.create_checkout_session(
        line_items=line_items,
        metadata=metadata,
        client_reference_id=order.order_number,
        stripe_customer_id=customer.stripe_customer_id,
        customer_email=customer.user.email,
        idempotency_key=idem_key,
    )
    payment.stripe_checkout_session_id = session_id
    db.add(payment)
    db.commit()
    return checkout_url


def _build_order_from_cart(
    db: Session,
    *,
    cart: Cart,
    customer: Customer,
) -> tuple[Order, dict[UUID, str], list[dict]]:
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
    hold_lines: list[tuple[Inventory, Decimal]] = []
    subtotal = Decimal("0.00")
    snapshot = _cart_snapshot_from_cart(cart)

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
        avail = hold_service.available_qty(inventory)
        if cart_item.qty > avail:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"{product.name} ({sku}) is not available in sufficient quantity. "
                    f"Currently available stock: {avail}. "
                    f"Requested: {cart_item.qty}."
                ),
            )
        assert product.price is not None
        line = cart_service.line_total(product.price, cart_item.qty)
        subtotal += line
        unit_codes[product.id] = product.unit_code
        hold_lines.append((inventory, cart_item.qty))
        order.items.append(
            OrderItem(
                product_id=product.id,
                product_name=product.name,
                sku=product.sku,
                unit_price=product.price,
                qty=cart_item.qty,
                line_total=line,
            )
        )

    order.subtotal = cart_service.money(subtotal)
    order.total = order.subtotal
    cart.version = (cart.version or 1) + 1
    order.cart_version = cart.version
    order.cart_snapshot = snapshot
    db.add(order)
    db.flush()
    hold_service.create_holds_for_order(db, order, hold_lines)
    _detach_snapshot_lines(db, cart, snapshot)
    db.add(cart)
    return order, unit_codes, snapshot


def create_order(db: Session, current: CurrentUser) -> OrderCreateResponse:
    """Cart → PENDING_PAYMENT order + soft hold + PENDING payment + Stripe Checkout."""
    lazy_expire_unpaid_orders(db)
    stripe_service.ensure_configured()
    customer = customer_service.get_customer_for_user(db, current.id)

    cart = cart_service.lock_cart(db, customer)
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

    live_snapshot = _cart_snapshot_from_cart(cart)
    existing = _find_active_unpaid_order(
        db,
        customer_id=customer.id,
        warehouse_id=cart.warehouse_id,
    )
    if existing is not None:
        if not _snapshots_equal(existing.cart_snapshot, live_snapshot):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "active_unpaid_order_cart_mismatch",
                    "message": (
                        "You already have an unpaid order for this warehouse with a "
                        "different cart. Pay or cancel that order before creating a new one."
                    ),
                    "order_id": str(existing.id),
                },
            )
        payment = _latest_pending_payment(db, existing.id)
        if payment is None:
            payment = Payment(
                order_id=existing.id,
                customer_id=customer.id,
                status=PaymentStatus.PENDING,
                amount=existing.total,
                currency=existing.currency,
                provider=PaymentProvider.STRIPE,
            )
            db.add(payment)
            db.commit()
        try:
            checkout_url = _ensure_checkout_session(
                db, existing, payment, customer
            )
        except HTTPException:
            raise _stripe_checkout_retry_http(existing.id) from None
        loaded = _load_order(db, existing.id)
        assert loaded is not None
        return OrderCreateResponse(
            order=serialize_order(
                loaded,
                _latest_payment(db, loaded.id),
                include_internal=False,
            ),
            checkout_url=checkout_url,
        )

    order, unit_codes, _snapshot = _build_order_from_cart(db, cart=cart, customer=customer)

    payment = Payment(
        order_id=order.id,
        customer_id=customer.id,
        status=PaymentStatus.PENDING,
        amount=order.total,
        currency=CURRENCY,
        provider=PaymentProvider.STRIPE,
    )
    db.add(payment)
    db.commit()

    try:
        checkout_url = _ensure_checkout_session(
            db,
            order,
            payment,
            customer,
            unit_codes=unit_codes,
        )
    except HTTPException:
        raise _stripe_checkout_retry_http(order.id) from None

    loaded = _load_order(db, order.id)
    assert loaded is not None
    return OrderCreateResponse(
        order=serialize_order(
            loaded,
            _latest_payment(db, loaded.id),
            include_internal=False,
        ),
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


def _staff_warehouse_scope_id(current: CurrentUser) -> UUID | None:
    """Admin: None (all warehouses). Manager/Staff: must use assigned warehouse only."""
    if current.is_admin:
        return None
    if current.warehouse_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "You do not have enough credentials for warehouse orders yet. "
                "Ask an Admin to assign you to a warehouse, then try again."
            ),
        )
    return current.warehouse_id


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
    lazy_expire_unpaid_orders(db)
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
        # Manager/Staff: always locked to their warehouse (cannot browse others).
        scoped_wh = _staff_warehouse_scope_id(current)
        if scoped_wh is not None:
            filters.append(Order.warehouse_id == scoped_wh)
            if warehouse_id is not None and warehouse_id != scoped_wh:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You can only list orders for your assigned warehouse.",
                )
            if warehouse_code and warehouse_code.strip():
                wh = db.scalar(
                    select(Warehouse).where(
                        func.lower(Warehouse.warehouse_code)
                        == warehouse_code.strip().lower()
                    )
                )
                if wh is None or wh.id != scoped_wh:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="You can only list orders for your assigned warehouse.",
                    )
        else:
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
                        detail=(
                            f"Warehouse '{warehouse_code.strip().upper()}' not found."
                        ),
                    )
                filters.append(Order.warehouse_id == wh)
        if customer_id is not None:
            filters.append(Order.customer_id == customer_id)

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
    lazy_expire_unpaid_orders(db)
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
    if customer is None:
        scoped_wh = _staff_warehouse_scope_id(current)
        if scoped_wh is not None and order.warehouse_id != scoped_wh:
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
    lazy_expire_unpaid_orders(db)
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

    hold_service.release_holds_for_order(db, order)
    order.status = OrderStatus.CANCELLED
    order.cancel_reason = payload.reason if payload else None
    order.cancelled_at = _now()
    db.add(order)

    from app.realtime.socket import emit_notifications_after_commit
    from app.services import notification_service

    cancel_notifs = notification_service.notify_order_status(
        db,
        recipient_user_id=customer.user_id,
        order_id=order.id,
        order_number=order.order_number,
        status=OrderStatus.CANCELLED,
        warehouse_id=order.warehouse_id,
    )
    db.commit()
    emit_notifications_after_commit(cancel_notifs)

    for session_id in session_ids:
        stripe_service.expire_checkout_session(session_id)

    loaded = _load_order(db, order_id)
    assert loaded is not None
    return serialize_order(
        loaded,
        _latest_payment(db, order_id),
        include_internal=False,
    )


def _expire_open_checkout_or_raise(session_ids: list[str]) -> None:
    for session_id in session_ids:
        stripe_service.expire_checkout_session(session_id)
        try:
            session = stripe_service.retrieve_checkout_session(session_id)
        except HTTPException:
            continue
        if stripe_service.checkout_session_is_open(session):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "The previous checkout session is still open. "
                    "Wait a moment and try paying again."
                ),
            )


def retry_payment(
    db: Session,
    current: CurrentUser,
    order_id: UUID,
) -> OrderCreateResponse:
    """New Checkout Session for an unpaid order (cancels other pending payments)."""
    lazy_expire_unpaid_orders(db)
    stripe_service.ensure_configured()
    ensure_permission(current, "order.create")
    customer = customer_service.get_customer_for_user(db, current.id)

    order = db.scalar(
        select(Order)
        .where(Order.id == order_id, Order.customer_id == customer.id)
        .options(*_order_load_options())
        .with_for_update()
    )
    if order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found.",
        )

    if order.status != OrderStatus.PENDING_PAYMENT:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only orders waiting for payment can be paid again.",
        )
    if _order_has_succeeded_payment(db, order.id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This order has already been paid.",
        )

    pending_payments = db.scalars(
        select(Payment)
        .where(
            Payment.order_id == order.id,
            Payment.status == PaymentStatus.PENDING,
        )
        .with_for_update()
    ).all()
    session_ids: list[str] = []
    for payment in pending_payments:
        payment.status = PaymentStatus.CANCELLED
        db.add(payment)
        if payment.stripe_checkout_session_id:
            session_ids.append(payment.stripe_checkout_session_id)
    db.commit()

    if session_ids:
        _expire_open_checkout_or_raise(session_ids)

    order = db.scalar(
        select(Order)
        .where(Order.id == order_id, Order.customer_id == customer.id)
        .options(*_order_load_options())
        .with_for_update()
    )
    assert order is not None
    if order.status != OrderStatus.PENDING_PAYMENT or _order_has_succeeded_payment(
        db, order.id
    ):
        loaded = _load_order(db, order_id)
        assert loaded is not None
        latest = _latest_payment(db, order_id)
        if latest and latest.status == PaymentStatus.SUCCEEDED:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This order has already been paid.",
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This order is no longer waiting for payment.",
        )

    payment = Payment(
        order_id=order.id,
        customer_id=customer.id,
        status=PaymentStatus.PENDING,
        amount=order.total,
        currency=order.currency,
        provider=PaymentProvider.STRIPE,
    )
    db.add(payment)
    db.commit()

    try:
        checkout_url = _ensure_checkout_session(db, order, payment, customer)
    except HTTPException:
        raise _stripe_checkout_retry_http(order.id) from None

    loaded = _load_order(db, order.id)
    assert loaded is not None
    return OrderCreateResponse(
        order=serialize_order(
            loaded,
            _latest_payment(db, loaded.id),
            include_internal=False,
        ),
        checkout_url=checkout_url,
    )


def _cancel_expired_unpaid_order(db: Session, order: Order) -> tuple[bool, list[str]]:
    """Cancel one TTL-expired order inside a transaction."""
    if order.status != OrderStatus.PENDING_PAYMENT:
        return False, []
    if order.hold_status != HoldStatus.ACTIVE:
        return False, []
    if order.hold_expires_at is None or order.hold_expires_at >= _now():
        return False, []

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

    hold_service.release_holds_for_order(db, order)
    order.status = OrderStatus.CANCELLED
    order.cancel_reason = "Payment window expired"
    order.cancelled_at = _now()
    db.add(order)
    return True, session_ids


def expire_unpaid_orders(db: Session) -> int:
    """Cancel expired PENDING_PAYMENT orders and release soft holds.

    Used by optional cron/scripts and by lazy_expire_unpaid_orders on API traffic
    (Render Free has no cron).
    """
    now = _now()
    order_ids = list(
        db.scalars(
            select(Order.id).where(
                Order.status == OrderStatus.PENDING_PAYMENT,
                Order.hold_status == HoldStatus.ACTIVE,
                Order.hold_expires_at.isnot(None),
                Order.hold_expires_at < now,
            )
        ).all()
    )
    expired = 0
    for order_id in order_ids:
        order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
        if order is None:
            continue
        did_cancel, session_ids = _cancel_expired_unpaid_order(db, order)
        if did_cancel:
            db.commit()
            expired += 1
            for session_id in session_ids:
                stripe_service.expire_checkout_session(session_id)
        else:
            db.rollback()
    return expired


def lazy_expire_unpaid_orders(db: Session) -> int:
    """Best-effort hold TTL sweep on normal API requests (no Render cron needed)."""
    try:
        return expire_unpaid_orders(db)
    except Exception:
        logger.exception("lazy_expire_unpaid_orders failed")
        try:
            db.rollback()
        except Exception:
            pass
        return 0
