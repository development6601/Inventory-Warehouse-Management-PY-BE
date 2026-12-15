# Inventory & Warehouse Management API

FastAPI backend for multi-warehouse inventory: users/roles, warehouses, products, stock movements, low-stock alerts, reports, plus customer commerce (cart, orders, Stripe Checkout).

**Status:** Modules **1–7 complete**. Customer commerce (store / multi-warehouse carts / orders / Stripe Test + soft holds) **complete**. Warehouse fulfilment (`PAID → PREPARING → OUT_FOR_DELIVERY → DELIVERED`) **complete**. Customer↔warehouse support chat (REST + Socket.IO + UI) **complete**.

## Stack

- Python 3.13, FastAPI, Pydantic
- PostgreSQL, SQLAlchemy 2, Alembic
- JWT access/refresh tokens, Argon2 password hashing

## Modules (complete)

### Module 1 — Auth & User Management
- **Auth:** login, refresh, logout, change/forgot/reset password (no public register)
- **Users:** `GET`/`PATCH /users/me` (own profile); Admin create/list/update/activate via `/users`
- Admin creates Manager/Staff with **required** warehouse; move warehouse via `PATCH /users/{id}`
- User responses expose warehouse as a nested object only (`warehouse: { id, warehouse_code, name, location }`) — no parallel top-level `warehouse_id` / `warehouse_code`
- Roles: `ADMIN` / `MANAGER` / `STAFF` with seed RBAC permissions (`role` code + `role_name` display)
- Manager/Staff always have exactly one warehouse (no orphan users)
- **Role permissions (stretch):** Admin can list the catalog and assign/remove permissions on roles (no permission-create; catalog is seed-owned)
- **Forgot-password:** same generic message always; emails a time-limited reset link via **Resend HTTPS** (no `reset_token` in JSON). Requires `RESEND_API_KEY`, `EMAIL_FROM`, `FRONTEND_URL`. Auth rate limits: login 5/min, forgot 3/min, reset 5/min, refresh 30/min per IP

### Module 2 — Product Management
- Categories: CRUD + activate/deactivate
- Units: fixed in code (`G`, `KG`, `L`, `UNIT`) via `GET /units` (no units table)
- Products: create/update/status/delete, images via **multipart file upload → Cloudinary → URL in DB**, list/search filters
- **CSV import/export:** `POST /products/import`, `GET /products/export.csv`
  - Sheet `image_url` (and optional `image_url_2` / `image_url_3`) may be Google Drive or any public image link
  - Server **downloads** the image, uploads to **Cloudinary**, stores only the new Cloudinary URL (never the Drive link)

| CSV / image rule | Value |
|------------------|--------|
| Image types | jpeg, png, webp only |
| Max size | 5 MB per image |
| Images per row | `image_url` required; optional `image_url_2`, `image_url_3` |
| Max rows | 100 per import |
| Drive | Must be **Anyone with the link** — download → Cloudinary → store only Cloudinary URL |
| Category | `category_name` must already exist |
| Import mode | All-or-nothing (one bad row → nothing saved) |
| SKU | Unique in file and in DB |
| Export | Writes Cloudinary URLs currently in DB |

- Global catalog; company-wide unique SKU; Admin + Manager create/update/status; Staff list/view; delete Admin-only

### Module 3 — Warehouse Management
- Create/list/get/update/status warehouses (auto `W{n}` codes)
- Read-only roster: `GET /warehouses/{id}/users` (membership set on Admin user create/update)
- Warehouse-wise inventory: `GET /api/v1/warehouses/{id}/inventories`

### Module 4 — Inventory Management
- Live stock in `inventories.current_stock` (product × warehouse)
- Stock-in, stock-out, adjustment (signed delta + required reason), multi-product transfer
- Negative stock blocked; row locks; auto `reference_number`
- Optional `Idempotency-Key` header (8–128 chars) on stock-in / stock-out / adjust / transfer: same key + same body replays the first response (no second stock change); same key + different body → `409`. Omit the header for legacy/Swagger one-shot calls.

### Module 5 — Inventory Transaction History
- Every stock change writes `inventory_transactions`
- Types: `IN`, `OUT`, `ADJUSTMENT`, `TRANSFER` (transfer legs OUT/IN)
- List/filter/search/paginate history

### Module 6 — Low Stock Alerts + Notifications
- `stock_alerts` table still syncs low-stock state (ACTIVE/RESOLVED); **REST inbox removed**
- Low when **available stock** (`current_stock − reserved_qty`) `<= minimum_stock_threshold` (same rule as inventory `is_low_stock`)
- One ACTIVE alert per product × warehouse
- **Notifications inbox:** `GET /api/v1/notifications`, mark one / mark all read
- Events: `STOCK_IN` / `STOCK_OUT` / `STOCK_ADJUST` / `STOCK_TRANSFER` (Admin only by default) + `LOW_STOCK` (Admin + Manager of that warehouse) + `ORDER_STATUS` (Customer) + `ORDER_NEW` (Admin + Manager/Staff of that warehouse when order becomes PAID) + `SUPPORT_CHAT_NEW` (Admin + Manager/Staff of chat warehouse; one open waiting row per chat, cleared when staff replies) + `SUPPORT_MESSAGE` (Customer on staff reply)
- Realtime push via Socket.IO (`notification_created` / `notification_updated`) after DB commit; offline catch-up via REST
- Run with sockets: `uvicorn app.main:socket_app --reload`
- Staff/Customer get an inbox for order + support alerts (seeded `notification.list` + receive perms)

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
| idempotency_keys | 4 | optional stock-write dedupe |
| inventory_transactions | 5 | immutable history |
| **stock_alerts** | **6** | ACTIVE / RESOLVED |
| **notifications** | **6** | per-recipient inbox |
| customers, carts, cart_items | commerce | shopper profile + DB cart |
| orders, order_items, order_hold_lines | commerce | orders + soft holds |
| payments, payment_refunds, stripe_webhook_events | commerce | Stripe money + webhook idempotency |
| **support_chats**, **support_messages** | support | one thread per customer × warehouse; human chat |

Not created: `companies`, `units_of_measure`, `warehouse_product_thresholds`, report-save tables.

## Permissions matrix

Seed source: `app/db/seed_data.py`. **Y** = has permission · **—** = no.

| Permission | Admin | Manager | Staff | Customer |
|------------|:-----:|:-------:|:-----:|:--------:|
| user.create | Y | — | — | — |
| user.list | Y | — | — | — |
| user.view | Y | Y | Y | — |
| user.update | Y | — | — | — |
| user.activate | Y | — | — | — |
| warehouse.create | Y | — | — | — |
| warehouse.list | Y | Y | — | — |
| warehouse.view | Y | Y | Y | — |
| warehouse.update | Y | — | — | — |
| warehouse.status | Y | — | — | — |
| warehouse.list_users | Y | Y | — | — |
| category.create | Y | Y | — | — |
| category.list | Y | Y | Y | — |
| category.view | Y | Y | Y | — |
| category.update | Y | Y | — | — |
| category.status | Y | — | — | — |
| product.create | Y | Y | — | — |
| product.list | Y | Y | Y | — |
| product.view | Y | Y | Y | — |
| product.update | Y | Y | — | — |
| product.status | Y | Y | — | — |
| product.delete | Y | — | — | — |
| unit.list | Y | Y | Y | — |
| inventory.list | Y | Y | Y | — |
| inventory.view | Y | Y | Y | — |
| inventory.stock_in | Y | Y | — | — |
| inventory.stock_out | Y | Y | — | — |
| inventory.adjust | Y | Y | — | — |
| inventory.transfer | Y | Y | — | — |
| transaction.list | Y | Y | Y | — |
| transaction.view | Y | Y | Y | — |
| alert.list | Y | Y | — | — |
| alert.view | Y | Y | — | — |
| report.summary | Y | — | — | — |
| report.valuation | Y | — | — | — |
| report.low_stock | Y | — | — | — |
| report.warehouse_stock | Y | — | — | — |
| report.movements | Y | — | — | — |
| permission.manage | Y | — | — | — |
| customer.create / list / view / update / activate | Y | —* | —* | — |
| store.catalog.view | Y | — | — | Y |
| cart.manage | Y | — | — | Y |
| order.create / view_own / cancel_own | Y | — | — | Y |
| order.list_all / view_any | Y | Y† | Y† | — |
| order.prepare / dispatch / deliver | Y | Y† | Y† | — |
| payment.view_own | Y | — | — | Y |
| payment.view_any / refund | Y | —* | —* | — |
| support.chat.own | Y | — | — | Y |
| support.chat.warehouse | Y | Y† | Y† | — |
| notification.receive.support_chat_new | Y | Y† | Y† | — |
| notification.receive.support_message | Y | — | — | Y |

\* Manager/Staff customer/payment extras only if Admin assigns them.  
† Order list/view/fulfilment, support chat, and support waiting alerts for Manager/Staff are **own warehouse only** (Admin: all).

**Notes:** Manager/Staff warehouse, stock, alerts, history, order fulfilment, and support chat are warehouse-scoped (own warehouse only). Staff has no `warehouse.list` (use `/users/me` + `warehouse.view`). Staff cannot mutate stock or see the alert inbox (`is_low_stock` on inventory). Category/product writes for Manager are company-wide (shared catalog). `category.status` and `product.delete` stay Admin-only. Reports are Admin-only. `permission.manage` gates role-permission admin APIs. Customers cannot access inventory/admin APIs.

### Support chat (customer ↔ warehouse)

Human Socket.IO + REST chat. One private thread per customer × warehouse.

| Method | Path | Who |
|--------|------|-----|
| `POST` | `/api/v1/support/chats/open` | Customer — open/reuse chat with a warehouse |
| `GET` | `/api/v1/support/chats` | Customer: own threads · Staff/Manager: own warehouse · Admin: all (`page`, `page_size`, optional `q`) |
| `GET` | `/api/v1/support/chats/{id}` | Participants only (cross-warehouse → 404) |
| `GET`/`POST` | `/api/v1/support/chats/{id}/messages` | History / send (also emits `support_message`) |

Socket.IO (same JWT as notifications): `support_join` / `support_leave` / `support_send`; event `support_message` to room `support_chat:<id>`.

Notifications: customer message → upsert unread `SUPPORT_CHAT_NEW` for that warehouse (+ Admin); staff reply → mark those read and create customer `SUPPORT_MESSAGE`. Deep-link opens `/ui/support-chat.html?chat_id=…`.

UI source of truth: `/ui/support-chat.html` (`frontend/`, local). GitHub-visible copy: `/static/support-chat.html` (+ Stripe redirect pages only under `static/` — not a second full app).

### Role permission APIs (Admin, `permission.manage`)

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/api/v1/permissions` | Full catalog; optional `?role_code=STAFF` or `?module=inventory` |
| `POST` | `/api/v1/roles/{role_code}/permissions` | Assign one or more: `{ "permissions": ["inventory.stock_in"] }` |
| `DELETE` | `/api/v1/roles/{role_code}/permissions` | Remove one or more (same body). Cannot remove `permission.manage` from ADMIN |

Re-running seed syncs each role to `ROLE_PERMISSION_MAP` in `app/db/seed_data.py` (adds missing links and removes extras). Permanent defaults → edit that map, then seed.

### Forgot-password (Resend HTTPS)

Requires `RESEND_API_KEY` + `EMAIL_FROM` + `FRONTEND_URL`. No Gmail App Password / SMTP — free Render blocks SMTP ports; Resend uses HTTPS (443).

Flow:

- `POST /auth/forgot-password` always returns the same message (no email enumeration) and **never** returns `reset_token`.
- If an account exists, the API emails `{FRONTEND_URL}/reset-password?token=...` (valid `PASSWORD_RESET_EXPIRE_MINUTES`, default 30).
- Frontend owns the reset page later. Until then: open the email, copy `token` from the URL, call `POST /auth/reset-password` in Postman/Swagger.
- Missing email config or send failure → `503`.
- Successful reset updates the password, revokes sessions, and sends a best-effort “password changed” email.

## Project structure

```text
app/
  api/v1/          # HTTP routes (auth → reports + commerce)
  core/            # config, security, deps
  database/        # engine + session
  db/seed_data.py  # RBAC + sample catalog
  models/          # SQLAlchemy tables
  schemas/         # request/response validation
  services/        # business logic
  realtime/        # Socket.IO (notifications + support chat)
  scripts/seed.py  # seed RBAC + sample data + alert backfill
alembic/           # migrations
static/            # Stripe redirects + committed support-chat copy (not the full UI)
scripts/           # hold TTL / refund helpers; local stripe listen
tests/             # API e2e against live DB
```

### Pages on the API host (`static/`)

Committed and mounted at `/static` by FastAPI (also on Render). Full app UI lives in local `frontend/` → `/ui/` (gitignored).

| Path | Purpose |
|------|---------|
| `/static/order-success.html` | Stripe success redirect |
| `/static/order-cancel.html` | Stripe cancel redirect |
| `/static/login.html` | Sign-in for the static support pack (Render / GitHub) |
| `/static/support-chat.html` | Support chat UI (customer + warehouse); API is same host on Render |

Set Render:

- `STRIPE_SUCCESS_URL=https://inventory-warehouse-api.onrender.com/static/order-success.html?session_id={CHECKOUT_SESSION_ID}`
- `STRIPE_CANCEL_URL=https://inventory-warehouse-api.onrender.com/static/order-cancel.html`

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
- Email (forgot-password): `RESEND_API_KEY`, `EMAIL_FROM`, `FRONTEND_URL`, `PASSWORD_RESET_EXPIRE_MINUTES` (see `.env.example`)
- Socket.IO browser origins: localhost test ports are always allowed; set `FRONTEND_URL` and/or `CORS_ORIGINS` to the live host (e.g. Render URL) so `/static` chat connects in production
- Images (product create/add + CSV import): `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET` — files or sheet URLs are re-hosted on Cloudinary; only CDN URLs are stored in DB
- Redis response cache (optional locally): `REDIS_URL=redis://127.0.0.1:6379/0` — caches store warehouses/catalog, units, and report summary; stock/product/warehouse/fulfilment writes invalidate. If unset or Redis is down, APIs still serve from Postgres. Example: `docker run -d -p 6379:6379 redis:7-alpine`

Shared Render Postgres is often used from local `.env` — migrate/seed updates that DB. Be careful with deletes.

```powershell
alembic upgrade head
python -m app.scripts.seed
uvicorn app.main:socket_app --reload
```

- Swagger: http://127.0.0.1:8000/docs  
- Health: http://127.0.0.1:8000/health  
- Checkout pages: http://127.0.0.1:8000/static/order-success.html  
- Socket.IO: same host/port (use `socket_app` so realtime notifications work)  

Admin: use an existing Admin account on the database (seed does not create users).

## Auth notes for clients

- Access token on every protected API (`Authorization: Bearer …`).
- Refresh via `POST /api/v1/auth/refresh` after access expires. Refresh uses **rotation**: the response includes a new `access_token` **and** a new `refresh_token`. The refresh you sent is invalidated — always replace the stored refresh with the new one. Reusing an already-rotated refresh returns `401` and revokes that user’s other active sessions.
- Own profile: `GET` / `PATCH /api/v1/users/me`.
- Only Admin creates users (`POST /api/v1/users` with `warehouse_code`). No public register.

## Password / email / phone rules

Shared validators in `app/schemas/common.py` apply on Admin user create/update, login, forgot/reset, and profile update where those fields appear.

- **Password:** min 8 chars with uppercase, lowercase, number, and special character. Change-password requires a different new password.
- **Email:** must include `@` and a domain with a dot (normalized to lowercase).
- **Phone (any country):**
  - Local (no `+`): 10–15 digits (spaces/dashes allowed in input).
  - International: start with `+`, then 8–15 digits (E.164-style), e.g. `+919876543210`, `+1 202-555-0182`, `+44 7911 123456`.

## Customer commerce (soft holds + Stripe)

Checkout creates a `PENDING_PAYMENT` order, soft-holds stock (`inventories.reserved_qty` + `order_hold_lines`), commits the payment row first, then starts Stripe Checkout. Webhook confirmation consumes the hold into stock OUT. Unpaid holds expire after **30 minutes**.

### Hold TTL + F2 server scheduler

Unpaid soft holds expire after **30 minutes**. The **primary** path is an in-process **server-interval scheduler** (APScheduler, started with the API) that runs registered jobs from `scheduled_tasks` on a timer — hold expiry, daily low-stock Admin digest, support notification cleanup, and monthly sales snapshots. Lazy TTL on store/cart/order traffic remains only as a **safety net**.

- `SCHEDULER_ENABLED=true` (default) / `false` to pause the runner
- `SUPPORT_NOTIFY_RETENTION_DAYS=30` — unread `SUPPORT_*` inbox rows older than this are marked read (chat messages kept)
- Admin monthly sales: `GET /api/v1/reports/monthly-sales` and `?period=YYYY-MM`

On **Render Free**, the web process may sleep when idle (scheduler pauses until wake). That is a hosting limit — functionality is still implemented for always-on / local use; do not weaken jobs to API-ping triggers.

Optional scripts (manual or later paid Cron) still work:

```powershell
python scripts/expire_order_holds.py
python scripts/process_needs_refund.py
```

`process_needs_refund.py` needs Stripe keys. It refunds charges flagged `payments.needs_refund` (late pay after cancel / duplicate success).

### Stripe env

Set on Render (and local `.env` for E2E): `STRIPE_SECRET_KEY`, `STRIPE_PUBLISHABLE_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_SUCCESS_URL`, `STRIPE_CANCEL_URL`.

- Webhook path: `POST /api/v1/webhooks/stripe`
- Events: `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `checkout.session.expired`, `payment_intent.succeeded`, `payment_intent.payment_failed`
- Local webhook forward: `scripts/stripe_listen_local.ps1` (uses `.env` secret key; copy printed `whsec_` into local `.env` only — Render uses its own Dashboard/`whsec_`)
- Order `status=PAID` is business truth; payment `status=SUCCEEDED` is money truth. Success HTML redirect alone does not mark paid.

### Order fulfilment statuses

`PENDING_PAYMENT` → `PAID` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED` (plus `CANCELLED` / `REFUNDED`).

Staff/Manager (own warehouse) / Admin:

- `POST /api/v1/orders/{id}/prepare`
- `POST /api/v1/orders/{id}/dispatch`
- `POST /api/v1/orders/{id}/deliver`

Customers track via `GET /orders` / `GET /orders/{id}` and Socket.IO `order_status_updated`.

Carts: one saved cart per customer × warehouse; switching warehouse does not clear other carts. Hard-deleting a customer cascades carts.

### Stock quantity rules

- **UNIT** products: quantities and minimum thresholds must be whole numbers (cart + stock-in/out/adjust/transfer).
- **Unit changes:** blocked once the product has inventory transaction history (or remaining stock).
- **Low stock:** based on **available** stock (on-hand minus unpaid-order reserves), not on-hand alone.

## Tests

```powershell
pytest tests/test_api_e2e.py -q
```

Tagged commerce hold tests may live under `tests/` when present; they must delete their own rows in teardown (safe on shared Render Postgres). Full Stripe Checkout E2E needs Test-mode keys + webhook secret.
