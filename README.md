# Inventory & Warehouse Management API

FastAPI backend for multi-warehouse inventory: users/roles, warehouses, products, stock movements, low-stock alerts, and reports.

**Status: Modules 1–7 complete** (PDF project scope — FastAPI backend).

## Stack

- Python 3.13, FastAPI, Pydantic
- PostgreSQL, SQLAlchemy 2, Alembic
- JWT access/refresh tokens, Argon2 password hashing

## Modules (complete)

### Module 1 — Auth & User Management
- Register (always STAFF), login, refresh, logout, change/forgot/reset password, `GET`/`PATCH /auth/me`
- Admin create Manager/Staff with warehouse; list/get/update/activate users
- Roles: `ADMIN` / `MANAGER` / `STAFF` with seed RBAC permissions
- One user → at most one warehouse
- **Role permissions (stretch):** Admin can list the catalog and assign/remove permissions on roles (no permission-create; catalog is seed-owned)
- **Forgot-password:** always returns `reset_token` in JSON when the account exists; optional SMTP email is best-effort when configured later

### Module 2 — Product Management
- Categories: CRUD + activate/deactivate
- Units: fixed in code (`G`, `KG`, `L`, `UNIT`) via `GET /units` (no units table)
- Products: create/update/status/delete, images (URL-only), by-SKU lookup
- Global catalog; company-wide unique SKU; Admin writes, Manager/Staff list/view

### Module 3 — Warehouse Management
- Create/list/get/update/status warehouses (auto `W{n}` codes)
- Assign/unassign users; managers on warehouse detail
- Warehouse-wise inventory: `GET /api/v1/warehouses/{id}/inventories`

### Module 4 — Inventory Management
- Live stock in `inventories.current_stock` (product × warehouse)
- Stock-in, stock-out, adjustment (signed delta + required reason), multi-product transfer
- Negative stock blocked; row locks; auto `reference_number`

### Module 5 — Inventory Transaction History
- Every stock change writes `inventory_transactions`
- Types: `IN`, `OUT`, `ADJUSTMENT`, `TRANSFER` (transfer legs OUT/IN)
- List/filter/search/paginate history

### Module 6 — Low Stock Alerts
- `stock_alerts` table; auto create / refresh / resolve on stock moves and minimum change
- Low when `current_stock <= minimum_stock_threshold` (same rule as `is_low_stock`)
- One ACTIVE alert per product × warehouse; inactive product/warehouse hidden
- `GET /api/v1/stock-alerts`, `GET /api/v1/stock-alerts/{id}` — Admin all; Manager own warehouse
- Staff: no alert inbox; warning via inventory `is_low_stock`
- In-app only (no alert email)

### Module 7 — Reports & Analytics
- On-demand Admin APIs (no report save table)
- `GET /api/v1/reports/summary`
- `GET /api/v1/reports/valuation` (excludes missing prices with message)
- `GET /api/v1/reports/low-stock`
- `GET /api/v1/reports/warehouse-stock`
- `GET /api/v1/reports/movements` (requires `date_from` / `date_to`)

Live docs: https://inventory-warehouse-api.onrender.com/docs  
(Redeploy Render after pulling latest code so new routes appear there.)

## Final database schema

Single-company. No `companies` table. Units are code constants. Reports are query APIs.

| Table | Module | Notes |
|-------|--------|--------|
| roles, permissions, role_permissions | 1 | RBAC |
| users | 1 | includes `token_version` |
| user_warehouses | 1 | one warehouse per user |
| refresh_tokens, password_reset_tokens | 1 | sessions / reset |
| audit_logs | 1 | present; unused by M6/M7 APIs |
| warehouses | 3 | code, name, location, active |
| categories, products, product_images | 2 | global catalog; URL images |
| inventories | 4 | `current_stock` |
| stock_transfers, stock_transfer_items | 4 | transfer documents |
| inventory_transactions | 5 | immutable history |
| **stock_alerts** | **6** | ACTIVE / RESOLVED |

Not created: `companies`, `units_of_measure`, `warehouse_product_thresholds`, report-save tables.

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
| alert.list | Y | Y | — |
| alert.view | Y | Y | — |
| report.summary | Y | — | — |
| report.valuation | Y | — | — |
| report.low_stock | Y | — | — |
| report.warehouse_stock | Y | — | — |
| report.movements | Y | — | — |
| permission.manage | Y | — | — |

**Notes:** Manager/Staff stock and history are warehouse-scoped. Staff cannot mutate stock. Staff have no alert inbox (use inventory low-stock flag). Reports are Admin-only. `permission.manage` gates role-permission admin APIs.

### Role permission APIs (Admin, `permission.manage`)

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/api/v1/permissions` | Full catalog; optional `?role_code=STAFF` or `?module=inventory` |
| `POST` | `/api/v1/roles/{role_code}/permissions` | Assign one or more: `{ "permissions": ["inventory.stock_in"] }` |
| `DELETE` | `/api/v1/roles/{role_code}/permissions` | Remove one or more (same body). Cannot remove `permission.manage` from ADMIN |

Seed remains additive: re-running seed re-adds map entries you removed. Permanent defaults → update `ROLE_PERMISSION_MAP` in `app/db/seed_data.py`.

### Forgot-password SMTP (optional, later)

Forgot-password **always** returns `reset_token` in JSON when the account exists (convenient for Swagger/API clients). If you later set `SMTP_HOST` + `SMTP_FROM`, the API also tries to email the token/link but still keeps `reset_token` in the response. Mail send failure does not block the API.

## Project structure

```text
app/
  api/v1/          # HTTP routes (incl. stock_alerts, reports)
  core/            # config, security, deps
  database/        # engine + session
  db/seed_data.py  # RBAC + sample catalog
  models/          # SQLAlchemy tables
  schemas/         # request/response validation
  services/        # business logic (alert sync + reports)
  scripts/seed.py  # seed RBAC + sample data + alert backfill
alembic/           # migrations (head includes stock_alerts)
```

## Setup

```powershell
py -3.13 -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Copy `.env.example` to `.env` and set `DATABASE_URL` + `SECRET_KEY`.

Token defaults (also on Render Dashboard):

- `ACCESS_TOKEN_EXPIRE_MINUTES=1440` (24 hours)
- `REFRESH_TOKEN_EXPIRE_DAYS=180` (6 months)
- Optional SMTP: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_USE_TLS`, `PASSWORD_RESET_BASE_URL` (see `.env.example`)

Shared Render Postgres is often used from local `.env` — migrate/seed updates that DB. Be careful with deletes.

```powershell
alembic upgrade head
python -m app.scripts.seed
uvicorn app.main:app --reload
```

- Swagger: http://127.0.0.1:8000/docs  
- Health: http://127.0.0.1:8000/health  

Admin: existing `admin@test.com` (or create Admin via `python -m app.scripts.createsuperuser`).

## Auth notes for clients

- Access token on every protected API (`Authorization: Bearer …`).
- Refresh via `POST /api/v1/auth/refresh` after access expires.
- After Admin assigns warehouse/role, call `GET /api/v1/auth/me` (or login again).

## Password rules

Min 8 characters, with uppercase, lowercase, number, and special character. Change-password requires a different new password.
