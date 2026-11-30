# Inventory & Warehouse Management API

FastAPI backend for multi-warehouse inventory: users/roles, warehouses, products, stock movements, alerts, and reports.

## Stack

- Python 3.13, FastAPI, Pydantic
- PostgreSQL, SQLAlchemy 2, Alembic
- JWT access/refresh tokens, Argon2 password hashing

## Current status

### Module 1 — Auth & User Management
- Register (always STAFF), login, refresh, logout, change/forgot/reset password, `GET`/`PATCH /auth/me`
- Admin create Manager/Staff with warehouse; list/get/update/activate users
- Roles: `ADMIN` / `MANAGER` / `STAFF` with seed RBAC permissions
- One user → at most one warehouse

### Module 2 — Product Management
- Categories: CRUD + activate/deactivate
- Units: fixed in code (`G`, `KG`, `L`, `UNIT`) via `GET /units` (no units table)
- Products: create/update/status/delete, images (URL-only), by-SKU lookup
- Products are **global catalog** (PDF Way B); SKU unique company-wide
- Catalog write/delete = Admin; Manager/Staff can list/view

### Module 3 — Warehouse Management
- Create/list/get/update/status warehouses (auto `W{n}` codes)
- Assign/unassign users; managers listed on warehouse detail
- Unique warehouse code and name
- Warehouse-wise inventory: `GET /api/v1/warehouses/{id}/inventories`

### Module 4 — Inventory Management
- Live stock in `inventories.current_stock` (per product × warehouse)
- Stock-in, stock-out, adjustment (signed delta + required reason), multi-product transfer
- Negative stock blocked with clear “currently available stock” messages
- Atomic updates with row locks; auto `reference_number`

### Module 5 — Inventory Transaction History
- Every stock change writes `inventory_transactions` (before/after/delta, who, when, ref)
- Types: `IN`, `OUT`, `ADJUSTMENT`, `TRANSFER` (transfer legs use direction OUT/IN)
- List/filter/search/paginate history

Live docs: https://inventory-warehouse-api.onrender.com/docs

Local test UI (`frontend/`, gitignored): Inventory, Transfers, History pages.

## Permissions matrix

Seed source: `app/db/seed_data.py`. **Y** = has permission · **—** = no.

| Permission | Admin | Manager | Staff |
|------------|:-----:|:-------:|:-----:|
| user.create | Y | — | — |
| user.list | Y | — | — |
| user.view | Y | Y | Y |
| user.update | Y | — | — |
| user.activate | Y | — | — |
| user.assign_warehouse | Y | Y | — |
| warehouse.create | Y | — | — |
| warehouse.list | Y | Y | Y |
| warehouse.view | Y | Y | Y |
| warehouse.update | Y | — | — |
| warehouse.status | Y | — | — |
| warehouse.list_users | Y | Y | — |
| category.create | Y | — | — |
| category.list | Y | Y | Y |
| category.view | Y | Y | Y |
| category.update | Y | — | — |
| category.status | Y | — | — |
| product.create | Y | — | — |
| product.list | Y | Y | Y |
| product.view | Y | Y | Y |
| product.update | Y | — | — |
| product.status | Y | — | — |
| product.delete | Y | — | — |
| unit.list | Y | Y | Y |
| inventory.list | Y | Y | Y |
| inventory.view | Y | Y | Y |
| inventory.stock_in | Y | Y | — |
| inventory.stock_out | Y | Y | — |
| inventory.adjust | Y | Y | — |
| inventory.transfer | Y | Y | — |
| transaction.list | Y | Y | Y |
| transaction.view | Y | Y | Y |

**Notes:** Manager/Staff are limited to their assigned warehouse for stock and history. Admin can act on all warehouses. Staff cannot stock-in/out/adjust/transfer.

## Project structure

```text
app/
  api/v1/          # HTTP routes
  core/            # config, security, deps
  database/        # engine + session
  db/seed_data.py  # RBAC + sample catalog
  models/          # SQLAlchemy tables
  schemas/         # request/response validation
  services/        # business logic
  scripts/seed.py  # seed RBAC + sample data
alembic/           # migrations
frontend/          # local test UI only (gitignored)
```

## Setup

```powershell
py -3.13 -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Copy `.env.example` to `.env` and set `DATABASE_URL` + `SECRET_KEY`.

Token defaults (also set these on Render Dashboard for the live service):

- `ACCESS_TOKEN_EXPIRE_MINUTES=1440` (24 hours)
- `REFRESH_TOKEN_EXPIRE_DAYS=180` (6 months)

This project currently uses the **shared Render Postgres** from local `.env` as well, so migrate/seed updates the same DB seniors test. Be careful with deletes.

```powershell
alembic upgrade head
python -m app.scripts.seed
uvicorn app.main:app --reload
```

- Swagger: http://127.0.0.1:8000/docs  
- Health: http://127.0.0.1:8000/health  

Admin bootstrap: use existing `admin@test.com` account (or create Admin manually in DB).

## Auth notes for clients

- Access token: use on every protected API (`Authorization: Bearer …`).
- Refresh token: optional; call `POST /api/v1/auth/refresh` to get a new access token after 24h without logging in again.
- After Admin **assigns** a user to a warehouse or changes role, call `GET /api/v1/auth/me` (or login/refresh again). The server always loads warehouse from the database; the JWT snapshot can be outdated for UI display.

## Password rules

Min 8 characters, with uppercase, lowercase, number, and special character. Change-password requires the new password to differ from the current one.
