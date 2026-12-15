class RoleCode:
    ADMIN = "ADMIN"
    MANAGER = "MANAGER"
    STAFF = "STAFF"
    CUSTOMER = "CUSTOMER"


class RoleName:
    ADMIN = "Admin"
    MANAGER = "Manager"
    STAFF = "Staff"
    CUSTOMER = "Customer"


class OrderStatus:
    """Customer order lifecycle (business status).

    Happy path after checkout:
    PENDING_PAYMENT → PAID → PREPARING → OUT_FOR_DELIVERY → DELIVERED
    """

    PENDING_PAYMENT = "PENDING_PAYMENT"
    PAID = "PAID"
    PREPARING = "PREPARING"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"
    REFUNDED = "REFUNDED"

    ALL: tuple[str, ...] = (
        PENDING_PAYMENT,
        PAID,
        PREPARING,
        OUT_FOR_DELIVERY,
        DELIVERED,
        CANCELLED,
        REFUNDED,
    )

    # After money succeeds — stock OUT may run / already ran.
    POST_PAYMENT: tuple[str, ...] = (
        PAID,
        PREPARING,
        OUT_FOR_DELIVERY,
        DELIVERED,
    )

    # Warehouse staff may only move forward one step at a time.
    WAREHOUSE_TRANSITIONS: dict[str, str] = {
        PAID: PREPARING,
        PREPARING: OUT_FOR_DELIVERY,
        OUT_FOR_DELIVERY: DELIVERED,
    }


class PaymentStatus:
    """Stripe payment attempt lifecycle (money status)."""

    PENDING = "PENDING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    REFUNDED = "REFUNDED"

    ALL: tuple[str, ...] = (
        PENDING,
        SUCCEEDED,
        FAILED,
        CANCELLED,
        REFUNDED,
    )


class RefundStatus:
    PENDING = "PENDING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"

    ALL: tuple[str, ...] = (PENDING, SUCCEEDED, FAILED)


class PaymentProvider:
    STRIPE = "stripe"


class HoldStatus:
    """Order-level and order_hold_lines status."""

    NONE = "NONE"
    ACTIVE = "ACTIVE"
    RELEASED = "RELEASED"
    CONSUMED = "CONSUMED"

    ALL: tuple[str, ...] = (NONE, ACTIVE, RELEASED, CONSUMED)


class PaymentRefundNeedStatus:
    """Application refund requirement separate from Payment.status."""

    NONE = "NONE"
    PENDING = "PENDING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"

    ALL: tuple[str, ...] = (NONE, PENDING, SUCCEEDED, FAILED)


class InventoryTransactionType:
    """Module 5 transaction types (PDF)."""

    IN = "IN"
    OUT = "OUT"
    ADJUSTMENT = "ADJUSTMENT"
    TRANSFER = "TRANSFER"

    ALL: tuple[str, ...] = (IN, OUT, ADJUSTMENT, TRANSFER)


class TransferDirection:
    """Direction of a TRANSFER leg relative to warehouse_id on the row."""

    OUT = "OUT"
    IN = "IN"

    ALL: tuple[str, ...] = (OUT, IN)


class AlertStatus:
    """Module 6 low-stock alert lifecycle."""

    ACTIVE = "ACTIVE"
    RESOLVED = "RESOLVED"

    ALL: tuple[str, ...] = (ACTIVE, RESOLVED)


class AlertSyncResult:
    """Outcome of sync_alert_for_inventory (drives LOW_STOCK notifications)."""

    CREATED = "created"
    REFRESHED = "refreshed"
    RESOLVED = "resolved"
    NOOP = "noop"


class NotificationEventType:
    """Inbox event types for notifications."""

    STOCK_IN = "STOCK_IN"
    STOCK_OUT = "STOCK_OUT"
    STOCK_ADJUST = "STOCK_ADJUST"
    STOCK_TRANSFER = "STOCK_TRANSFER"
    LOW_STOCK = "LOW_STOCK"
    # Daily scheduled summary for Admins (F2 digest job).
    LOW_STOCK_DIGEST = "LOW_STOCK_DIGEST"
    # Customer: own order moved (PAID / PREPARING / OUT_FOR_DELIVERY / DELIVERED / …).
    ORDER_STATUS = "ORDER_STATUS"
    # Warehouse staff: paid order ready to prepare.
    ORDER_NEW = "ORDER_NEW"
    # Warehouse staff: customer support message waiting for a reply (one open row per chat).
    SUPPORT_CHAT_NEW = "SUPPORT_CHAT_NEW"
    # Customer: staff/manager/admin replied in their support thread.
    SUPPORT_MESSAGE = "SUPPORT_MESSAGE"

    ALL: tuple[str, ...] = (
        STOCK_IN,
        STOCK_OUT,
        STOCK_ADJUST,
        STOCK_TRANSFER,
        LOW_STOCK,
        LOW_STOCK_DIGEST,
        ORDER_STATUS,
        ORDER_NEW,
        SUPPORT_CHAT_NEW,
        SUPPORT_MESSAGE,
    )

    # Permission name suffix after notification.receive.
    RECEIVE_PERMISSION: dict[str, str] = {
        STOCK_IN: "notification.receive.stock_in",
        STOCK_OUT: "notification.receive.stock_out",
        STOCK_ADJUST: "notification.receive.stock_adjust",
        STOCK_TRANSFER: "notification.receive.stock_transfer",
        LOW_STOCK: "notification.receive.low_stock",
        LOW_STOCK_DIGEST: "notification.receive.low_stock",
        ORDER_STATUS: "notification.receive.order_status",
        ORDER_NEW: "notification.receive.order_new",
        SUPPORT_CHAT_NEW: "notification.receive.support_chat_new",
        SUPPORT_MESSAGE: "notification.receive.support_message",
    }


class UnitCode:
    """Fixed product units — source of truth in code (not a DB table)."""

    G = "G"
    KG = "KG"
    L = "L"
    UNIT = "UNIT"

    ALL: tuple[str, ...] = (G, KG, L, UNIT)

    NAMES: dict[str, str] = {
        G: "Gram",
        KG: "Kilogram",
        L: "Liter",
        UNIT: "Number",
    }

    LABELS: dict[str, str] = {
        G: "Gram (g)",
        KG: "Kilogram (kg)",
        L: "Liter (L)",
        UNIT: "Number (unit)",
    }

    ABBREVIATIONS: dict[str, str] = {
        G: "g",
        KG: "kg",
        L: "L",
        UNIT: "unit",
    }

    @staticmethod
    def fractional_value_error(
        unit_code: str,
        value: object,
        *,
        field: str = "Quantity",
        sku: str | None = None,
    ) -> str | None:
        """Reject fractional values for UNIT products; allow decimals for G/KG/L.

        Returns an error message string, or None when the value is allowed.
        """
        from decimal import Decimal

        if value is None:
            return None
        code = str(unit_code).upper()
        if code != UnitCode.UNIT:
            return None
        try:
            qty = value if isinstance(value, Decimal) else Decimal(str(value))
        except Exception:
            return f"{field} must be a whole number."
        if qty == qty.to_integral_value():
            return None
        suffix = f" for {sku}" if sku else ""
        return f"{field}{suffix} must be a whole number."
