"""RBAC catalog + Module 2 sample catalog used by the seed script.

ADMIN receives every permission listed here (and should receive
every new permission added in later modules).
"""

from app.models.constants import RoleCode, RoleName, UnitCode

ROLES: list[dict[str, str]] = [
    {
        "code": RoleCode.ADMIN,
        "name": RoleName.ADMIN,
        "description": "Full system access; Admin accounts are created by system.",
    },
    {
        "code": RoleCode.MANAGER,
        "name": RoleName.MANAGER,
        "description": "Warehouse manager; assigned to one warehouse",
    },
    {
        "code": RoleCode.STAFF,
        "name": RoleName.STAFF,
        "description": "Warehouse staff; assigned to one warehouse",
    },
    {
        "code": RoleCode.CUSTOMER,
        "name": RoleName.CUSTOMER,
        "description": "Shopper; no warehouse assignment; store/cart/order own only",
    },
]

PERMISSIONS: list[dict[str, str]] = [
    {
        "name": "user.create",
        "module": "user",
        "action": "create",
        "description": "Create Manager or Staff users",
    },
    {
        "name": "user.list",
        "module": "user",
        "action": "list",
        "description": "List users",
    },
    {
        "name": "user.view",
        "module": "user",
        "action": "view",
        "description": "View user details",
    },
    {
        "name": "user.update",
        "module": "user",
        "action": "update",
        "description": "Update user fields (admin)",
    },
    {
        "name": "user.activate",
        "module": "user",
        "action": "activate",
        "description": "Activate or deactivate users",
    },
    {
        "name": "user.set_password",
        "module": "user",
        "action": "set_password",
        "description": "Admin set password for non-Admin accounts (support reset)",
    },
    {
        "name": "warehouse.create",
        "module": "warehouse",
        "action": "create",
        "description": "Create warehouse",
    },
    {
        "name": "warehouse.list",
        "module": "warehouse",
        "action": "list",
        "description": "List warehouses",
    },
    {
        "name": "warehouse.view",
        "module": "warehouse",
        "action": "view",
        "description": "View warehouse details including managers",
    },
    {
        "name": "warehouse.update",
        "module": "warehouse",
        "action": "update",
        "description": "Update warehouse name or location",
    },
    {
        "name": "warehouse.status",
        "module": "warehouse",
        "action": "status",
        "description": "Activate or deactivate warehouse",
    },
    {
        "name": "warehouse.list_users",
        "module": "warehouse",
        "action": "list_users",
        "description": "List users assigned to a warehouse",
    },
    {
        "name": "category.create",
        "module": "category",
        "action": "create",
        "description": "Create product category",
    },
    {
        "name": "category.list",
        "module": "category",
        "action": "list",
        "description": "List product categories",
    },
    {
        "name": "category.view",
        "module": "category",
        "action": "view",
        "description": "View product category details",
    },
    {
        "name": "category.update",
        "module": "category",
        "action": "update",
        "description": "Update product category",
    },
    {
        "name": "category.status",
        "module": "category",
        "action": "status",
        "description": "Activate or deactivate product category",
    },
    {
        "name": "product.create",
        "module": "product",
        "action": "create",
        "description": "Create product",
    },
    {
        "name": "product.list",
        "module": "product",
        "action": "list",
        "description": "List products",
    },
    {
        "name": "product.view",
        "module": "product",
        "action": "view",
        "description": "View product details",
    },
    {
        "name": "product.update",
        "module": "product",
        "action": "update",
        "description": "Update product and manage images",
    },
    {
        "name": "product.status",
        "module": "product",
        "action": "status",
        "description": "Activate or deactivate product",
    },
    {
        "name": "product.delete",
        "module": "product",
        "action": "delete",
        "description": "Hard-delete product when it has no stock or history",
    },
    {
        "name": "unit.list",
        "module": "unit",
        "action": "list",
        "description": "List fixed units of measure",
    },
    {
        "name": "inventory.list",
        "module": "inventory",
        "action": "list",
        "description": "List warehouse stock",
    },
    {
        "name": "inventory.view",
        "module": "inventory",
        "action": "view",
        "description": "View one inventory row",
    },
    {
        "name": "inventory.stock_in",
        "module": "inventory",
        "action": "stock_in",
        "description": "Increase stock (stock-in)",
    },
    {
        "name": "inventory.stock_out",
        "module": "inventory",
        "action": "stock_out",
        "description": "Decrease stock (stock-out)",
    },
    {
        "name": "inventory.adjust",
        "module": "inventory",
        "action": "adjust",
        "description": "Adjust stock with signed delta and required reason",
    },
    {
        "name": "inventory.transfer",
        "module": "inventory",
        "action": "transfer",
        "description": "Transfer stock between warehouses",
    },
    {
        "name": "transaction.list",
        "module": "transaction",
        "action": "list",
        "description": "List inventory transactions",
    },
    {
        "name": "transaction.view",
        "module": "transaction",
        "action": "view",
        "description": "View one inventory transaction",
    },
    {
        "name": "alert.list",
        "module": "alert",
        "action": "list",
        "description": "Legacy low-stock alert list (REST inbox removed; kept for catalog)",
    },
    {
        "name": "alert.view",
        "module": "alert",
        "action": "view",
        "description": "Legacy low-stock alert view (REST inbox removed; kept for catalog)",
    },
    {
        "name": "notification.list",
        "module": "notification",
        "action": "list",
        "description": "List and mark own notifications",
    },
    {
        "name": "notification.receive.stock_in",
        "module": "notification",
        "action": "receive_stock_in",
        "description": "Receive stock-in notifications",
    },
    {
        "name": "notification.receive.stock_out",
        "module": "notification",
        "action": "receive_stock_out",
        "description": "Receive stock-out notifications",
    },
    {
        "name": "notification.receive.stock_adjust",
        "module": "notification",
        "action": "receive_stock_adjust",
        "description": "Receive stock-adjustment notifications",
    },
    {
        "name": "notification.receive.stock_transfer",
        "module": "notification",
        "action": "receive_stock_transfer",
        "description": "Receive stock-transfer notifications",
    },
    {
        "name": "notification.receive.low_stock",
        "module": "notification",
        "action": "receive_low_stock",
        "description": "Receive low-stock notifications",
    },
    {
        "name": "notification.receive.order_status",
        "module": "notification",
        "action": "receive_order_status",
        "description": "Receive own order status change notifications (customers)",
    },
    {
        "name": "notification.receive.order_new",
        "module": "notification",
        "action": "receive_order_new",
        "description": "Receive new paid-order alerts for own warehouse",
    },
    {
        "name": "notification.receive.support_chat_new",
        "module": "notification",
        "action": "receive_support_chat_new",
        "description": "Receive support waiting alerts for own warehouse (Admin: any)",
    },
    {
        "name": "notification.receive.support_message",
        "module": "notification",
        "action": "receive_support_message",
        "description": "Receive support reply notifications for own chats (customers)",
    },
    {
        "name": "support.chat.own",
        "module": "support",
        "action": "chat_own",
        "description": "Open and message own customer↔warehouse support chats",
    },
    {
        "name": "support.chat.warehouse",
        "module": "support",
        "action": "chat_warehouse",
        "description": "List and reply to support chats for own warehouse (Admin: any)",
    },
    {
        "name": "report.summary",
        "module": "report",
        "action": "summary",
        "description": "Dashboard totals report",
    },
    {
        "name": "report.valuation",
        "module": "report",
        "action": "valuation",
        "description": "Current stock valuation report",
    },
    {
        "name": "report.low_stock",
        "module": "report",
        "action": "low_stock",
        "description": "Low-stock product report",
    },
    {
        "name": "report.warehouse_stock",
        "module": "report",
        "action": "warehouse_stock",
        "description": "Warehouse-wise stock report",
    },
    {
        "name": "report.movements",
        "module": "report",
        "action": "movements",
        "description": "Stock movement report with date filters",
    },
    {
        "name": "report.monthly_sales",
        "module": "report",
        "action": "monthly_sales",
        "description": "Monthly company-wide sales snapshot report (Admin)",
    },
    {
        "name": "permission.manage",
        "module": "permission",
        "action": "manage",
        "description": "List catalog and assign/remove permissions on roles",
    },
    # Stripe / customer shopping (Admin gets all; CUSTOMER map below;
    # Manager/Staff get customer.* only when Admin assigns them).
    {
        "name": "customer.create",
        "module": "customer",
        "action": "create",
        "description": "Create customer accounts",
    },
    {
        "name": "customer.list",
        "module": "customer",
        "action": "list",
        "description": "List customers",
    },
    {
        "name": "customer.view",
        "module": "customer",
        "action": "view",
        "description": "View customer details",
    },
    {
        "name": "customer.update",
        "module": "customer",
        "action": "update",
        "description": "Update customer profile fields",
    },
    {
        "name": "customer.activate",
        "module": "customer",
        "action": "activate",
        "description": "Activate or deactivate customers",
    },
    {
        "name": "store.catalog.view",
        "module": "store",
        "action": "catalog_view",
        "description": "Browse warehouse-scoped store catalog",
    },
    {
        "name": "cart.manage",
        "module": "cart",
        "action": "manage",
        "description": "Manage own shopping cart",
    },
    {
        "name": "order.create",
        "module": "order",
        "action": "create",
        "description": "Create order from own cart",
    },
    {
        "name": "order.view_own",
        "module": "order",
        "action": "view_own",
        "description": "View own orders",
    },
    {
        "name": "order.cancel_own",
        "module": "order",
        "action": "cancel_own",
        "description": "Cancel own unpaid orders",
    },
    {
        "name": "order.list_all",
        "module": "order",
        "action": "list_all",
        "description": "List all customer orders",
    },
    {
        "name": "order.view_any",
        "module": "order",
        "action": "view_any",
        "description": "View any customer order (warehouse-scoped for Manager/Staff)",
    },
    {
        "name": "order.prepare",
        "module": "order",
        "action": "prepare",
        "description": "Mark paid order as PREPARING (own warehouse)",
    },
    {
        "name": "order.dispatch",
        "module": "order",
        "action": "dispatch",
        "description": "Mark preparing order as OUT_FOR_DELIVERY (own warehouse)",
    },
    {
        "name": "order.deliver",
        "module": "order",
        "action": "deliver",
        "description": "Mark out-for-delivery order as DELIVERED (own warehouse)",
    },
    {
        "name": "payment.view_own",
        "module": "payment",
        "action": "view_own",
        "description": "View own payments",
    },
    {
        "name": "payment.view_any",
        "module": "payment",
        "action": "view_any",
        "description": "View any payment",
    },
    {
        "name": "payment.refund",
        "module": "payment",
        "action": "refund",
        "description": "Refund a succeeded payment",
    },
]

# Role code -> permission names
ROLE_PERMISSION_MAP: dict[str, list[str]] = {
    RoleCode.ADMIN: [p["name"] for p in PERMISSIONS],
    RoleCode.MANAGER: [
        "user.view",
        "warehouse.list",
        "warehouse.view",
        "warehouse.list_users",
        "category.create",
        "category.list",
        "category.view",
        "category.update",
        "product.create",
        "product.list",
        "product.view",
        "product.update",
        "product.status",
        "unit.list",
        "inventory.list",
        "inventory.view",
        "inventory.stock_in",
        "inventory.stock_out",
        "inventory.adjust",
        "inventory.transfer",
        "transaction.list",
        "transaction.view",
        "alert.list",
        "alert.view",
        # Inbox + LOW_STOCK only (STOCK_* receive stays Admin-only until Admin grants).
        "notification.list",
        "notification.receive.low_stock",
        "notification.receive.order_new",
        "notification.receive.support_chat_new",
        # Warehouse-scoped order fulfilment (own warehouse only in services).
        "order.list_all",
        "order.view_any",
        "order.prepare",
        "order.dispatch",
        "order.deliver",
        "support.chat.warehouse",
    ],
    RoleCode.STAFF: [
        "user.view",
        # No warehouse.list: Staff learns their warehouse from /users/me
        # and may open detail via warehouse.view (own warehouse only).
        "warehouse.view",
        "category.list",
        "category.view",
        "product.list",
        "product.view",
        "unit.list",
        "inventory.list",
        "inventory.view",
        "transaction.list",
        "transaction.view",
        # Inbox for new paid orders at their warehouse.
        "notification.list",
        "notification.receive.order_new",
        "notification.receive.support_chat_new",
        # Warehouse-scoped order fulfilment (own warehouse only in services).
        "order.list_all",
        "order.view_any",
        "order.prepare",
        "order.dispatch",
        "order.deliver",
        "support.chat.warehouse",
    ],
    RoleCode.CUSTOMER: [
        "store.catalog.view",
        "cart.manage",
        "order.create",
        "order.view_own",
        "order.cancel_own",
        "payment.view_own",
        "notification.list",
        "notification.receive.order_status",
        "notification.receive.support_message",
        "support.chat.own",
    ],
}

# Sample catalog for DB verification / Swagger prep (idempotent by name/sku)
SAMPLE_CATEGORIES: list[dict[str, str]] = [
    {
        "name": "Grains",
        "description": "Rice, wheat, and other grain products",
    },
    {
        "name": "Oils",
        "description": "Cooking oils and liquid fats",
    },
    {
        "name": "Packaged Goods",
        "description": "Counted packaged items",
    },
]

# Placeholder image URLs (external only — not stored on our servers)
_SAMPLE_IMAGE = "https://placehold.co/600x400.png"

SAMPLE_PRODUCTS: list[dict] = [
    {
        "sku": "RICE-1KG",
        "name": "Basmati Rice 1kg",
        "description": "Sample grain product",
        "category_name": "Grains",
        "unit_code": UnitCode.KG,
        "minimum_stock_threshold": "10.000",
        "price": "120.00",
        "image_urls": [_SAMPLE_IMAGE],
    },
    {
        "sku": "OIL-1L",
        "name": "Sunflower Oil 1L",
        "description": "Sample liquid product",
        "category_name": "Oils",
        "unit_code": UnitCode.L,
        "minimum_stock_threshold": "5.000",
        "price": "180.00",
        "image_urls": [_SAMPLE_IMAGE, f"{_SAMPLE_IMAGE}?text=oil-2"],
    },
    {
        "sku": "SOAP-100",
        "name": "Hand Soap Bar",
        "description": "Sample counted product",
        "category_name": "Packaged Goods",
        "unit_code": UnitCode.UNIT,
        "minimum_stock_threshold": "20.000",
        "price": "35.00",
        "image_urls": [_SAMPLE_IMAGE],
    },
]
