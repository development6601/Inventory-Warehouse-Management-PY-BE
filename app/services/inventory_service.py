"""Module 4 inventory business logic.

Stock lives per (product, warehouse). Every write updates `current_stock` and
inserts a Module 5 `inventory_transactions` row in the same DB commit.
Manager/Staff are limited to their assigned warehouse; Admin can use any.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.deps import CurrentUser
from app.models import (
    Inventory,
    InventoryTransaction,
    Product,
    StockTransfer,
    StockTransferItem,
    Warehouse,
)
from app.models.constants import InventoryTransactionType, TransferDirection, UnitCode
from app.schemas.inventories import (
    InventoryListResponse,
    InventoryResponse,
    StockAdjustRequest,
    StockInRequest,
    StockMutationResponse,
    StockOutRequest,
    StockTransferCreateRequest,
    StockTransferListItem,
    StockTransferListResponse,
    StockTransferResponse,
    TransferItemResponse,
)
from app.services import hold_service
from app.services.idempotency_service import IdempotencyContext, finalize as finalize_idempotency


def _gen_reference(prefix: str) -> str:
    """Server-side document id, e.g. IN-20261130-A1B2C3 (client never sends this)."""
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"{prefix}-{day}-{uuid4().hex[:6].upper()}"


def _validate_qty_for_unit(product: Product, qty: Decimal) -> None:
    """Reject fractional stock moves for UNIT products (same rule as cart)."""
    detail = UnitCode.fractional_value_error(
        product.unit_code, qty, field="Quantity", sku=product.sku
    )
    if detail:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def _to_inventory_response(inv: Inventory) -> InventoryResponse:
    product = inv.product
    warehouse = inv.warehouse
    threshold = product.minimum_stock_threshold
    available = hold_service.available_qty(inv)
    return InventoryResponse(
        id=inv.id,
        product_id=product.id,
        sku=product.sku,
        product_name=product.name,
        unit_code=product.unit_code,
        warehouse_id=warehouse.id,
        warehouse_code=warehouse.warehouse_code,
        warehouse_name=warehouse.name,
        current_stock=inv.current_stock,
        minimum_stock_threshold=threshold,
        # Low when available (on-hand − reserved) reaches or falls below minimum.
        is_low_stock=available <= threshold,
        created_at=inv.created_at,
        updated_at=inv.updated_at,
    )


def _get_warehouse_by_code(db: Session, warehouse_code: str) -> Warehouse:
    warehouse = db.scalar(
        select(Warehouse).where(
            func.lower(Warehouse.warehouse_code) == warehouse_code.strip().lower()
        )
    )
    if warehouse is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"Warehouse '{warehouse_code.strip().upper()}' not found. "
                "Use a short code such as W1, W2, or W3."
            ),
        )
    return warehouse


def _require_assigned_warehouse(current: CurrentUser) -> UUID:
    if current.warehouse_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "You do not have enough credentials for warehouse stock yet. "
                "Ask an Admin to assign you to a warehouse, then try again."
            ),
        )
    return current.warehouse_id


def _assert_warehouse_access(
    current: CurrentUser,
    warehouse: Warehouse,
    *,
    action: str,
) -> None:
    """Admin: any warehouse. Others: only their assigned warehouse."""
    if current.is_admin:
        return
    own_id = _require_assigned_warehouse(current)
    if warehouse.id != own_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"You do not have enough credentials to {action} for another "
                "warehouse. You can only use your assigned warehouse."
            ),
        )


def _resolve_list_warehouse_id(
    db: Session,
    current: CurrentUser,
    warehouse_code: str | None,
) -> UUID | None:
    """None = Admin listing all warehouses; otherwise a single warehouse UUID."""
    if current.is_admin:
        if not warehouse_code:
            return None
        return _get_warehouse_by_code(db, warehouse_code).id

    own_id = _require_assigned_warehouse(current)
    if warehouse_code:
        warehouse = _get_warehouse_by_code(db, warehouse_code)
        if warehouse.id != own_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "You do not have enough credentials to view another "
                    "warehouse's stock."
                ),
            )
    return own_id


def _resolve_product(
    db: Session,
    *,
    product_id: UUID | None,
    sku: str | None,
    require_active: bool,
) -> Product:
    if product_id is not None:
        product = db.get(Product, product_id)
    else:
        assert sku is not None
        product = db.scalar(
            select(Product).where(func.lower(Product.sku) == sku.lower())
        )

    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found.",
        )
    if require_active and not product.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Product is inactive and cannot be used for stock operations.",
        )
    return product


def _assert_warehouse_active(warehouse: Warehouse) -> None:
    if not warehouse.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Warehouse is inactive and cannot be used for stock operations.",
        )


def _lock_inventory(
    db: Session,
    *,
    product_id: UUID,
    warehouse_id: UUID,
) -> Inventory | None:
    # Row lock so two concurrent stock-outs cannot both pass the qty check.
    return db.scalar(
        select(Inventory)
        .where(
            Inventory.product_id == product_id,
            Inventory.warehouse_id == warehouse_id,
        )
        .with_for_update()
    )


def _get_or_create_locked_inventory(
    db: Session,
    *,
    product_id: UUID,
    warehouse_id: UUID,
) -> Inventory:
    """First stock-in / transfer-in creates the row; then lock it for the update."""
    inv = _lock_inventory(db, product_id=product_id, warehouse_id=warehouse_id)
    if inv is not None:
        return inv
    inv = Inventory(
        product_id=product_id,
        warehouse_id=warehouse_id,
        current_stock=Decimal("0"),
    )
    db.add(inv)
    db.flush()
    locked = _lock_inventory(db, product_id=product_id, warehouse_id=warehouse_id)
    assert locked is not None
    return locked


def _load_inventory(db: Session, inventory_id: UUID) -> Inventory | None:
    return db.scalar(
        select(Inventory)
        .where(Inventory.id == inventory_id)
        .options(
            joinedload(Inventory.product),
            joinedload(Inventory.warehouse),
        )
    )


def _insufficient_stock_detail(
    *,
    available: Decimal,
    requested: Decimal,
) -> str:
    return (
        "Product is not available in sufficient quantity. "
        f"Currently available stock: {available}. Requested: {requested}."
    )


def _write_transaction(
    db: Session,
    *,
    product_id: UUID,
    warehouse_id: UUID,
    transaction_type: str,
    before: Decimal,
    after: Decimal,
    delta: Decimal,
    reference_number: str,
    performed_by_id: UUID,
    reason: str | None = None,
    transfer_id: UUID | None = None,
    transfer_direction: str | None = None,
) -> InventoryTransaction:
    """Immutable Module 5 history row; caller must commit with the stock change."""
    tx = InventoryTransaction(
        product_id=product_id,
        warehouse_id=warehouse_id,
        transaction_type=transaction_type,
        quantity_before=before,
        quantity_after=after,
        quantity_delta=delta,
        reference_number=reference_number,
        reason=reason,
        transfer_id=transfer_id,
        transfer_direction=transfer_direction,
        performed_by_id=performed_by_id,
    )
    db.add(tx)
    db.flush()
    return tx


def list_inventories(
    db: Session,
    current: CurrentUser,
    *,
    warehouse_code: str | None = None,
    product_id: UUID | None = None,
    q: str | None = None,
    low_stock_only: bool | None = None,
    page: int = 1,
    page_size: int = 20,
) -> InventoryListResponse:
    scoped_wh = _resolve_list_warehouse_id(db, current, warehouse_code)

    filters = []
    if scoped_wh is not None:
        filters.append(Inventory.warehouse_id == scoped_wh)
    if product_id is not None:
        filters.append(Inventory.product_id == product_id)
    if q:
        pattern = f"%{q.strip()}%"
        filters.append(or_(Product.sku.ilike(pattern), Product.name.ilike(pattern)))
    if low_stock_only:
        filters.append(
            (Inventory.current_stock - Inventory.reserved_qty)
            <= Product.minimum_stock_threshold
        )

    count_stmt = (
        select(func.count())
        .select_from(Inventory)
        .join(Product, Product.id == Inventory.product_id)
        .join(Warehouse, Warehouse.id == Inventory.warehouse_id)
    )
    if filters:
        count_stmt = count_stmt.where(*filters)
    total = db.scalar(count_stmt) or 0

    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    offset = (page - 1) * page_size

    stmt = (
        select(Inventory)
        .join(Product, Product.id == Inventory.product_id)
        .join(Warehouse, Warehouse.id == Inventory.warehouse_id)
        .options(
            joinedload(Inventory.product),
            joinedload(Inventory.warehouse),
        )
        .order_by(Warehouse.warehouse_code, Product.name, Product.sku)
        .offset(offset)
        .limit(page_size)
    )
    if filters:
        stmt = stmt.where(*filters)

    rows = db.scalars(stmt).unique().all()
    return InventoryListResponse(
        items=[_to_inventory_response(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


def list_warehouse_inventories(
    db: Session,
    current: CurrentUser,
    warehouse_id: UUID,
    *,
    q: str | None = None,
    low_stock_only: bool | None = None,
    page: int = 1,
    page_size: int = 20,
) -> InventoryListResponse:
    warehouse = db.get(Warehouse, warehouse_id)
    if warehouse is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Warehouse not found.",
        )
    _assert_warehouse_access(current, warehouse, action="view stock")
    return list_inventories(
        db,
        current,
        warehouse_code=warehouse.warehouse_code,
        q=q,
        low_stock_only=low_stock_only,
        page=page,
        page_size=page_size,
    )


def get_inventory(
    db: Session,
    current: CurrentUser,
    inventory_id: UUID,
) -> InventoryResponse:
    inv = _load_inventory(db, inventory_id)
    if inv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Inventory record not found.",
        )
    _assert_warehouse_access(current, inv.warehouse, action="view stock")
    return _to_inventory_response(inv)


def stock_in(
    db: Session,
    current: CurrentUser,
    payload: StockInRequest,
    idempotency: IdempotencyContext | None = None,
) -> StockMutationResponse:
    """Receive goods: increase stock and log type IN."""
    warehouse = _get_warehouse_by_code(db, payload.warehouse_code)
    _assert_warehouse_active(warehouse)
    _assert_warehouse_access(current, warehouse, action="stock-in")
    product = _resolve_product(
        db,
        product_id=payload.product_id,
        sku=payload.sku,
        require_active=True,
    )
    _validate_qty_for_unit(product, payload.quantity)

    inv = _get_or_create_locked_inventory(
        db,
        product_id=product.id,
        warehouse_id=warehouse.id,
    )
    before = inv.current_stock
    after = before + payload.quantity
    inv.current_stock = after
    db.add(inv)

    ref = _gen_reference("IN")
    tx = _write_transaction(
        db,
        product_id=product.id,
        warehouse_id=warehouse.id,
        transaction_type=InventoryTransactionType.IN,
        before=before,
        after=after,
        delta=payload.quantity,
        reference_number=ref,
        performed_by_id=current.id,
        reason=payload.notes,
    )
    # Local imports avoid circular deps (alerts ↔ inventory ↔ notifications).
    from app.models.constants import AlertSyncResult, NotificationEventType
    from app.realtime.socket import emit_notifications_after_commit
    from app.services import notification_service
    from app.services.stock_alert_service import sync_alert_for_inventory

    available_after = hold_service.available_qty(inv)
    sync_result, alert = sync_alert_for_inventory(
        db, product, warehouse, available_after
    )
    created = notification_service.notify_stock_line(
        db,
        event_type=NotificationEventType.STOCK_IN,
        product=product,
        warehouse=warehouse,
        quantity=payload.quantity,
        reference_number=ref,
        reason=payload.notes,
    )
    low_rows = notification_service.apply_low_stock_alert_sync(
        db,
        sync_result=sync_result,
        alert=alert,
        product=product,
        warehouse=warehouse,
        current_stock=available_after,
        reference_number=ref,
    )
    if sync_result == AlertSyncResult.CREATED:
        created.extend(low_rows)
        updated = []
    else:
        updated = low_rows

    db.flush()
    refreshed = _load_inventory(db, inv.id)
    assert refreshed is not None
    response = StockMutationResponse(
        inventory=_to_inventory_response(refreshed),
        reference_number=ref,
        transaction_id=tx.id,
        message="Stock-in recorded successfully.",
    )
    finalize_idempotency(
        db,
        idempotency,
        status_code=201,
        response_body=response.model_dump(mode="json"),
    )
    db.commit()
    from app.core.cache import invalidate_after_stock_change

    invalidate_after_stock_change(warehouse.id)
    emit_notifications_after_commit(created)
    emit_notifications_after_commit(updated, event="notification_updated")
    return response


def stock_out(
    db: Session,
    current: CurrentUser,
    payload: StockOutRequest,
    idempotency: IdempotencyContext | None = None,
) -> StockMutationResponse:
    """Issue/consume stock; never goes below zero (clear available/requested message)."""
    warehouse = _get_warehouse_by_code(db, payload.warehouse_code)
    _assert_warehouse_active(warehouse)
    _assert_warehouse_access(current, warehouse, action="stock-out")
    product = _resolve_product(
        db,
        product_id=payload.product_id,
        sku=payload.sku,
        require_active=True,
    )
    _validate_qty_for_unit(product, payload.quantity)

    inv = _lock_inventory(db, product_id=product.id, warehouse_id=warehouse.id)
    available = hold_service.available_qty(inv) if inv is not None else Decimal("0")
    if inv is None or available < payload.quantity:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_insufficient_stock_detail(
                available=available,
                requested=payload.quantity,
            ),
        )

    hold_service.assert_available_for_reduction(
        inv, payload.quantity, action="stock-out"
    )

    before = inv.current_stock
    after = before - payload.quantity
    inv.current_stock = after
    db.add(inv)

    ref = _gen_reference("OUT")
    tx = _write_transaction(
        db,
        product_id=product.id,
        warehouse_id=warehouse.id,
        transaction_type=InventoryTransactionType.OUT,
        before=before,
        after=after,
        delta=-payload.quantity,
        reference_number=ref,
        performed_by_id=current.id,
        reason=payload.notes,
    )
    from app.models.constants import AlertSyncResult, NotificationEventType
    from app.realtime.socket import emit_notifications_after_commit
    from app.services import notification_service
    from app.services.stock_alert_service import sync_alert_for_inventory

    available_after = hold_service.available_qty(inv)
    sync_result, alert = sync_alert_for_inventory(
        db, product, warehouse, available_after
    )
    created = notification_service.notify_stock_line(
        db,
        event_type=NotificationEventType.STOCK_OUT,
        product=product,
        warehouse=warehouse,
        quantity=payload.quantity,
        reference_number=ref,
        reason=payload.notes,
    )
    low_rows = notification_service.apply_low_stock_alert_sync(
        db,
        sync_result=sync_result,
        alert=alert,
        product=product,
        warehouse=warehouse,
        current_stock=available_after,
        reference_number=ref,
    )
    if sync_result == AlertSyncResult.CREATED:
        created.extend(low_rows)
        updated = []
    else:
        updated = low_rows

    db.flush()
    refreshed = _load_inventory(db, inv.id)
    assert refreshed is not None
    response = StockMutationResponse(
        inventory=_to_inventory_response(refreshed),
        reference_number=ref,
        transaction_id=tx.id,
        message="Stock-out recorded successfully.",
    )
    finalize_idempotency(
        db,
        idempotency,
        status_code=200,
        response_body=response.model_dump(mode="json"),
    )
    db.commit()
    from app.core.cache import invalidate_after_stock_change

    invalidate_after_stock_change(warehouse.id)
    emit_notifications_after_commit(created)
    emit_notifications_after_commit(updated, event="notification_updated")
    return response


def adjust_stock(
    db: Session,
    current: CurrentUser,
    payload: StockAdjustRequest,
    idempotency: IdempotencyContext | None = None,
) -> StockMutationResponse:
    """Signed correction (+/−). Reason is required by the request schema."""
    warehouse = _get_warehouse_by_code(db, payload.warehouse_code)
    _assert_warehouse_active(warehouse)
    _assert_warehouse_access(current, warehouse, action="adjust stock")
    product = _resolve_product(
        db,
        product_id=payload.product_id,
        sku=payload.sku,
        require_active=True,
    )
    _validate_qty_for_unit(product, payload.quantity_delta)

    # Positive delta may create a new inventory row; negative needs existing stock.
    if payload.quantity_delta > 0:
        inv = _get_or_create_locked_inventory(
            db,
            product_id=product.id,
            warehouse_id=warehouse.id,
        )
    else:
        inv = _lock_inventory(db, product_id=product.id, warehouse_id=warehouse.id)
        available = hold_service.available_qty(inv) if inv is not None else Decimal("0")
        if inv is None or available + payload.quantity_delta < 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Adjustment would reduce stock below zero. "
                    f"Currently available stock: {available}. "
                    f"Adjustment: {payload.quantity_delta}."
                ),
            )
        hold_service.assert_available_for_reduction(
            inv, -payload.quantity_delta, action="adjust stock down"
        )

    before = inv.current_stock
    after = before + payload.quantity_delta
    if after < 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Adjustment would reduce stock below zero. "
                f"Currently available stock: {before}. "
                f"Adjustment: {payload.quantity_delta}."
            ),
        )
    inv.current_stock = after
    db.add(inv)

    ref = _gen_reference("ADJ")
    tx = _write_transaction(
        db,
        product_id=product.id,
        warehouse_id=warehouse.id,
        transaction_type=InventoryTransactionType.ADJUSTMENT,
        before=before,
        after=after,
        delta=payload.quantity_delta,
        reference_number=ref,
        performed_by_id=current.id,
        reason=payload.reason,
    )
    from app.models.constants import AlertSyncResult, NotificationEventType
    from app.realtime.socket import emit_notifications_after_commit
    from app.services import notification_service
    from app.services.stock_alert_service import sync_alert_for_inventory

    available_after = hold_service.available_qty(inv)
    sync_result, alert = sync_alert_for_inventory(
        db, product, warehouse, available_after
    )
    created = notification_service.notify_stock_line(
        db,
        event_type=NotificationEventType.STOCK_ADJUST,
        product=product,
        warehouse=warehouse,
        quantity=payload.quantity_delta,
        reference_number=ref,
        reason=payload.reason,
    )
    low_rows = notification_service.apply_low_stock_alert_sync(
        db,
        sync_result=sync_result,
        alert=alert,
        product=product,
        warehouse=warehouse,
        current_stock=available_after,
        reference_number=ref,
    )
    if sync_result == AlertSyncResult.CREATED:
        created.extend(low_rows)
        updated = []
    else:
        updated = low_rows

    db.flush()
    refreshed = _load_inventory(db, inv.id)
    assert refreshed is not None
    response = StockMutationResponse(
        inventory=_to_inventory_response(refreshed),
        reference_number=ref,
        transaction_id=tx.id,
        message="Stock adjustment recorded successfully.",
    )
    finalize_idempotency(
        db,
        idempotency,
        status_code=200,
        response_body=response.model_dump(mode="json"),
    )
    db.commit()
    from app.core.cache import invalidate_after_stock_change

    invalidate_after_stock_change(warehouse.id)
    emit_notifications_after_commit(created)
    emit_notifications_after_commit(updated, event="notification_updated")
    return response


def _to_transfer_response(transfer: StockTransfer) -> StockTransferResponse:
    return StockTransferResponse(
        id=transfer.id,
        reference_number=transfer.reference_number,
        source_warehouse_id=transfer.source_warehouse_id,
        source_warehouse_code=transfer.source_warehouse.warehouse_code,
        destination_warehouse_id=transfer.destination_warehouse_id,
        destination_warehouse_code=transfer.destination_warehouse.warehouse_code,
        reason=transfer.reason,
        transferred_by_id=transfer.transferred_by_id,
        transferred_by_name=transfer.transferred_by.name,
        items=[
            TransferItemResponse(
                id=item.id,
                product_id=item.product_id,
                sku=item.product.sku,
                product_name=item.product.name,
                quantity=item.quantity,
            )
            for item in transfer.items
        ],
        created_at=transfer.created_at,
        updated_at=transfer.updated_at,
    )


def create_transfer(
    db: Session,
    current: CurrentUser,
    payload: StockTransferCreateRequest,
    idempotency: IdempotencyContext | None = None,
) -> StockTransferResponse:
    """Move stock source → destination as one document (who + optional why).

    Each product line: decrease source, increase dest, write two TRANSFER
    history legs (OUT then IN) sharing the same reference_number / transfer_id.
    All lines succeed or the whole request fails (single commit).
    Manager may only transfer *from* their assigned warehouse.

    Inventory row locks are taken up front in sorted (warehouse_id, product_id)
    order to avoid deadlocks under concurrent multi-product / opposite-direction
    transfers.
    """
    source = _get_warehouse_by_code(db, payload.source_warehouse_code)
    dest = _get_warehouse_by_code(db, payload.destination_warehouse_code)
    _assert_warehouse_active(source)
    _assert_warehouse_active(dest)
    _assert_warehouse_access(current, source, action="transfer stock from")

    resolved: list[tuple[Product, Decimal]] = []
    seen: set[UUID] = set()
    for item in payload.items:
        product = _resolve_product(
            db,
            product_id=item.product_id,
            sku=item.sku,
            require_active=True,
        )
        if product.id in seen:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Duplicate product in transfer items: {product.sku}.",
            )
        _validate_qty_for_unit(product, item.quantity)
        seen.add(product.id)
        resolved.append((product, item.quantity))

    # Same product order across concurrent same-direction transfers.
    resolved.sort(key=lambda pair: pair[0].id)

    # Fast fail before creating the transfer header; locks re-check below.
    for product, qty in resolved:
        inv = db.scalar(
            select(Inventory).where(
                Inventory.product_id == product.id,
                Inventory.warehouse_id == source.id,
            )
        )
        available = hold_service.available_qty(inv) if inv is not None else Decimal("0")
        if available < qty:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Insufficient stock for {product.sku} at "
                    f"{source.warehouse_code}. "
                    + _insufficient_stock_detail(available=available, requested=qty)
                ),
            )

    ref = _gen_reference("TRF")
    transfer = StockTransfer(
        reference_number=ref,
        source_warehouse_id=source.id,
        destination_warehouse_id=dest.id,
        transferred_by_id=current.id,
        reason=payload.reason,
    )
    db.add(transfer)
    db.flush()

    # Lock every (warehouse, product) row in one global order so concurrent
    # multi-product or opposite-direction transfers cannot deadlock.
    lock_keys = sorted(
        {(source.id, product.id) for product, _ in resolved}
        | {(dest.id, product.id) for product, _ in resolved}
    )
    locked: dict[tuple[UUID, UUID], Inventory] = {}
    for warehouse_id, product_id in lock_keys:
        if warehouse_id == dest.id:
            locked[(warehouse_id, product_id)] = _get_or_create_locked_inventory(
                db,
                product_id=product_id,
                warehouse_id=warehouse_id,
            )
        else:
            inv = _lock_inventory(
                db,
                product_id=product_id,
                warehouse_id=warehouse_id,
            )
            if inv is not None:
                locked[(warehouse_id, product_id)] = inv

    line_alert_outcomes: list[tuple] = []
    for product, qty in resolved:
        source_inv = locked.get((source.id, product.id))
        available = (
            hold_service.available_qty(source_inv)
            if source_inv is not None
            else Decimal("0")
        )
        if source_inv is None or available < qty:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Insufficient stock for {product.sku} at "
                    f"{source.warehouse_code}. "
                    + _insufficient_stock_detail(available=available, requested=qty)
                ),
            )
        hold_service.assert_available_for_reduction(
            source_inv, qty, action="transfer stock from"
        )

        before_src = source_inv.current_stock
        after_src = before_src - qty
        source_inv.current_stock = after_src
        db.add(source_inv)

        dest_inv = locked[(dest.id, product.id)]
        before_dest = dest_inv.current_stock
        after_dest = before_dest + qty
        dest_inv.current_stock = after_dest
        db.add(dest_inv)

        db.add(
            StockTransferItem(
                transfer_id=transfer.id,
                product_id=product.id,
                quantity=qty,
            )
        )

        # Two history legs for one physical move (same ref + transfer_id).
        _write_transaction(
            db,
            product_id=product.id,
            warehouse_id=source.id,
            transaction_type=InventoryTransactionType.TRANSFER,
            before=before_src,
            after=after_src,
            delta=-qty,
            reference_number=ref,
            performed_by_id=current.id,
            reason=payload.reason,
            transfer_id=transfer.id,
            transfer_direction=TransferDirection.OUT,
        )
        _write_transaction(
            db,
            product_id=product.id,
            warehouse_id=dest.id,
            transaction_type=InventoryTransactionType.TRANSFER,
            before=before_dest,
            after=after_dest,
            delta=qty,
            reference_number=ref,
            performed_by_id=current.id,
            reason=payload.reason,
            transfer_id=transfer.id,
            transfer_direction=TransferDirection.IN,
        )

        from app.models.constants import AlertSyncResult
        from app.services.stock_alert_service import sync_alert_for_inventory

        avail_src = hold_service.available_qty(source_inv)
        avail_dest = hold_service.available_qty(dest_inv)
        src_result, src_alert = sync_alert_for_inventory(
            db, product, source, avail_src
        )
        dest_result, dest_alert = sync_alert_for_inventory(
            db, product, dest, avail_dest
        )
        line_alert_outcomes.append(
            (
                product,
                source,
                dest,
                avail_src,
                avail_dest,
                src_result,
                src_alert,
                dest_result,
                dest_alert,
            )
        )

    from app.realtime.socket import emit_notifications_after_commit
    from app.services import notification_service

    created = notification_service.notify_stock_transfer(
        db,
        source=source,
        destination=dest,
        reference_number=ref,
        transfer_id=transfer.id,
        lines=resolved,
        reason=payload.reason,
    )
    updated: list = []
    for (
        product,
        src_wh,
        dest_wh,
        after_src,
        after_dest,
        src_result,
        src_alert,
        dest_result,
        dest_alert,
    ) in line_alert_outcomes:
        src_rows = notification_service.apply_low_stock_alert_sync(
            db,
            sync_result=src_result,
            alert=src_alert,
            product=product,
            warehouse=src_wh,
            current_stock=after_src,
            reference_number=ref,
        )
        dest_rows = notification_service.apply_low_stock_alert_sync(
            db,
            sync_result=dest_result,
            alert=dest_alert,
            product=product,
            warehouse=dest_wh,
            current_stock=after_dest,
            reference_number=ref,
        )
        if src_result == AlertSyncResult.CREATED:
            created.extend(src_rows)
        else:
            updated.extend(src_rows)
        if dest_result == AlertSyncResult.CREATED:
            created.extend(dest_rows)
        else:
            updated.extend(dest_rows)

    db.flush()
    loaded = db.scalar(
        select(StockTransfer)
        .where(StockTransfer.id == transfer.id)
        .options(
            joinedload(StockTransfer.source_warehouse),
            joinedload(StockTransfer.destination_warehouse),
            joinedload(StockTransfer.transferred_by),
            selectinload(StockTransfer.items).joinedload(StockTransferItem.product),
        )
    )
    assert loaded is not None
    response = _to_transfer_response(loaded)
    finalize_idempotency(
        db,
        idempotency,
        status_code=201,
        response_body=response.model_dump(mode="json"),
    )
    db.commit()
    from app.core.cache import invalidate_after_stock_change

    invalidate_after_stock_change(source.id, dest.id)
    emit_notifications_after_commit(created)
    emit_notifications_after_commit(updated, event="notification_updated")
    return response


def get_transfer(
    db: Session,
    current: CurrentUser,
    transfer_id: UUID,
) -> StockTransferResponse:
    transfer = db.scalar(
        select(StockTransfer)
        .where(StockTransfer.id == transfer_id)
        .options(
            joinedload(StockTransfer.source_warehouse),
            joinedload(StockTransfer.destination_warehouse),
            joinedload(StockTransfer.transferred_by),
            selectinload(StockTransfer.items).joinedload(StockTransferItem.product),
        )
    )
    if transfer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Stock transfer not found.",
        )
    if not current.is_admin:
        own_id = _require_assigned_warehouse(current)
        if (
            transfer.source_warehouse_id != own_id
            and transfer.destination_warehouse_id != own_id
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Stock transfer not found.",
            )
    return _to_transfer_response(transfer)


def list_transfers(
    db: Session,
    current: CurrentUser,
    *,
    q: str | None = None,
    source_warehouse_code: str | None = None,
    destination_warehouse_code: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    page: int = 1,
    page_size: int = 20,
) -> StockTransferListResponse:
    filters = []
    if not current.is_admin:
        own_id = _require_assigned_warehouse(current)
        filters.append(
            or_(
                StockTransfer.source_warehouse_id == own_id,
                StockTransfer.destination_warehouse_id == own_id,
            )
        )

    if q:
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                StockTransfer.reference_number.ilike(pattern),
                StockTransfer.reason.ilike(pattern),
            )
        )
    if source_warehouse_code:
        src = _get_warehouse_by_code(db, source_warehouse_code)
        if not current.is_admin and src.id != current.warehouse_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You can only filter transfers for your assigned warehouse.",
            )
        filters.append(StockTransfer.source_warehouse_id == src.id)
    if destination_warehouse_code:
        dst = _get_warehouse_by_code(db, destination_warehouse_code)
        filters.append(StockTransfer.destination_warehouse_id == dst.id)
    if date_from is not None:
        filters.append(StockTransfer.created_at >= date_from)
    if date_to is not None:
        filters.append(StockTransfer.created_at <= date_to)

    count_stmt = select(func.count()).select_from(StockTransfer)
    if filters:
        count_stmt = count_stmt.where(*filters)
    total = db.scalar(count_stmt) or 0

    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    offset = (page - 1) * page_size

    stmt = (
        select(StockTransfer)
        .options(
            joinedload(StockTransfer.source_warehouse),
            joinedload(StockTransfer.destination_warehouse),
            joinedload(StockTransfer.transferred_by),
            selectinload(StockTransfer.items),
        )
        .order_by(StockTransfer.created_at.desc())
        .offset(offset)
        .limit(page_size)
    )
    if filters:
        stmt = stmt.where(*filters)

    rows = db.scalars(stmt).unique().all()
    items = [
        StockTransferListItem(
            id=row.id,
            reference_number=row.reference_number,
            source_warehouse_code=row.source_warehouse.warehouse_code,
            destination_warehouse_code=row.destination_warehouse.warehouse_code,
            reason=row.reason,
            transferred_by_name=row.transferred_by.name,
            items_count=len(row.items),
            created_at=row.created_at,
        )
        for row in rows
    ]
    return StockTransferListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )
