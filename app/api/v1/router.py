from fastapi import APIRouter

from app.api.v1 import (
    auth,
    categories,
    inventories,
    inventory_transactions,
    notifications,
    permissions,
    products,
    reports,
    roles,
    units,
    users,
    warehouses,
    warehouses_inventory,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(permissions.router)
api_router.include_router(roles.router)
api_router.include_router(warehouses.router)
api_router.include_router(warehouses_inventory.router)
api_router.include_router(units.router)
api_router.include_router(categories.router)
api_router.include_router(products.router)
api_router.include_router(inventories.router)
api_router.include_router(inventory_transactions.router)
api_router.include_router(notifications.router)
api_router.include_router(reports.router)
