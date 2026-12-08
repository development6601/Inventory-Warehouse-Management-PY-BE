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
    """Customer order lifecycle (business status)."""

    PENDING_PAYMENT = "PENDING_PAYMENT"
    PAID = "PAID"
    CANCELLED = "CANCELLED"
    REFUNDED = "REFUNDED"
    FULFILLED = "FULFILLED"

    ALL: tuple[str, ...] = (
        PENDING_PAYMENT,
        PAID,
        CANCELLED,
        REFUNDED,
        FULFILLED,
    )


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

    ALL: tuple[str, ...] = (
        STOCK_IN,
        STOCK_OUT,
        STOCK_ADJUST,
        STOCK_TRANSFER,
        LOW_STOCK,
    )

    # Permission name suffix after notification.receive.
    RECEIVE_PERMISSION: dict[str, str] = {
        STOCK_IN: "notification.receive.stock_in",
        STOCK_OUT: "notification.receive.stock_out",
        STOCK_ADJUST: "notification.receive.stock_adjust",
        STOCK_TRANSFER: "notification.receive.stock_transfer",
        LOW_STOCK: "notification.receive.low_stock",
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
