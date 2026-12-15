import asyncio
from contextlib import asynccontextmanager

import socketio
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1 import api_router
from app.core.config import settings
from app.core.rate_limit import limiter
from app.database.connection import engine
from app.realtime.socket import bind_event_loop, sio

_ROOT = Path(__file__).resolve().parents[1]
_STATIC_DIR = _ROOT / "static"
_FRONTEND_DIR = _ROOT / "frontend"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Sync inventory routes run in a threadpool; they need this loop to emit Socket.IO.
    bind_event_loop(asyncio.get_running_loop())
    from app.services.scheduler_service import start_scheduler, stop_scheduler

    start_scheduler()
    try:
        yield
    finally:
        stop_scheduler()
        bind_event_loop(None)


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    debug=settings.debug,
    description="Inventory & Warehouse Management API.",
    lifespan=lifespan,
    openapi_tags=[
        {"name": "Auth", "description": "Login, tokens, and password flows."},
        {"name": "Users", "description": "Profile and admin user management."},
        {"name": "Products", "description": "Catalog products."},
        {"name": "Categories", "description": "Product categories."},
        {"name": "Units", "description": "Measurement units."},
        {"name": "Warehouses", "description": "Warehouse master data."},
        {"name": "Inventory", "description": "On-hand stock and transfers."},
        {"name": "Inventory Transactions", "description": "Stock movement history."},
        {"name": "Notifications", "description": "Realtime inbox (Socket.IO + REST catch-up)."},
        {"name": "Reports", "description": "Dashboard and stock reports."},
        {"name": "Role Permissions", "description": "Roles and permissions."},
        {"name": "Customers", "description": "Customer accounts."},
        {"name": "Store", "description": "Warehouse picker and sellable catalog."},
        {"name": "Cart", "description": "Customer shopping cart."},
        {"name": "Orders", "description": "Customer orders and Stripe Checkout."},
        {"name": "Payments", "description": "Payments and refunds."},
        {
            "name": "Support Chat",
            "description": "Warehouse-scoped customer ↔ staff support chat (REST + Socket.IO).",
        },
        {"name": "Webhooks", "description": "Stripe webhook receiver."},
        {"name": "Health", "description": "Health checks."},
        {"name": "General", "description": "API info."},
    ],
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# Allow browser clients on localhost / loopback (any port) during local API testing.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)

# Minimal Stripe redirect pages (also used if frontend is not mounted).
if _STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

# Local/customer UI (store, cart, orders). Open http://127.0.0.1:8000/ui/store.html
if _FRONTEND_DIR.is_dir():
    app.mount("/ui", StaticFiles(directory=str(_FRONTEND_DIR), html=True), name="frontend")


def _swagger_file_pickers(schema: dict) -> None:
    """Make multipart UploadFile fields show as Choose File in Swagger UI.

    FastAPI/Pydantic emit contentMediaType=application/octet-stream; Swagger UI
    needs type=string + format=binary for a file picker.
    """

    def fix_schema_node(node: object) -> None:
        if not isinstance(node, dict):
            return
        if node.get("contentMediaType") == "application/octet-stream":
            node.pop("contentMediaType", None)
            node["type"] = "string"
            node["format"] = "binary"
        items = node.get("items")
        if isinstance(items, dict):
            fix_schema_node(items)
        for key in ("anyOf", "oneOf", "allOf"):
            branch = node.get(key)
            if isinstance(branch, list):
                for child in branch:
                    fix_schema_node(child)
        props = node.get("properties")
        if isinstance(props, dict):
            for child in props.values():
                fix_schema_node(child)

    for component in (schema.get("components") or {}).get("schemas", {}).values():
        fix_schema_node(component)


def _swagger_required_ref_asterisks(schema: dict) -> None:
    """Swagger UI often skips the red * when a required property is a bare $ref.

    Wrap those properties as allOf[{$ref}] so required markers render.
    """

    for component in (schema.get("components") or {}).get("schemas", {}).values():
        if not isinstance(component, dict):
            continue
        required = set(component.get("required") or [])
        if not required:
            continue
        props = component.get("properties")
        if not isinstance(props, dict):
            continue
        for name in required:
            prop = props.get(name)
            if not isinstance(prop, dict) or "$ref" not in prop:
                continue
            wrapped: dict = {"allOf": [{"$ref": prop["$ref"]}]}
            if "title" in prop:
                wrapped["title"] = prop["title"]
            if "description" in prop:
                wrapped["description"] = prop["description"]
            props[name] = wrapped


def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
        tags=app.openapi_tags,
    )
    _swagger_file_pickers(schema)
    _swagger_required_ref_asterisks(schema)
    app.openapi_schema = schema
    return app.openapi_schema


app.openapi = custom_openapi


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    _request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    """Field messages for Swagger and clients. Never echo the submitted value."""
    from app.core.validation_messages import (
        public_validation_detail,
        public_validation_errors,
    )

    errors = public_validation_errors(exc.errors())
    return JSONResponse(
        status_code=422,
        content={"detail": public_validation_detail(errors), "errors": errors},
    )


@app.get("/", tags=["General"])
def root():
    return {
        "message": "Inventory & Warehouse Management API",
        "environment": settings.app_env,
        "status": "running",
    }


@app.get("/health", tags=["Health"])
def health_check():
    return {"status": "healthy"}


@app.get("/health/db", tags=["Health"])
def database_health_check():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))

        return {
            "status": "healthy",
            "database": "connected",
        }

    except SQLAlchemyError:
        raise HTTPException(
            status_code=503,
            detail="Database connection failed. Please try again later.",
        )


# ASGI entry for uvicorn when Socket.IO is required:
#   uvicorn app.main:socket_app --reload
# Tests keep using FastAPI `app` via TestClient.
socket_app = socketio.ASGIApp(sio, other_asgi_app=app)
