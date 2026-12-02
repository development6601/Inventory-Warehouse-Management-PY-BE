from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1 import api_router
from app.core.config import settings
from app.core.rate_limit import limiter
from app.database.connection import engine

_RESET_PAGE = Path(__file__).resolve().parent / "static" / "reset_password.html"

app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    debug=settings.debug,
    description="Inventory & Warehouse Management API.",
    openapi_tags=[
        {
            "name": "Auth",
            "description": "Login, tokens, and password flows.",
        },
        {
            "name": "Users",
            "description": "Own profile (/users/me) and Admin user management.",
        },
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


@app.get(
    "/reset-password",
    tags=["Auth"],
    summary="Password reset page (email link target)",
    include_in_schema=True,
)
def reset_password_page():
    """Browser page opened from the forgot-password email link (backend-only; no separate frontend required)."""
    if not _RESET_PAGE.is_file():
        raise HTTPException(status_code=404, detail="Reset page is not available.")
    return FileResponse(_RESET_PAGE, media_type="text/html; charset=utf-8")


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
