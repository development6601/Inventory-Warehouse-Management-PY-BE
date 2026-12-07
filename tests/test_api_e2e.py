"""API end-to-end regression suite (auth, users, warehouses, catalog, inventory).

Covers:
- Auth & users: JWT lifecycle, token_version, password/email/phone rules,
  Admin-only create with warehouse, /users/me, RBAC, activate/deactivate.
- Warehouses: auto codes, unique names, Admin moves via PATCH /users,
  one-warehouse rule, warehouse-scoped visibility (no assign/unassign APIs).
- Catalog: units, categories, products, images, unit lock, hard-delete rules.
- Inventory: stock-in/out/adjust/transfer, negative-stock block, scoping.
- History: IN/OUT/ADJUSTMENT/TRANSFER legs, filters, pagination, scoping.

IMPORTANT:
The project's `.env` often points at shared Render PostgreSQL.
Fixtures track created IDs and delete test data in teardown, then assert
baseline table row counts are restored.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, or_, select, text

from app.core.security import hash_password, hash_token
from app.database.connection import SessionLocal, engine
from app.main import app
from app.models import (
    Category,
    IdempotencyKey,
    Inventory,
    InventoryTransaction,
    Notification,
    PasswordResetToken,
    Product,
    ProductImage,
    RefreshToken,
    Role,
    StockAlert,
    StockTransfer,
    StockTransferItem,
    User,
    UserWarehouse,
    Warehouse,
)
from app.models.constants import RoleCode

TRACKED_TABLES = [
    "users",
    "warehouses",
    "user_warehouses",
    "categories",
    "products",
    "product_images",
    "inventories",
    "stock_transfers",
    "stock_transfer_items",
    "inventory_transactions",
    "stock_alerts",
    "notifications",
    "idempotency_keys",
    "refresh_tokens",
    "password_reset_tokens",
]

TEST_PASSWORD = "TestUser@1234"
ALT_PASSWORD = "NewTestUser@5678"

# 1x1 PNG used for multipart image uploads in tests (Cloudinary is mocked).
_MIN_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f"
    b"\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _post_product(
    client: TestClient,
    headers: dict[str, str],
    *,
    sku: str,
    name: str,
    unit_code: str,
    minimum_stock_threshold: str,
    category_id: str | None = None,
    category_name: str | None = None,
    description: str | None = None,
    price: str | None = None,
    primary_image_index: int = 0,
    image_count: int = 1,
    mock_urls: list[str] | None = None,
):
    """Create product via multipart + mocked Cloudinary upload."""
    from app.services.cloudinary_service import UploadedImage

    data: dict[str, str] = {
        "sku": sku,
        "name": name,
        "unit_code": unit_code,
        "minimum_stock_threshold": minimum_stock_threshold,
        "primary_image_index": str(primary_image_index),
    }
    if category_id is not None:
        data["category_id"] = category_id
    if category_name is not None:
        data["category_name"] = category_name
    if description is not None:
        data["description"] = description
    if price is not None:
        data["price"] = price

    urls = mock_urls or [
        f"https://res.cloudinary.com/demo/image/upload/v1/test_{i}.png"
        for i in range(max(image_count, 1))
    ]

    def _fake_upload(files: list) -> list[UploadedImage]:
        out: list[UploadedImage] = []
        for i, _f in enumerate(files):
            url = urls[i] if i < len(urls) else f"https://res.cloudinary.com/demo/image/upload/v1/extra_{i}.png"
            out.append(
                UploadedImage(
                    url=url,
                    public_id=f"inventory_works/products/test_{i}",
                )
            )
        return out

    files = [
        ("images", (f"img{i}.png", BytesIO(_MIN_PNG), "image/png"))
        for i in range(image_count)
    ]
    with (
        patch(
            "app.api.v1.products.cloudinary_service.upload_image_files",
            side_effect=_fake_upload,
        ),
        patch(
            "app.services.product_service.cloudinary_service.destroy_by_public_id"
        ),
    ):
        return client.post(
            "/api/v1/products",
            headers=headers,
            data=data,
            files=files if image_count > 0 else None,
        )


def _add_product_images(
    client: TestClient,
    headers: dict[str, str],
    product_id: str,
    *,
    image_count: int = 1,
    set_primary_index: int | None = None,
    mock_urls: list[str] | None = None,
):
    from app.services.cloudinary_service import UploadedImage

    urls = mock_urls or [
        f"https://res.cloudinary.com/demo/image/upload/v1/add_{i}.png"
        for i in range(image_count)
    ]

    def _fake_upload(files: list) -> list[UploadedImage]:
        return [
            UploadedImage(
                url=urls[i] if i < len(urls) else f"https://cdn.example/{i}.png",
                public_id=f"inventory_works/products/add_{i}",
            )
            for i, _f in enumerate(files)
        ]

    data: dict[str, str] = {}
    if set_primary_index is not None:
        data["set_primary_index"] = str(set_primary_index)

    files = [
        ("images", (f"add{i}.png", BytesIO(_MIN_PNG), "image/png"))
        for i in range(image_count)
    ]
    with (
        patch(
            "app.api.v1.products.cloudinary_service.upload_image_files",
            side_effect=_fake_upload,
        ),
        patch(
            "app.services.product_service.cloudinary_service.destroy_by_public_id"
        ),
    ):
        return client.post(
            f"/api/v1/products/{product_id}/images",
            headers=headers,
            data=data or None,
            files=files,
        )


def _table_counts() -> dict[str, int]:
    with engine.connect() as conn:
        return {
            tbl: int(conn.execute(text(f"SELECT count(*) FROM {tbl}")).scalar() or 0)
            for tbl in TRACKED_TABLES
        }


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class TestTracker:
    """Tracks every test record created so teardown removes 100% of test data."""

    def __init__(self, run_tag: str) -> None:
        self.run_tag = run_tag
        self.user_ids: set[UUID] = set()
        self.warehouse_ids: set[UUID] = set()
        self.category_ids: set[UUID] = set()
        self.product_ids: set[UUID] = set()
        self.transfer_ids: set[UUID] = set()

    def register_user_by_email(self, email: str) -> None:
        with SessionLocal() as db:
            uid = db.scalar(select(User.id).where(func.lower(User.email) == email.lower()))
            if uid:
                self.user_ids.add(uid)

    def cleanup(self) -> None:
        """Delete all tracked test records in strict reverse foreign-key order."""
        with SessionLocal() as db:
            # Discover any leftover rows created with our run_tag just in case a test failed mid-flight.
            tagged_user_ids = set(
                db.scalars(
                    select(User.id).where(User.email.ilike(f"%{self.run_tag}%"))
                ).all()
            )
            tagged_wh_ids = set(
                db.scalars(
                    select(Warehouse.id).where(Warehouse.name.ilike(f"%{self.run_tag}%"))
                ).all()
            )
            tagged_cat_ids = set(
                db.scalars(
                    select(Category.id).where(Category.name.ilike(f"%{self.run_tag}%"))
                ).all()
            )
            tagged_prod_ids = set(
                db.scalars(
                    select(Product.id).where(Product.sku.ilike(f"%{self.run_tag}%"))
                ).all()
            )

            all_users = self.user_ids | tagged_user_ids
            all_whs = self.warehouse_ids | tagged_wh_ids
            all_cats = self.category_ids | tagged_cat_ids
            all_prods = self.product_ids | tagged_prod_ids

            # Discover transfers touching our warehouses, users, or products.
            transfer_conds = []
            if self.transfer_ids:
                transfer_conds.append(StockTransfer.id.in_(self.transfer_ids))
            if all_whs:
                transfer_conds.append(StockTransfer.source_warehouse_id.in_(all_whs))
                transfer_conds.append(StockTransfer.destination_warehouse_id.in_(all_whs))
            if all_users:
                transfer_conds.append(StockTransfer.transferred_by_id.in_(all_users))

            all_transfers = set(self.transfer_ids)
            if transfer_conds:
                all_transfers |= set(
                    db.scalars(select(StockTransfer.id).where(or_(*transfer_conds))).all()
                )

            # 1. Inventory transactions (references product, warehouse, transfer, user)
            tx_conds = []
            if all_prods:
                tx_conds.append(InventoryTransaction.product_id.in_(all_prods))
            if all_whs:
                tx_conds.append(InventoryTransaction.warehouse_id.in_(all_whs))
            if all_users:
                tx_conds.append(InventoryTransaction.performed_by_id.in_(all_users))
            if all_transfers:
                tx_conds.append(InventoryTransaction.transfer_id.in_(all_transfers))
            if tx_conds:
                db.execute(delete(InventoryTransaction).where(or_(*tx_conds)))

            # 2. Stock transfer items & transfers
            if all_transfers:
                db.execute(
                    delete(StockTransferItem).where(
                        StockTransferItem.transfer_id.in_(all_transfers)
                    )
                )
                db.execute(delete(StockTransfer).where(StockTransfer.id.in_(all_transfers)))
            if all_prods:
                db.execute(
                    delete(StockTransferItem).where(
                        StockTransferItem.product_id.in_(all_prods)
                    )
                )

            # 3. Inventories + stock alerts (alerts RESTRICT product/warehouse deletes)
            inv_conds = []
            alert_conds = []
            if all_prods:
                inv_conds.append(Inventory.product_id.in_(all_prods))
                alert_conds.append(StockAlert.product_id.in_(all_prods))
            if all_whs:
                inv_conds.append(Inventory.warehouse_id.in_(all_whs))
                alert_conds.append(StockAlert.warehouse_id.in_(all_whs))
            if inv_conds:
                db.execute(delete(Inventory).where(or_(*inv_conds)))
            if alert_conds:
                db.execute(delete(StockAlert).where(or_(*alert_conds)))

            # 3b. Notifications (recipient cascade also covers users; clear product/wh refs)
            notif_conds = []
            if all_users:
                notif_conds.append(Notification.recipient_user_id.in_(all_users))
            if all_prods:
                notif_conds.append(Notification.product_id.in_(all_prods))
            if all_whs:
                notif_conds.append(Notification.warehouse_id.in_(all_whs))
            if notif_conds:
                db.execute(delete(Notification).where(or_(*notif_conds)))

            # 4. Product images & products
            if all_prods:
                db.execute(
                    delete(ProductImage).where(ProductImage.product_id.in_(all_prods))
                )
                db.execute(delete(Product).where(Product.id.in_(all_prods)))

            # 5. Categories
            if all_cats:
                db.execute(delete(Category).where(Category.id.in_(all_cats)))

            # 6. User tokens, idempotency keys & warehouse assignments
            if all_users:
                db.execute(
                    delete(PasswordResetToken).where(
                        PasswordResetToken.user_id.in_(all_users)
                    )
                )
                db.execute(
                    delete(RefreshToken).where(RefreshToken.user_id.in_(all_users))
                )
                db.execute(
                    delete(IdempotencyKey).where(IdempotencyKey.user_id.in_(all_users))
                )

            uw_conds = []
            if all_users:
                uw_conds.append(UserWarehouse.user_id.in_(all_users))
            if all_whs:
                uw_conds.append(UserWarehouse.warehouse_id.in_(all_whs))
            if uw_conds:
                db.execute(delete(UserWarehouse).where(or_(*uw_conds)))

            # 7. Users
            if all_users:
                db.execute(delete(User).where(User.id.in_(all_users)))

            # 8. Warehouses
            if all_whs:
                db.execute(delete(Warehouse).where(Warehouse.id.in_(all_whs)))

            db.commit()


@pytest.fixture(scope="module")
def run_tag() -> str:
    return f"pytest_{uuid4().hex[:8]}"


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(app) as tc:
        yield tc


@pytest.fixture(scope="module")
def tracker(run_tag: str):
    baseline = _table_counts()
    trk = TestTracker(run_tag)
    try:
        yield trk
    finally:
        trk.cleanup()
        after = _table_counts()
        assert after == baseline, (
            f"Test data leaked on database! Before={baseline}, After={after}"
        )


@pytest.fixture(scope="module")
def bootstrap_admin(tracker: TestTracker, run_tag: str, client: TestClient) -> dict[str, Any]:
    """Create an isolated test Admin directly in DB (as system bootstrap) & log in."""
    email = f"admin_{run_tag}@example.com"
    with SessionLocal() as db:
        admin_role = db.scalar(select(Role).where(Role.code == RoleCode.ADMIN))
        assert admin_role is not None, "ADMIN role must be seeded"
        admin = User(
            role_id=admin_role.id,
            name=f"Test Admin {run_tag}",
            email=email,
            phone="9998887776",
            address="HQ",
            password_hash=hash_password(TEST_PASSWORD),
            joining_date=date.today(),
            is_active=True,
        )
        db.add(admin)
        db.commit()
        db.refresh(admin)
        tracker.user_ids.add(admin.id)
        admin_id = admin.id

    res = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": TEST_PASSWORD},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    return {
        "id": str(admin_id),
        "email": email,
        "access_token": body["access_token"],
        "refresh_token": body["refresh_token"],
    }


# =============================================================================
# Health & General
# =============================================================================


def test_health_endpoints(client: TestClient):
    r_root = client.get("/")
    assert r_root.status_code == 200
    assert r_root.json()["status"] == "running"

    r_health = client.get("/health")
    assert r_health.status_code == 200
    assert r_health.json() == {"status": "healthy"}

    r_db = client.get("/health/db")
    assert r_db.status_code == 200
    assert r_db.json()["database"] == "connected"


# =============================================================================
# Module 1: Auth & User Management
# =============================================================================


def test_module1_admin_create_user_and_auth_lifecycle(
    client: TestClient,
    tracker: TestTracker,
    run_tag: str,
    bootstrap_admin: dict[str, Any],
):
    admin_hdr = _auth_header(bootstrap_admin["access_token"])

    # Warehouse required for Admin-created Manager/Staff
    wh = client.post(
        "/api/v1/warehouses",
        headers=admin_hdr,
        json={"name": f"Auth WH {run_tag}", "location": "City Auth"},
    )
    assert wh.status_code == 201, wh.text
    wh_data = wh.json()
    tracker.warehouse_ids.add(UUID(wh_data["id"]))
    wh_code = wh_data["warehouse_code"]

    # 1. Invalid password / phone validation on Admin create
    bad_pw = client.post(
        "/api/v1/users",
        headers=admin_hdr,
        json={
            "name": "Bad Pw",
            "email": f"badpw_{run_tag}@example.com",
            "phone": "9876543210",
            "password": "weak",
            "role": "STAFF",
            "warehouse_code": wh_code,
        },
    )
    assert bad_pw.status_code == 422

    bad_phone = client.post(
        "/api/v1/users",
        headers=admin_hdr,
        json={
            "name": "Bad Phone",
            "email": f"badph_{run_tag}@example.com",
            "phone": "123",
            "password": TEST_PASSWORD,
            "role": "STAFF",
            "warehouse_code": wh_code,
        },
    )
    assert bad_phone.status_code == 422

    # 2. Admin creates STAFF with warehouse
    staff_email = f"staff_auth_{run_tag}@example.com"
    r_create = client.post(
        "/api/v1/users",
        headers=admin_hdr,
        json={
            "name": f"Auth Staff {run_tag}",
            "email": staff_email.upper(),
            "phone": "+91 98765-43210",
            "password": TEST_PASSWORD,
            "address": "123 Test Lane",
            "role": "STAFF",
            "warehouse_code": wh_code,
        },
    )
    assert r_create.status_code == 201, r_create.text
    staff_data = r_create.json()
    tracker.user_ids.add(UUID(staff_data["id"]))
    assert staff_data["email"] == staff_email.lower()
    assert staff_data["phone"] == "+919876543210"
    assert staff_data["role"] == "STAFF"
    assert staff_data["warehouse"]["id"] == wh_data["id"]
    assert staff_data["warehouse"]["warehouse_code"] == wh_code

    # 3. Duplicate email (case-insensitive) -> 409
    r_dup = client.post(
        "/api/v1/users",
        headers=admin_hdr,
        json={
            "name": "Dup",
            "email": staff_email,
            "phone": "9876543211",
            "password": TEST_PASSWORD,
            "role": "STAFF",
            "warehouse_code": wh_code,
        },
    )
    assert r_dup.status_code == 409

    # 4. Login wrong password / nonexistent email -> 401
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": staff_email, "password": "Wrong@1234"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": f"missing_{run_tag}@example.com", "password": TEST_PASSWORD},
        ).status_code
        == 401
    )

    # 5. Successful login + /users/me + PATCH /users/me
    r_login = client.post(
        "/api/v1/auth/login",
        json={"email": staff_email, "password": TEST_PASSWORD},
    )
    assert r_login.status_code == 200
    tok = r_login.json()
    access1 = tok["access_token"]
    refresh1 = tok["refresh_token"]

    assert client.get("/api/v1/users/me").status_code == 401
    r_me = client.get("/api/v1/users/me", headers=_auth_header(access1))
    assert r_me.status_code == 200
    assert r_me.json()["last_login_at"] is not None
    assert r_me.json()["warehouse"]["id"] == wh_data["id"]

    r_patch_me = client.patch(
        "/api/v1/users/me",
        headers=_auth_header(access1),
        json={"name": f"Renamed {run_tag}", "phone": "9123456789"},
    )
    assert r_patch_me.status_code == 200
    assert r_patch_me.json()["name"] == f"Renamed {run_tag}"
    assert r_patch_me.json()["phone"] == "9123456789"

    # 6. Refresh rotation: both tokens returned; used refresh must not stay valid
    r_ref = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh1})
    assert r_ref.status_code == 200
    ref_body = r_ref.json()
    access2 = ref_body["access_token"]
    refresh2 = ref_body["refresh_token"]
    assert refresh2 and refresh2 != refresh1
    assert client.get("/api/v1/users/me", headers=_auth_header(access2)).status_code == 200

    # Rotate again with the new refresh (still no reuse of old tokens yet —
    # calling a rotated refresh would revoke all sessions via reuse detection).
    r_ref2 = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh2})
    assert r_ref2.status_code == 200
    access2b = r_ref2.json()["access_token"]
    refresh2b = r_ref2.json()["refresh_token"]
    assert refresh2b != refresh2
    assert client.get("/api/v1/users/me", headers=_auth_header(access2b)).status_code == 200

    # 7. Change password -> same password rejected; valid change revokes old JWT + old refresh
    r_same_pw = client.post(
        "/api/v1/auth/change-password",
        headers=_auth_header(access2b),
        json={"old_password": TEST_PASSWORD, "new_password": TEST_PASSWORD},
    )
    assert r_same_pw.status_code == 400

    r_bad_old = client.post(
        "/api/v1/auth/change-password",
        headers=_auth_header(access2b),
        json={"old_password": "Wrong@1234", "new_password": ALT_PASSWORD},
    )
    assert r_bad_old.status_code == 400

    r_chg = client.post(
        "/api/v1/auth/change-password",
        headers=_auth_header(access2b),
        json={"old_password": TEST_PASSWORD, "new_password": ALT_PASSWORD},
    )
    assert r_chg.status_code == 200
    access3 = r_chg.json()["access_token"]
    refresh3 = r_chg.json()["refresh_token"]

    # Old access JWT invalidated via token_version; new session works
    assert client.get("/api/v1/users/me", headers=_auth_header(access1)).status_code == 401
    assert client.get("/api/v1/users/me", headers=_auth_header(access3)).status_code == 200

    # 8. Logout revokes refresh3; previous rotated refreshes also stay dead
    # (do not call already-revoked refreshes before logout — reuse detection
    # would revoke the current refresh3 as stolen-token protection).
    r_out = client.post(
        "/api/v1/auth/logout",
        headers=_auth_header(access3),
        json={"refresh_token": refresh3},
    )
    assert r_out.status_code == 200
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": refresh3}).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": refresh1}).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": refresh2}).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": refresh2b}).status_code == 401

    # 9. Forgot & Reset password flow (token only via email; mock capture for e2e)
    # Requires Resend env (RESEND_API_KEY, EMAIL_FROM, FRONTEND_URL); send is mocked.
    r_unknown = client.post(
        "/api/v1/auth/forgot-password",
        json={"email": f"nobody_{run_tag}@example.com"},
    )
    assert r_unknown.status_code == 200
    assert "reset_token" not in r_unknown.json()

    captured: dict[str, str] = {}

    def _capture_reset_email(*, to_email: str, reset_token: str) -> None:
        captured["to_email"] = to_email
        captured["reset_token"] = reset_token

    from unittest.mock import patch

    with (
        patch(
            "app.services.email_service.send_password_reset_email",
            side_effect=_capture_reset_email,
        ),
        patch("app.services.email_service.send_password_changed_email"),
    ):
        r_forgot = client.post(
            "/api/v1/auth/forgot-password",
            json={"email": staff_email},
        )
        assert r_forgot.status_code == 200, r_forgot.text
        assert "reset_token" not in r_forgot.json()
        reset_tok = captured.get("reset_token")
        assert reset_tok is not None
        assert captured.get("to_email") == staff_email.lower()

        r_reset = client.post(
            "/api/v1/auth/reset-password",
            json={"token": reset_tok, "new_password": TEST_PASSWORD},
        )
        assert r_reset.status_code == 200

    # Replay same reset token -> 400
    assert (
        client.post(
            "/api/v1/auth/reset-password",
            json={"token": reset_tok, "new_password": ALT_PASSWORD},
        ).status_code
        == 400
    )

    # Old access3 invalidated after reset_password bumped token_version
    assert client.get("/api/v1/users/me", headers=_auth_header(access3)).status_code == 401

    # Login with restored password succeeds
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": staff_email, "password": TEST_PASSWORD},
        ).status_code
        == 200
    )


def test_module1_refresh_rotation_reuse_detection(
    client: TestClient,
    tracker: TestTracker,
    run_tag: str,
    bootstrap_admin: dict[str, Any],
):
    """Rotated refresh reuse must 401 and revoke other active sessions.

    Uses auth_service directly for the reuse step so we can set up two
    sessions without burning the login rate limit.
    """
    from fastapi import HTTPException

    from app.services import auth_service

    admin_hdr = _auth_header(bootstrap_admin["access_token"])
    wh = client.post(
        "/api/v1/warehouses",
        headers=admin_hdr,
        json={"name": f"Reuse WH {run_tag}", "location": "City Reuse"},
    )
    assert wh.status_code == 201, wh.text
    tracker.warehouse_ids.add(UUID(wh.json()["id"]))

    email = f"reuse_staff_{run_tag}@example.com"
    r_create = client.post(
        "/api/v1/users",
        headers=admin_hdr,
        json={
            "name": f"Reuse Staff {run_tag}",
            "email": email,
            "phone": "9111222333",
            "password": TEST_PASSWORD,
            "role": "STAFF",
            "warehouse_code": wh.json()["warehouse_code"],
        },
    )
    assert r_create.status_code == 201, r_create.text
    tracker.user_ids.add(UUID(r_create.json()["id"]))

    # Two sessions without HTTP login (avoids shared 5/min login rate limit)
    with SessionLocal() as db:
        user = db.scalar(select(User).where(func.lower(User.email) == email.lower()))
        assert user is not None
        user_id = user.id
        user = auth_service._load_user_by_id(db, user_id)
        assert user is not None
        refresh_a = auth_service._issue_tokens(db, user).refresh_token
        user = auth_service._load_user_by_id(db, user_id)
        assert user is not None
        refresh_b = auth_service._issue_tokens(db, user).refresh_token

    # Rotate session A — both tokens returned; A1 becomes revoked
    with SessionLocal() as db:
        rotated = auth_service.refresh_access_token(db, refresh_a)
    assert rotated.refresh_token and rotated.refresh_token != refresh_a
    refresh_a2 = rotated.refresh_token
    assert rotated.access_token

    # Reuse rotated A1 → 401 and revoke ALL (including B and A2)
    with SessionLocal() as db:
        with pytest.raises(HTTPException) as exc_info:
            auth_service.refresh_access_token(db, refresh_a)
        assert exc_info.value.status_code == 401

        assert (
            db.scalar(
                select(func.count())
                .select_from(RefreshToken)
                .where(
                    RefreshToken.user_id == user_id,
                    RefreshToken.revoked_at.is_(None),
                )
            )
            == 0
        )

    with SessionLocal() as db:
        with pytest.raises(HTTPException):
            auth_service.refresh_access_token(db, refresh_a2)
        with pytest.raises(HTTPException):
            auth_service.refresh_access_token(db, refresh_b)


def test_module1_international_phone_on_admin_create(
    client: TestClient,
    tracker: TestTracker,
    run_tag: str,
    bootstrap_admin: dict[str, Any],
    workflow_env: dict[str, Any],
):
    """Admin create accepts E.164-style +country phones (US / UK examples)."""
    admin_hdr = _auth_header(bootstrap_admin["access_token"])
    wh_code = workflow_env["w_a"]["warehouse_code"]

    cases = [
        (f"us_phone_{run_tag}@example.com", "+1 202-555-0182", "+12025550182"),
        (f"uk_phone_{run_tag}@example.com", "+44 7911 123456", "+447911123456"),
    ]
    for email, phone_in, phone_stored in cases:
        r = client.post(
            "/api/v1/users",
            headers=admin_hdr,
            json={
                "name": f"Intl Phone {run_tag}",
                "email": email,
                "phone": phone_in,
                "password": TEST_PASSWORD,
                "role": "STAFF",
                "warehouse_code": wh_code,
            },
        )
        assert r.status_code == 201, r.text
        tracker.user_ids.add(UUID(r.json()["id"]))
        assert r.json()["phone"] == phone_stored


def test_module1_whitespace_name_validation_bug_check(
    client: TestClient,
    tracker: TestTracker,
    run_tag: str,
    bootstrap_admin: dict[str, Any],
    workflow_env: dict[str, Any],
):
    """Strict validation check: whitespace-only name should NOT be accepted as valid."""
    admin_hdr = _auth_header(bootstrap_admin["access_token"])
    wh_code = workflow_env["w_a"]["warehouse_code"]
    email = f"ws_name_{run_tag}@example.com"
    r = client.post(
        "/api/v1/users",
        headers=admin_hdr,
        json={
            "name": "   ",
            "email": email,
            "phone": "9876543210",
            "password": TEST_PASSWORD,
            "role": "STAFF",
            "warehouse_code": wh_code,
        },
    )
    if r.status_code == 201:
        tracker.user_ids.add(UUID(r.json()["id"]))
    assert r.status_code == 422, (
        f"Validation gap: whitespace-only name '   ' was accepted (status={r.status_code})"
    )


# =============================================================================
# Full Multi-Warehouse Workflow Fixture (Modules 1, 2, 3, 4, 5)
# =============================================================================


@pytest.fixture(scope="module")
def workflow_env(
    client: TestClient,
    tracker: TestTracker,
    bootstrap_admin: dict[str, Any],
    run_tag: str,
) -> dict[str, Any]:
    """Create 2 active warehouses, 1 manager per WH, 1 staff per WH."""
    admin_hdr = _auth_header(bootstrap_admin["access_token"])

    # Create W_A and W_B
    w_a_res = client.post(
        "/api/v1/warehouses",
        headers=admin_hdr,
        json={"name": f"WH Alpha {run_tag}", "location": "City A"},
    )
    assert w_a_res.status_code == 201, w_a_res.text
    w_a = w_a_res.json()
    tracker.warehouse_ids.add(UUID(w_a["id"]))

    w_b_res = client.post(
        "/api/v1/warehouses",
        headers=admin_hdr,
        json={"name": f"WH Beta {run_tag}", "location": "City B"},
    )
    assert w_b_res.status_code == 201, w_b_res.text
    w_b = w_b_res.json()
    tracker.warehouse_ids.add(UUID(w_b["id"]))

    def create_and_login(role: str, wh_code: str, tag: str) -> dict[str, Any]:
        email = f"{tag}_{run_tag}@example.com"
        r_u = client.post(
            "/api/v1/users",
            headers=admin_hdr,
            json={
                "name": f"{tag} {run_tag}",
                "email": email,
                "phone": "9876500001",
                "password": TEST_PASSWORD,
                "role": role,
                "warehouse_code": wh_code,
            },
        )
        assert r_u.status_code == 201, r_u.text
        u_data = r_u.json()
        tracker.user_ids.add(UUID(u_data["id"]))

        r_l = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": TEST_PASSWORD},
        )
        assert r_l.status_code == 200
        return {
            "user": u_data,
            "id": u_data["id"],
            "email": email,
            "access_token": r_l.json()["access_token"],
            "headers": _auth_header(r_l.json()["access_token"]),
        }

    mgr_a = create_and_login("MANAGER", w_a["warehouse_code"], "mgr_a")
    mgr_b = create_and_login("MANAGER", w_b["warehouse_code"], "mgr_b")
    staff_a = create_and_login("STAFF", w_a["warehouse_code"], "staff_a")
    staff_b = create_and_login("STAFF", w_b["warehouse_code"], "staff_b")

    return {
        "admin": {"id": bootstrap_admin["id"], "headers": admin_hdr},
        "w_a": w_a,
        "w_b": w_b,
        "mgr_a": mgr_a,
        "mgr_b": mgr_b,
        "staff_a": staff_a,
        "staff_b": staff_b,
    }


def test_module1_user_rbac_and_status(
    client: TestClient, workflow_env: dict[str, Any], tracker: TestTracker, run_tag: str
):
    admin_hdr = workflow_env["admin"]["headers"]
    mgr_a = workflow_env["mgr_a"]
    staff_a = workflow_env["staff_a"]
    staff_b = workflow_env["staff_b"]
    w_a = workflow_env["w_a"]

    # Admin cannot create ADMIN role via API
    assert (
        client.post(
            "/api/v1/users",
            headers=admin_hdr,
            json={
                "name": "Fake Admin",
                "email": f"fakeadmin_{run_tag}@example.com",
                "phone": "9876543210",
                "password": TEST_PASSWORD,
                "role": "ADMIN",
                "warehouse_code": w_a["warehouse_code"],
            },
        ).status_code
        == 400
    )

    # Manager and Staff forbidden from user.create, user.list, user.update, user.activate
    for hdr in (mgr_a["headers"], staff_a["headers"]):
        assert client.get("/api/v1/users", headers=hdr).status_code == 403
        assert (
            client.post(
                "/api/v1/users",
                headers=hdr,
                json={
                    "name": "X",
                    "email": f"x_{run_tag}@example.com",
                    "phone": "9876543210",
                    "password": TEST_PASSWORD,
                    "role": "STAFF",
                    "warehouse_code": w_a["warehouse_code"],
                },
            ).status_code
            == 403
        )
        assert (
            client.patch(
                f"/api/v1/users/{staff_a['id']}",
                headers=hdr,
                json={"name": "Nope"},
            ).status_code
            == 403
        )
        assert (
            client.patch(
                f"/api/v1/users/{staff_a['id']}/status",
                headers=hdr,
                json={"is_active": False},
            ).status_code
            == 403
        )

    # user.view scoping
    assert client.get(f"/api/v1/users/{staff_a['id']}", headers=mgr_a["headers"]).status_code == 200
    assert client.get(f"/api/v1/users/{staff_b['id']}", headers=mgr_a["headers"]).status_code == 403
    assert client.get(f"/api/v1/users/{staff_a['id']}", headers=staff_a["headers"]).status_code == 200
    assert client.get(f"/api/v1/users/{mgr_a['id']}", headers=staff_a["headers"]).status_code == 403

    # Admin cannot deactivate self
    assert (
        client.patch(
            f"/api/v1/users/{workflow_env['admin']['id']}/status",
            headers=admin_hdr,
            json={"is_active": False},
        ).status_code
        == 400
    )

    # Create temp user to test deactivation & reactivation
    temp_email = f"temp_status_{run_tag}@example.com"
    r_tmp = client.post(
        "/api/v1/users",
        headers=admin_hdr,
        json={
            "name": "Temp Status",
            "email": temp_email,
            "phone": "9876500012",
            "password": TEST_PASSWORD,
            "role": "STAFF",
            "warehouse_code": w_a["warehouse_code"],
        },
    )
    assert r_tmp.status_code == 201
    tmp_id = r_tmp.json()["id"]
    tracker.user_ids.add(UUID(tmp_id))

    tmp_login = client.post(
        "/api/v1/auth/login",
        json={"email": temp_email, "password": TEST_PASSWORD},
    )
    assert tmp_login.status_code == 200
    tmp_hdr = _auth_header(tmp_login.json()["access_token"])

    # Deactivate -> existing JWT stops working (401) & login blocked (403)
    assert (
        client.patch(
            f"/api/v1/users/{tmp_id}/status",
            headers=admin_hdr,
            json={"is_active": False},
        ).status_code
        == 200
    )
    assert client.get("/api/v1/users/me", headers=tmp_hdr).status_code == 401
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": temp_email, "password": TEST_PASSWORD},
        ).status_code
        == 403
    )

    # Reactivate -> login works again
    assert (
        client.patch(
            f"/api/v1/users/{tmp_id}/status",
            headers=admin_hdr,
            json={"is_active": True},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": temp_email, "password": TEST_PASSWORD},
        ).status_code
        == 200
    )


def test_module3_warehouses_and_user_moves(
    client: TestClient, workflow_env: dict[str, Any], tracker: TestTracker, run_tag: str
):
    admin_hdr = workflow_env["admin"]["headers"]
    w_a = workflow_env["w_a"]
    w_b = workflow_env["w_b"]
    mgr_a = workflow_env["mgr_a"]
    staff_a = workflow_env["staff_a"]
    staff_b = workflow_env["staff_b"]

    # Duplicate warehouse name (case-insensitive) -> 409
    assert (
        client.post(
            "/api/v1/warehouses",
            headers=admin_hdr,
            json={"name": w_a["name"].lower(), "location": "Elsewhere"},
        ).status_code
        == 409
    )

    # Manager/Staff cannot create, update, or change warehouse status
    for hdr in (mgr_a["headers"], staff_a["headers"]):
        assert (
            client.post(
                "/api/v1/warehouses",
                headers=hdr,
                json={"name": f"Nope {run_tag}", "location": "Nowhere"},
            ).status_code
            == 403
        )
        assert (
            client.patch(
                f"/api/v1/warehouses/{w_a['id']}",
                headers=hdr,
                json={"location": "Hacked"},
            ).status_code
            == 403
        )
        assert (
            client.patch(
                f"/api/v1/warehouses/{w_a['id']}/status",
                headers=hdr,
                json={"is_active": False},
            ).status_code
            == 403
        )

    # Warehouse visibility scoping
    r_list_mgr = client.get("/api/v1/warehouses", headers=mgr_a["headers"])
    assert r_list_mgr.status_code == 200
    assert [w["id"] for w in r_list_mgr.json()["items"]] == [w_a["id"]]

    # Staff has no warehouse.list (use /users/me + warehouse.view for own WH)
    assert client.get("/api/v1/warehouses", headers=staff_a["headers"]).status_code == 403

    assert client.get(f"/api/v1/warehouses/{w_b['id']}", headers=mgr_a["headers"]).status_code == 403
    assert client.get(f"/api/v1/warehouses/{w_b['id']}", headers=staff_a["headers"]).status_code == 403

    r_wh_a = client.get(f"/api/v1/warehouses/{w_a['id']}", headers=mgr_a["headers"])
    assert r_wh_a.status_code == 200
    assert any(m["id"] == mgr_a["id"] for m in r_wh_a.json()["managers"])

    # Staff may view own warehouse detail only
    assert client.get(f"/api/v1/warehouses/{w_a['id']}", headers=staff_a["headers"]).status_code == 200

    # list_users permission: Admin & Manager allowed for own WH; Staff forbidden
    assert client.get(f"/api/v1/warehouses/{w_a['id']}/users", headers=mgr_a["headers"]).status_code == 200
    assert client.get(f"/api/v1/warehouses/{w_b['id']}/users", headers=mgr_a["headers"]).status_code == 403
    assert client.get(f"/api/v1/warehouses/{w_a['id']}/users", headers=staff_a["headers"]).status_code == 403

    # Assign/unassign endpoints removed
    assert (
        client.post(
            f"/api/v1/warehouses/{w_a['id']}/assign",
            headers=admin_hdr,
            json={"user_id": staff_b["id"]},
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/v1/warehouses/{w_a['id']}/assign/{staff_a['id']}",
            headers=admin_hdr,
        ).status_code
        == 404
    )

    # Admin moves staff between warehouses via PATCH /users (one warehouse always)
    move_email = f"move_staff_{run_tag}@example.com"
    r_move_user = client.post(
        "/api/v1/users",
        headers=admin_hdr,
        json={
            "name": f"Move Staff {run_tag}",
            "email": move_email,
            "phone": "9876500088",
            "password": TEST_PASSWORD,
            "role": "STAFF",
            "warehouse_code": w_a["warehouse_code"],
        },
    )
    assert r_move_user.status_code == 201, r_move_user.text
    move_id = r_move_user.json()["id"]
    tracker.user_ids.add(UUID(move_id))
    assert r_move_user.json()["warehouse"]["id"] == w_a["id"]

    r_moved = client.patch(
        f"/api/v1/users/{move_id}",
        headers=admin_hdr,
        json={"warehouse_code": w_b["warehouse_code"]},
    )
    assert r_moved.status_code == 200, r_moved.text
    assert r_moved.json()["warehouse"]["id"] == w_b["id"]

    # Admin cannot create user on inactive warehouse
    w_inact_res = client.post(
        "/api/v1/warehouses",
        headers=admin_hdr,
        json={"name": f"WH Inactive {run_tag}", "location": "City Z"},
    )
    assert w_inact_res.status_code == 201
    w_inact = w_inact_res.json()
    tracker.warehouse_ids.add(UUID(w_inact["id"]))

    assert (
        client.patch(
            f"/api/v1/warehouses/{w_inact['id']}/status",
            headers=admin_hdr,
            json={"is_active": False},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/v1/users",
            headers=admin_hdr,
            json={
                "name": "Inactive WH User",
                "email": f"inact_wh_{run_tag}@example.com",
                "phone": "9876500077",
                "password": TEST_PASSWORD,
                "role": "STAFF",
                "warehouse_code": w_inact["warehouse_code"],
            },
        ).status_code
        == 400
    )


def test_module3_warehouse_details_field_requirement_check(
    client: TestClient, workflow_env: dict[str, Any]
):
    """PDF Module 3 requires: 'Warehouse name, location and details'."""
    w_a = workflow_env["w_a"]
    assert "details" in w_a, (
        "PDF Module 3 requirement gap: 'details' field is missing from Warehouse model/schema/response."
    )


# =============================================================================
# Module 2: Product Management (Units, Categories, Products, Images)
# =============================================================================


def test_module2_units_categories_products_and_images(
    client: TestClient, workflow_env: dict[str, Any], tracker: TestTracker, run_tag: str
):
    admin_hdr = workflow_env["admin"]["headers"]
    mgr_hdr = workflow_env["mgr_a"]["headers"]
    staff_hdr = workflow_env["staff_a"]["headers"]

    # 1. Fixed 4 units (G, KG, L, UNIT)
    assert client.get("/api/v1/units").status_code == 401
    for hdr in (admin_hdr, mgr_hdr, staff_hdr):
        r_u = client.get("/api/v1/units", headers=hdr)
        assert r_u.status_code == 200
        codes = {item["code"] for item in r_u.json()["items"]}
        assert codes == {"G", "KG", "L", "UNIT"}
    # No POST/PATCH/DELETE on units
    assert client.post("/api/v1/units", headers=admin_hdr, json={}).status_code == 405

    # 2. Categories CRUD + RBAC (Manager may create; Staff may not)
    cat_name = f"TestCat_{run_tag}"
    assert (
        client.post(
            "/api/v1/categories",
            headers=staff_hdr,
            json={"name": cat_name},
        ).status_code
        == 403
    )

    r_cat = client.post(
        "/api/v1/categories",
        headers=admin_hdr,
        json={"name": cat_name, "description": "Temp test category"},
    )
    assert r_cat.status_code == 201
    cat = r_cat.json()
    tracker.category_ids.add(UUID(cat["id"]))

    # Duplicate category name (case-insensitive) -> 409
    assert (
        client.post(
            "/api/v1/categories",
            headers=admin_hdr,
            json={"name": cat_name.lower()},
        ).status_code
        == 409
    )

    # Inactive category cannot be assigned to new product
    cat_inact_res = client.post(
        "/api/v1/categories",
        headers=admin_hdr,
        json={"name": f"InactiveCat_{run_tag}"},
    )
    assert cat_inact_res.status_code == 201
    cat_inact = cat_inact_res.json()
    tracker.category_ids.add(UUID(cat_inact["id"]))
    assert (
        client.patch(
            f"/api/v1/categories/{cat_inact['id']}/status",
            headers=admin_hdr,
            json={"is_active": False},
        ).status_code
        == 200
    )

    # Staff can view; Manager can update categories
    assert client.get(f"/api/v1/categories/{cat['id']}", headers=staff_hdr).status_code == 200
    assert (
        client.patch(
            f"/api/v1/categories/{cat['id']}",
            headers=mgr_hdr,
            json={"description": "Manager update"},
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/v1/categories/{cat['id']}",
            headers=staff_hdr,
            json={"description": "Nope"},
        ).status_code
        == 403
    )

    # 3. Product validations (XOR category, mandatory image files, unit check)
    # No image files -> 422
    assert (
        client.post(
            "/api/v1/products",
            headers=admin_hdr,
            data={
                "sku": f"NOIMG-{run_tag}",
                "name": "No Img",
                "category_id": cat["id"],
                "unit_code": "KG",
                "minimum_stock_threshold": "5",
            },
        ).status_code
        == 422
    )
    # Bad file content-type -> 422 (validated before Cloudinary)
    from fastapi import HTTPException as FastAPIHTTPException

    from app.services import cloudinary_service as _cloud_svc

    class _BadUpload:
        content_type = "text/plain"
        filename = "x.txt"

    with pytest.raises(FastAPIHTTPException) as bad_img:
        _cloud_svc.validate_image_files([_BadUpload()])  # type: ignore[arg-type]
    assert bad_img.value.status_code == 422
    # Both category_id and category_name -> 422
    assert (
        _post_product(
            client,
            admin_hdr,
            sku=f"XOR-{run_tag}",
            name="Xor",
            category_id=cat["id"],
            category_name=cat_name,
            unit_code="KG",
            minimum_stock_threshold="5",
        ).status_code
        == 422
    )
    # Inactive category -> 400
    assert (
        _post_product(
            client,
            admin_hdr,
            sku=f"INACTCAT-{run_tag}",
            name="Inact Cat",
            category_id=cat_inact["id"],
            unit_code="KG",
            minimum_stock_threshold="5",
        ).status_code
        == 400
    )

    # Staff cannot create products; Manager may create
    assert (
        _post_product(
            client,
            staff_hdr,
            sku=f"UNAUTH-{run_tag}",
            name="Unauth",
            category_id=cat["id"],
            unit_code="KG",
            minimum_stock_threshold="5",
        ).status_code
        == 403
    )

    # Create valid product (with 2 images, second one primary)
    sku1 = f"SKU1-{run_tag}"
    r_p1 = _post_product(
        client,
        admin_hdr,
        sku=sku1,
        name=f"Test Flour {run_tag}",
        description="Strict test product",
        category_id=cat["id"],
        unit_code="KG",
        minimum_stock_threshold="10.000",
        price="50.00",
        image_count=2,
        primary_image_index=1,
        mock_urls=[
            "https://res.cloudinary.com/demo/image/upload/v1/a.png",
            "https://res.cloudinary.com/demo/image/upload/v1/b.png",
        ],
    )
    assert r_p1.status_code == 201, r_p1.text
    p1 = r_p1.json()
    tracker.product_ids.add(UUID(p1["id"]))
    assert p1["images"][1]["is_primary"] is True
    assert p1["images"][0]["is_primary"] is False

    # Duplicate SKU (case-insensitive) -> 409
    assert (
        _post_product(
            client,
            admin_hdr,
            sku=sku1.lower(),
            name="Dup SKU",
            category_id=cat["id"],
            unit_code="KG",
            minimum_stock_threshold="1",
        ).status_code
        == 409
    )

    # List search + get-by-id for Staff
    r_search = client.get(f"/api/v1/products?q={sku1}", headers=staff_hdr)
    assert r_search.status_code == 200
    assert any(item["id"] == p1["id"] for item in r_search.json()["items"])
    assert client.get(f"/api/v1/products/{p1['id']}", headers=staff_hdr).status_code == 200

    # Image management: add, switch primary, delete 1, fail deleting last remaining image (409)
    r_add_img = _add_product_images(
        client,
        admin_hdr,
        p1["id"],
        image_count=1,
        set_primary_index=0,
        mock_urls=["https://res.cloudinary.com/demo/image/upload/v1/c.png"],
    )
    assert r_add_img.status_code == 200
    imgs = r_add_img.json()["product"]["images"]
    assert len(imgs) == 3
    assert imgs[2]["is_primary"] is True

    # Delete first two images -> allowed
    with patch(
        "app.services.product_service.cloudinary_service.destroy_by_public_id"
    ):
        for img in imgs[:2]:
            r_del_img = client.delete(
                f"/api/v1/products/{p1['id']}/images/{img['id']}",
                headers=admin_hdr,
            )
            assert r_del_img.status_code == 200
        # Attempt to delete the last remaining image -> 409
        last_img_id = imgs[2]["id"]
        r_del_last = client.delete(
            f"/api/v1/products/{p1['id']}/images/{last_img_id}",
            headers=admin_hdr,
        )
        assert r_del_last.status_code == 409

    # Hard-delete succeeds when product has NO stock & NO transaction history
    r_del_prod = client.delete(f"/api/v1/products/{p1['id']}", headers=admin_hdr)
    assert r_del_prod.status_code == 200
    tracker.product_ids.discard(UUID(p1["id"]))
    assert client.get(f"/api/v1/products/{p1['id']}", headers=admin_hdr).status_code == 404


# =============================================================================
# Modules 4 & 5: Inventory, Transfers, Negative Stock, History, Scoping
# =============================================================================


def test_modules4_and_5_full_stock_and_history_workflow(
    client: TestClient, workflow_env: dict[str, Any], tracker: TestTracker, run_tag: str
):
    admin_hdr = workflow_env["admin"]["headers"]
    mgr_a = workflow_env["mgr_a"]
    mgr_b = workflow_env["mgr_b"]
    staff_a = workflow_env["staff_a"]
    staff_b = workflow_env["staff_b"]
    w_a = workflow_env["w_a"]
    w_b = workflow_env["w_b"]
    wh_a_code = w_a["warehouse_code"]
    wh_b_code = w_b["warehouse_code"]

    # Setup category & 2 products (P_KG threshold=10, P_L threshold=5)
    r_cat = client.post(
        "/api/v1/categories",
        headers=admin_hdr,
        json={"name": f"InvCat_{run_tag}"},
    )
    assert r_cat.status_code == 201
    cat_id = r_cat.json()["id"]
    tracker.category_ids.add(UUID(cat_id))

    sku_kg = f"INV-KG-{run_tag}"
    sku_l = f"INV-L-{run_tag}"

    r_pkg = _post_product(
        client,
        admin_hdr,
        sku=sku_kg,
        name=f"Sugar {run_tag}",
        category_id=cat_id,
        unit_code="KG",
        minimum_stock_threshold="10.000",
        price="45.00",
    )
    assert r_pkg.status_code == 201
    p_kg = r_pkg.json()
    tracker.product_ids.add(UUID(p_kg["id"]))

    r_pl = _post_product(
        client,
        admin_hdr,
        sku=sku_l,
        name=f"Oil {run_tag}",
        category_id=cat_id,
        unit_code="L",
        minimum_stock_threshold="5.000",
        price="150.00",
    )
    assert r_pl.status_code == 201
    p_l = r_pl.json()
    tracker.product_ids.add(UUID(p_l["id"]))

    # 1. Permission & scoping checks on stock writes
    # Staff cannot stock-in, stock-out, adjust, or transfer
    assert (
        client.post(
            "/api/v1/inventories/stock-in",
            headers=staff_a["headers"],
            json={"warehouse_code": wh_a_code, "sku": sku_kg, "quantity": 10},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/inventories/stock-out",
            headers=staff_a["headers"],
            json={"warehouse_code": wh_a_code, "sku": sku_kg, "quantity": 1},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/inventories/adjust",
            headers=staff_a["headers"],
            json={
                "warehouse_code": wh_a_code,
                "sku": sku_kg,
                "quantity_delta": 1,
                "reason": "test",
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/inventories/transfers",
            headers=staff_a["headers"],
            json={
                "source_warehouse_code": wh_a_code,
                "destination_warehouse_code": wh_b_code,
                "items": [{"sku": sku_kg, "quantity": 1}],
            },
        ).status_code
        == 403
    )

    # Staff B is warehouse-scoped (can list own stock; cannot write to W_A)
    assert client.get("/api/v1/inventories", headers=staff_b["headers"]).status_code == 200

    # Manager A cannot stock-in to Warehouse B
    assert (
        client.post(
            "/api/v1/inventories/stock-in",
            headers=mgr_a["headers"],
            json={"warehouse_code": wh_b_code, "sku": sku_kg, "quantity": 10},
        ).status_code
        == 403
    )

    # 2. Stock-in validation (XOR product_id/sku, qty > 0)
    assert (
        client.post(
            "/api/v1/inventories/stock-in",
            headers=mgr_a["headers"],
            json={"warehouse_code": wh_a_code, "sku": sku_kg, "quantity": 0},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/inventories/stock-in",
            headers=mgr_a["headers"],
            json={
                "warehouse_code": wh_a_code,
                "product_id": p_kg["id"],
                "sku": sku_kg,
                "quantity": 5,
            },
        ).status_code
        == 422
    )

    # 3. Manager A performs Stock-In: +25 KG of p_kg, +12 L of p_l
    r_in1 = client.post(
        "/api/v1/inventories/stock-in",
        headers=mgr_a["headers"],
        json={"warehouse_code": wh_a_code, "sku": sku_kg, "quantity": "25.000", "notes": "PO-101"},
    )
    assert r_in1.status_code == 201, r_in1.text
    in1 = r_in1.json()
    assert Decimal(in1["inventory"]["current_stock"]) == Decimal("25.000")
    assert in1["reference_number"].startswith("IN-")
    inv_kg_id = in1["inventory"]["id"]
    tx_in1_id = in1["transaction_id"]

    r_in2 = client.post(
        "/api/v1/inventories/stock-in",
        headers=mgr_a["headers"],
        json={"warehouse_code": wh_a_code, "product_id": p_l["id"], "quantity": "12.000"},
    )
    assert r_in2.status_code == 201

    # Product unit_code cannot be changed while stock > 0 (409)
    assert (
        client.patch(
            f"/api/v1/products/{p_kg['id']}",
            headers=admin_hdr,
            json={"unit_code": "G"},
        ).status_code
        == 409
    )
    # Product cannot be hard-deleted while stock/history exists (409)
    assert client.delete(f"/api/v1/products/{p_kg['id']}", headers=admin_hdr).status_code == 409

    # 4. Stock-Out: -10 KG -> leaves 15 KG; attempt -20 KG -> 409 negative stock blocked
    r_out1 = client.post(
        "/api/v1/inventories/stock-out",
        headers=mgr_a["headers"],
        json={"warehouse_code": wh_a_code, "sku": sku_kg, "quantity": "10.000", "notes": "SO-1"},
    )
    assert r_out1.status_code == 200
    assert Decimal(r_out1.json()["inventory"]["current_stock"]) == Decimal("15.000")

    r_out_neg = client.post(
        "/api/v1/inventories/stock-out",
        headers=mgr_a["headers"],
        json={"warehouse_code": wh_a_code, "sku": sku_kg, "quantity": "20.000"},
    )
    assert r_out_neg.status_code == 409
    assert "Currently available stock" in r_out_neg.json()["detail"]

    # 5. Stock Adjustment: requires reason & non-zero delta; blocks negative
    assert (
        client.post(
            "/api/v1/inventories/adjust",
            headers=mgr_a["headers"],
            json={"warehouse_code": wh_a_code, "sku": sku_kg, "quantity_delta": "0", "reason": "zero"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/inventories/adjust",
            headers=mgr_a["headers"],
            json={"warehouse_code": wh_a_code, "sku": sku_kg, "quantity_delta": "-1", "reason": "  "},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/inventories/adjust",
            headers=mgr_a["headers"],
            json={"warehouse_code": wh_a_code, "sku": sku_kg, "quantity_delta": "-99", "reason": "bad"},
        ).status_code
        == 409
    )
    # Adjust -5.000 -> current_stock becomes 10.000 (exact threshold 10.000!)
    r_adj = client.post(
        "/api/v1/inventories/adjust",
        headers=mgr_a["headers"],
        json={
            "warehouse_code": wh_a_code,
            "sku": sku_kg,
            "quantity_delta": "-5.000",
            "reason": "Damaged bags",
        },
    )
    assert r_adj.status_code == 200
    assert Decimal(r_adj.json()["inventory"]["current_stock"]) == Decimal("10.000")

    # 6. Multi-product Stock Transfer (W_A -> W_B)
    # Same warehouse transfer -> 422
    assert (
        client.post(
            "/api/v1/inventories/transfers",
            headers=mgr_a["headers"],
            json={
                "source_warehouse_code": wh_a_code,
                "destination_warehouse_code": wh_a_code,
                "items": [{"sku": sku_kg, "quantity": "1"}],
            },
        ).status_code
        == 422
    )
    # Manager A cannot transfer FROM Warehouse B
    assert (
        client.post(
            "/api/v1/inventories/transfers",
            headers=mgr_a["headers"],
            json={
                "source_warehouse_code": wh_b_code,
                "destination_warehouse_code": wh_a_code,
                "items": [{"sku": sku_kg, "quantity": "1"}],
            },
        ).status_code
        == 403
    )
    # Atomic failure: item 1 has enough (2 KG <= 10), item 2 exceeds stock (999 L > 12) -> 409, NOTHING deducted!
    r_trf_fail = client.post(
        "/api/v1/inventories/transfers",
        headers=mgr_a["headers"],
        json={
            "source_warehouse_code": wh_a_code,
            "destination_warehouse_code": wh_b_code,
            "reason": "Should rollback",
            "items": [
                {"sku": sku_kg, "quantity": "2.000"},
                {"sku": sku_l, "quantity": "999.000"},
            ],
        },
    )
    assert r_trf_fail.status_code == 409
    assert Decimal(client.get(f"/api/v1/inventories/{inv_kg_id}", headers=mgr_a["headers"]).json()["current_stock"]) == Decimal("10.000")

    # Valid multi-item transfer: 4.000 KG of p_kg, 3.000 L of p_l
    r_trf = client.post(
        "/api/v1/inventories/transfers",
        headers=mgr_a["headers"],
        json={
            "source_warehouse_code": wh_a_code,
            "destination_warehouse_code": wh_b_code,
            "reason": "Rebalance stock",
            "items": [
                {"sku": sku_kg, "quantity": "4.000"},
                {"sku": sku_l, "quantity": "3.000"},
            ],
        },
    )
    assert r_trf.status_code == 201, r_trf.text
    trf = r_trf.json()
    tracker.transfer_ids.add(UUID(trf["id"]))
    assert trf["reference_number"].startswith("TRF-")
    assert len(trf["items"]) == 2

    # Verify post-transfer balances:
    # W_A: p_kg = 6.000 (< threshold 10 -> low stock!), p_l = 9.000
    # W_B: p_kg = 4.000 (< threshold 10 -> low stock!), p_l = 3.000 (< threshold 5 -> low stock!)
    r_wh_a_inv = client.get(f"/api/v1/warehouses/{w_a['id']}/inventories", headers=staff_a["headers"])
    assert r_wh_a_inv.status_code == 200
    by_sku_a = {row["sku"]: row for row in r_wh_a_inv.json()["items"]}
    assert Decimal(by_sku_a[sku_kg]["current_stock"]) == Decimal("6.000")
    assert by_sku_a[sku_kg]["is_low_stock"] is True
    assert Decimal(by_sku_a[sku_l]["current_stock"]) == Decimal("9.000")
    assert by_sku_a[sku_l]["is_low_stock"] is False

    # Staff A cannot view W_B inventories
    assert client.get(f"/api/v1/warehouses/{w_b['id']}/inventories", headers=staff_a["headers"]).status_code == 403
    assert client.get(f"/api/v1/inventories?warehouse_code={wh_b_code}", headers=mgr_a["headers"]).status_code == 403

    # Both Manager A (source) and Manager B (destination) can view the transfer
    assert client.get(f"/api/v1/inventories/transfers/{trf['id']}", headers=mgr_a["headers"]).status_code == 200
    assert client.get(f"/api/v1/inventories/transfers/{trf['id']}", headers=mgr_b["headers"]).status_code == 200

    # 7. Inactive product/warehouse blocks stock operations
    assert (
        client.patch(
            f"/api/v1/products/{p_l['id']}/status",
            headers=admin_hdr,
            json={"is_active": False},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/v1/inventories/stock-in",
            headers=mgr_a["headers"],
            json={"warehouse_code": wh_a_code, "sku": sku_l, "quantity": "1"},
        ).status_code
        == 400
    )

    # 8. Module 5: Transaction History verification
    r_txs = client.get(
        f"/api/v1/inventory-transactions?warehouse_code={wh_a_code}&q={sku_kg}",
        headers=staff_a["headers"],
    )
    assert r_txs.status_code == 200
    txs = r_txs.json()["items"]
    # Should have: TRANSFER OUT (-4), ADJUSTMENT (-5), OUT (-10), IN (+25)
    assert len(txs) == 4
    types_seen = [t["transaction_type"] for t in txs]
    assert set(types_seen) == {"IN", "OUT", "ADJUSTMENT", "TRANSFER"}

    # Check exact before/after/delta on each
    by_type = {t["transaction_type"]: t for t in txs}
    assert Decimal(by_type["IN"]["quantity_before"]) == Decimal("0.000")
    assert Decimal(by_type["IN"]["quantity_after"]) == Decimal("25.000")
    assert Decimal(by_type["IN"]["quantity_delta"]) == Decimal("25.000")
    assert Decimal(by_type["OUT"]["quantity_before"]) == Decimal("25.000")
    assert Decimal(by_type["OUT"]["quantity_after"]) == Decimal("15.000")
    assert Decimal(by_type["ADJUSTMENT"]["quantity_before"]) == Decimal("15.000")
    assert Decimal(by_type["ADJUSTMENT"]["quantity_after"]) == Decimal("10.000")
    assert Decimal(by_type["TRANSFER"]["quantity_before"]) == Decimal("10.000")
    assert Decimal(by_type["TRANSFER"]["quantity_after"]) == Decimal("6.000")
    assert by_type["TRANSFER"]["transfer_direction"] == "OUT"
    assert by_type["TRANSFER"]["transfer_id"] == trf["id"]

    # Check destination transfer leg in W_B via Admin + transfer_id filter
    r_trf_legs = client.get(
        f"/api/v1/inventory-transactions?transfer_id={trf['id']}",
        headers=admin_hdr,
    )
    assert r_trf_legs.status_code == 200
    assert r_trf_legs.json()["total"] == 4  # 2 products * (OUT + IN)

    # Scoping & immutability on transactions
    assert (
        client.get(
            f"/api/v1/inventory-transactions?warehouse_code={wh_b_code}",
            headers=mgr_a["headers"],
        ).status_code
        == 403
    )
    assert client.get(f"/api/v1/inventory-transactions/{tx_in1_id}", headers=mgr_b["headers"]).status_code == 404
    assert client.get(f"/api/v1/inventory-transactions/{tx_in1_id}", headers=staff_a["headers"]).status_code == 200
    assert (
        client.get(
            "/api/v1/inventory-transactions?transaction_type=INVALID",
            headers=admin_hdr,
        ).status_code
        == 422
    )
    # Date filter
    today_str = date.today().isoformat()
    r_date = client.get(
        f"/api/v1/inventory-transactions?date_from={today_str}&date_to={today_str}&q={sku_kg}",
        headers=admin_hdr,
    )
    assert r_date.status_code == 200
    assert r_date.json()["total"] >= 5

    # Append-only: no PATCH/PUT/DELETE on transactions
    assert client.delete(f"/api/v1/inventory-transactions/{tx_in1_id}", headers=admin_hdr).status_code == 405
    assert client.patch(f"/api/v1/inventory-transactions/{tx_in1_id}", headers=admin_hdr, json={}).status_code == 405


def test_pdf_low_stock_reaches_or_falls_below_check(
    client: TestClient, workflow_env: dict[str, Any], tracker: TestTracker, run_tag: str
):
    """PDF Page 3: 'Whenever the available stock in a warehouse reaches or falls below
    the configured minimum stock quantity, display a warning indicator...'
    """
    admin_hdr = workflow_env["admin"]["headers"]
    wh_code = workflow_env["w_a"]["warehouse_code"]

    r_cat = client.post(
        "/api/v1/categories",
        headers=admin_hdr,
        json={"name": f"LowEdgeCat_{run_tag}"},
    )
    assert r_cat.status_code == 201
    cat_id = r_cat.json()["id"]
    tracker.category_ids.add(UUID(cat_id))

    sku = f"LOWEDGE-{run_tag}"
    r_p = _post_product(
        client,
        admin_hdr,
        sku=sku,
        name=f"Low Edge {run_tag}",
        category_id=cat_id,
        unit_code="UNIT",
        minimum_stock_threshold="10.000",
    )
    assert r_p.status_code == 201
    tracker.product_ids.add(UUID(r_p.json()["id"]))

    # Stock-in exact threshold quantity (10.000 == 10.000)
    r_in = client.post(
        "/api/v1/inventories/stock-in",
        headers=admin_hdr,
        json={"warehouse_code": wh_code, "sku": sku, "quantity": "10.000"},
    )
    assert r_in.status_code == 201
    inv_row = r_in.json()["inventory"]
    assert inv_row["is_low_stock"] is True, (
        "PDF requirement mismatch: current_stock == minimum_stock_threshold (10 == 10) "
        "returned is_low_stock=False (code uses '<' instead of '<=')."
    )


def test_drive_url_normalize():
    from app.services.cloudinary_service import normalize_image_source_url

    view = "https://drive.google.com/file/d/abc123XYZ/view?usp=sharing"
    assert normalize_image_source_url(view) == (
        "https://drive.google.com/uc?export=download&id=abc123XYZ"
    )
    open_link = "https://drive.google.com/open?id=abc123XYZ"
    assert normalize_image_source_url(open_link) == (
        "https://drive.google.com/uc?export=download&id=abc123XYZ"
    )
    direct = "https://cdn.example.com/a.png"
    assert normalize_image_source_url(direct) == direct


def test_product_csv_import_export(
    client: TestClient,
    bootstrap_admin: dict[str, Any],
    tracker: TestTracker,
    run_tag: str,
):
    """CSV import re-hosts remote URLs onto Cloudinary; export writes CDN URLs."""
    from app.services.cloudinary_service import UploadedImage

    admin_hdr = _auth_header(bootstrap_admin["access_token"])
    sku1 = f"CSV1-{run_tag}"
    sku2 = f"CSV2-{run_tag}"
    cat_name = f"CsvCat_{run_tag}"

    r_cat = client.post(
        "/api/v1/categories",
        headers=admin_hdr,
        json={"name": cat_name},
    )
    assert r_cat.status_code == 201
    tracker.category_ids.add(UUID(r_cat.json()["id"]))

    csv_body = (
        "sku,name,description,category_name,unit_code,minimum_stock_threshold,"
        "price,image_url,image_url_2,image_url_3\n"
        f"{sku1},Csv Product One,,{cat_name},KG,5,10.50,"
        "https://drive.google.com/file/d/fileOne/view,,\n"
        f"{sku2},Csv Product Two,desc,{cat_name},UNIT,1,20.00,"
        "https://cdn.example.com/a.png,https://cdn.example.com/b.png,\n"
    )

    upload_calls: list[str] = []

    def _fake_from_url(url: str, *, index: int = 0) -> UploadedImage:
        upload_calls.append(url)
        token = f"{len(upload_calls)}"
        return UploadedImage(
            url=f"https://res.cloudinary.com/demo/image/upload/v1/csv_{token}.png",
            public_id=f"inventory_works/products/csv_{token}",
        )

    with (
        patch(
            "app.services.product_csv_service.cloudinary_service.upload_image_from_url",
            side_effect=_fake_from_url,
        ),
        patch(
            "app.services.product_csv_service.cloudinary_service.destroy_by_public_id",
        ),
    ):
        r_imp = client.post(
            "/api/v1/products/import",
            headers=admin_hdr,
            files={"file": ("products.csv", csv_body.encode("utf-8"), "text/csv")},
        )
        assert r_imp.status_code == 201, r_imp.text
        body = r_imp.json()
        assert body["created"] == 2
        assert len(upload_calls) == 3
        assert "drive.google.com/file/d/fileOne" in upload_calls[0]

        product_id_by_sku = {}
        for item in body["items"]:
            tracker.product_ids.add(UUID(item["id"]))
            product_id_by_sku[item["sku"]] = item["id"]
            assert item["primary_image_url"].startswith(
                "https://res.cloudinary.com/"
            )
            assert "drive.google.com" not in item["primary_image_url"]

        r_get = client.get(
            f"/api/v1/products/{product_id_by_sku[sku1]}",
            headers=admin_hdr,
        )
        assert r_get.status_code == 200
        imgs = r_get.json()["images"]
        assert len(imgs) == 1
        assert imgs[0]["image_url"].startswith("https://res.cloudinary.com/")

        r_exp = client.get(
            f"/api/v1/products/export.csv?q={run_tag}",
            headers=admin_hdr,
        )
        assert r_exp.status_code == 200
        assert "text/csv" in r_exp.headers.get("content-type", "")
        assert sku1 in r_exp.text
        assert "res.cloudinary.com" in r_exp.text
        assert "drive.google.com" not in r_exp.text


def test_product_csv_import_rejects_bad_row_all_or_nothing(
    client: TestClient,
    bootstrap_admin: dict[str, Any],
    tracker: TestTracker,
    run_tag: str,
):
    admin_hdr = _auth_header(bootstrap_admin["access_token"])
    good_sku = f"CSVGOOD-{run_tag}"
    bad_sku = f"CSVBAD-{run_tag}"
    cat_name = f"CsvBadCat_{run_tag}"

    r_cat = client.post(
        "/api/v1/categories",
        headers=admin_hdr,
        json={"name": cat_name},
    )
    assert r_cat.status_code == 201
    tracker.category_ids.add(UUID(r_cat.json()["id"]))

    csv_body = (
        "sku,name,description,category_name,unit_code,minimum_stock_threshold,"
        "price,image_url,image_url_2,image_url_3\n"
        f"{good_sku},Good,,{cat_name},KG,5,10.00,https://cdn.example.com/a.png,,\n"
        f"{bad_sku},Bad,,{cat_name},NOPE,5,10.00,https://cdn.example.com/b.png,,\n"
    )

    r_imp = client.post(
        "/api/v1/products/import",
        headers=admin_hdr,
        files={"file": ("bad.csv", csv_body.encode("utf-8"), "text/csv")},
    )
    assert r_imp.status_code == 422
    data = r_imp.json()
    assert data["errors"]
    assert any("unit_code" in e["detail"] for e in data["errors"])

    r_missing = client.get(f"/api/v1/products?q={good_sku}", headers=admin_hdr)
    assert r_missing.status_code == 200
    assert r_missing.json()["total"] == 0

    # Duplicate SKU in file → abort.
    dup_csv = (
        "sku,name,description,category_name,unit_code,minimum_stock_threshold,"
        "price,image_url,image_url_2,image_url_3\n"
        f"DUP-{run_tag},One,,{cat_name},KG,1,9.00,https://cdn.example.com/a.png,,\n"
        f"DUP-{run_tag},Two,,{cat_name},KG,1,9.00,https://cdn.example.com/b.png,,\n"
    )
    r_dup = client.post(
        "/api/v1/products/import",
        headers=admin_hdr,
        files={"file": ("dup.csv", dup_csv.encode("utf-8"), "text/csv")},
    )
    assert r_dup.status_code == 422
    assert any("Duplicate SKU" in e["detail"] for e in r_dup.json()["errors"])


def test_notifications_stock_and_low_stock_permissions(
    client: TestClient,
    workflow_env: dict[str, Any],
    tracker: TestTracker,
    run_tag: str,
):
    """STOCK_* → Admin only; LOW_STOCK → Admin + Manager; Staff 403; REST alerts gone."""
    admin_hdr = workflow_env["admin"]["headers"]
    mgr_hdr = workflow_env["mgr_a"]["headers"]
    staff_hdr = workflow_env["staff_a"]["headers"]
    wh_code = workflow_env["w_a"]["warehouse_code"]

    # Old alert inbox removed.
    assert client.get("/api/v1/stock-alerts", headers=admin_hdr).status_code == 404

    r_cat = client.post(
        "/api/v1/categories",
        headers=admin_hdr,
        json={"name": f"NotifCat_{run_tag}"},
    )
    assert r_cat.status_code == 201
    cat_id = r_cat.json()["id"]
    tracker.category_ids.add(UUID(cat_id))

    sku = f"NOTIF-{run_tag}"
    r_p = _post_product(
        client,
        admin_hdr,
        sku=sku,
        name=f"Notif Product {run_tag}",
        category_id=cat_id,
        unit_code="KG",
        minimum_stock_threshold="10",
    )
    assert r_p.status_code == 201
    product_id = UUID(r_p.json()["id"])
    tracker.product_ids.add(product_id)

    # Stock-in above threshold → STOCK_IN for Admin, no LOW_STOCK.
    r_in = client.post(
        "/api/v1/inventories/stock-in",
        headers=admin_hdr,
        json={"warehouse_code": wh_code, "sku": sku, "quantity": "20"},
    )
    assert r_in.status_code == 201

    r_admin_list = client.get("/api/v1/notifications", headers=admin_hdr)
    assert r_admin_list.status_code == 200
    admin_items = r_admin_list.json()["items"]
    assert any(
        i["event_type"] == "STOCK_IN"
        and sku in i["title"]
        and wh_code in i["title"]
        and i.get("product_sku") == sku
        and i.get("warehouse_code") == wh_code
        and i.get("product_name")
        and i.get("warehouse_name")
        and "sku" not in i["payload"]
        and "product_name" not in i["payload"]
        for i in admin_items
    )

    r_mgr_list = client.get("/api/v1/notifications", headers=mgr_hdr)
    assert r_mgr_list.status_code == 200
    assert all(i["event_type"] != "STOCK_IN" for i in r_mgr_list.json()["items"])

    # Drop below threshold → STOCK_OUT (Admin) + LOW_STOCK (Admin + Manager).
    r_out = client.post(
        "/api/v1/inventories/stock-out",
        headers=admin_hdr,
        json={"warehouse_code": wh_code, "sku": sku, "quantity": "12"},
    )
    assert r_out.status_code == 200

    admin_after = client.get(
        "/api/v1/notifications?unread_only=true",
        headers=admin_hdr,
    ).json()["items"]
    assert any(i["event_type"] == "STOCK_OUT" for i in admin_after)
    low_admin = next(i for i in admin_after if i["event_type"] == "LOW_STOCK")
    assert sku in low_admin["title"]
    assert wh_code in low_admin["title"]
    assert low_admin["payload"]["target"]["screen"] == "low_stock"
    assert low_admin["product_id"] == str(product_id)
    assert low_admin["product_sku"] == sku
    assert low_admin["product_name"]
    assert low_admin["warehouse_code"] == wh_code
    assert low_admin["warehouse_name"]
    assert "product_id" not in low_admin["payload"]["target"]
    assert "warehouse_id" not in low_admin["payload"]["target"]
    assert "product_name" not in low_admin["payload"]
    assert "warehouse_name" not in low_admin["payload"]
    assert "sku" not in low_admin["payload"]
    assert low_admin["payload"]["alert_status"] == "ACTIVE"
    assert "stock_alert_id" in low_admin["payload"]
    low_notif_id = low_admin["id"]

    # Operation filter: LOW_STOCK only / STOCK_OUT only.
    r_filt_low = client.get(
        "/api/v1/notifications?event_type=LOW_STOCK",
        headers=admin_hdr,
    )
    assert r_filt_low.status_code == 200
    assert r_filt_low.json()["items"]
    assert all(i["event_type"] == "LOW_STOCK" for i in r_filt_low.json()["items"])
    r_filt_out = client.get(
        "/api/v1/notifications?event_type=STOCK_OUT",
        headers=admin_hdr,
    )
    assert r_filt_out.status_code == 200
    assert all(i["event_type"] == "STOCK_OUT" for i in r_filt_out.json()["items"])
    r_filt_active = client.get(
        "/api/v1/notifications?alert_status=ACTIVE",
        headers=admin_hdr,
    )
    assert r_filt_active.status_code == 200
    assert all(
        i["event_type"] == "LOW_STOCK"
        and (i["payload"].get("alert_status") or "ACTIVE") == "ACTIVE"
        for i in r_filt_active.json()["items"]
    )

    mgr_after = client.get("/api/v1/notifications", headers=mgr_hdr).json()["items"]
    assert any(
        i["event_type"] == "LOW_STOCK"
        and (i.get("product_sku") == sku or sku in i["title"])
        for i in mgr_after
    )
    assert all(i["event_type"] != "STOCK_OUT" for i in mgr_after)

    # Still low: another out → STOCK_OUT only, no duplicate LOW_STOCK; qty refreshes on same card.
    low_before = sum(1 for i in admin_after if i["event_type"] == "LOW_STOCK")
    r_out2 = client.post(
        "/api/v1/inventories/stock-out",
        headers=admin_hdr,
        json={"warehouse_code": wh_code, "sku": sku, "quantity": "1"},
    )
    assert r_out2.status_code == 200
    admin_again = client.get("/api/v1/notifications", headers=admin_hdr).json()["items"]
    low_after = sum(1 for i in admin_again if i["event_type"] == "LOW_STOCK")
    assert low_after == low_before
    low_refreshed = next(i for i in admin_again if i["id"] == low_notif_id)
    assert low_refreshed["payload"]["alert_status"] == "ACTIVE"
    assert Decimal(str(low_refreshed["payload"]["current_stock"])) == Decimal("7")

    # Stock-in above threshold → same LOW_STOCK card flips to RESOLVED (no new low row).
    r_recover = client.post(
        "/api/v1/inventories/stock-in",
        headers=admin_hdr,
        json={"warehouse_code": wh_code, "sku": sku, "quantity": "20"},
    )
    assert r_recover.status_code == 201
    admin_resolved = client.get("/api/v1/notifications", headers=admin_hdr).json()["items"]
    low_rows = [i for i in admin_resolved if i["event_type"] == "LOW_STOCK"]
    assert len(low_rows) == low_before
    resolved = next(i for i in low_rows if i["id"] == low_notif_id)
    assert resolved["payload"]["alert_status"] == "RESOLVED"
    assert resolved["payload"].get("resolved_at")
    assert "Resolved" in resolved["title"]

    mgr_resolved = client.get("/api/v1/notifications", headers=mgr_hdr).json()["items"]
    assert any(
        i["event_type"] == "LOW_STOCK"
        and i["payload"].get("alert_status") == "RESOLVED"
        and (i.get("product_sku") == sku or sku in i["title"])
        for i in mgr_resolved
    )
    r_filt_resolved = client.get(
        "/api/v1/notifications?alert_status=RESOLVED",
        headers=admin_hdr,
    )
    assert r_filt_resolved.status_code == 200
    assert any(i["id"] == low_notif_id for i in r_filt_resolved.json()["items"])

    # Mark one + read-all.
    r_read = client.post(
        f"/api/v1/notifications/{low_notif_id}/read",
        headers=admin_hdr,
    )
    assert r_read.status_code == 200
    assert r_read.json()["notification"]["is_read"] is True

    r_all = client.post("/api/v1/notifications/read-all", headers=admin_hdr)
    assert r_all.status_code == 200
    assert r_all.json()["updated"] >= 0

    # Staff cannot list notifications.
    assert client.get("/api/v1/notifications", headers=staff_hdr).status_code == 403


def test_stock_mutation_idempotency_key(
    client: TestClient, workflow_env: dict[str, Any], tracker: TestTracker, run_tag: str
):
    """Optional Idempotency-Key: replay same body; 409 on different body; no-key still doubles."""
    admin_hdr = workflow_env["admin"]["headers"]
    mgr = workflow_env["mgr_a"]
    wh_code = workflow_env["w_a"]["warehouse_code"]

    r_cat = client.post(
        "/api/v1/categories",
        headers=admin_hdr,
        json={"name": f"IdemCat_{run_tag}"},
    )
    assert r_cat.status_code == 201
    cat_id = r_cat.json()["id"]
    tracker.category_ids.add(UUID(cat_id))

    sku = f"IDEM-{run_tag}"
    r_p = _post_product(
        client,
        admin_hdr,
        sku=sku,
        name=f"Idem Product {run_tag}",
        category_id=cat_id,
        unit_code="UNIT",
        minimum_stock_threshold="5.000",
        price="10.00",
    )
    assert r_p.status_code == 201
    tracker.product_ids.add(UUID(r_p.json()["id"]))

    body = {
        "warehouse_code": wh_code,
        "sku": sku,
        "quantity": "7.000",
        "notes": "idem-po",
    }
    key = f"idem-key-{run_tag}-001"
    headers = {**mgr["headers"], "Idempotency-Key": key}

    r1 = client.post("/api/v1/inventories/stock-in", headers=headers, json=body)
    assert r1.status_code == 201, r1.text
    first = r1.json()
    assert Decimal(first["inventory"]["current_stock"]) == Decimal("7.000")
    assert r1.headers.get("Idempotency-Replayed") is None

    r2 = client.post("/api/v1/inventories/stock-in", headers=headers, json=body)
    assert r2.status_code == 201, r2.text
    assert r2.headers.get("Idempotency-Replayed") == "true"
    second = r2.json()
    assert second["reference_number"] == first["reference_number"]
    assert second["transaction_id"] == first["transaction_id"]
    assert Decimal(second["inventory"]["current_stock"]) == Decimal("7.000")

    r_conflict = client.post(
        "/api/v1/inventories/stock-in",
        headers=headers,
        json={**body, "quantity": "9.000"},
    )
    assert r_conflict.status_code == 409
    assert "different request body" in r_conflict.json()["detail"].lower()

    # Stock still 7 after conflict
    r_list = client.get(
        f"/api/v1/inventories?warehouse_code={wh_code}&q={sku}",
        headers=mgr["headers"],
    )
    assert r_list.status_code == 200
    items = r_list.json()["items"]
    assert len(items) == 1
    assert Decimal(items[0]["current_stock"]) == Decimal("7.000")

    # Without key, a second post still mutates (optional header).
    r3 = client.post(
        "/api/v1/inventories/stock-in",
        headers=mgr["headers"],
        json={**body, "quantity": "3.000", "notes": "no-key"},
    )
    assert r3.status_code == 201
    assert Decimal(r3.json()["inventory"]["current_stock"]) == Decimal("10.000")

    # Another user may reuse the same key string independently.
    admin_key_headers = {**admin_hdr, "Idempotency-Key": key}
    r_admin = client.post(
        "/api/v1/inventories/stock-in",
        headers=admin_key_headers,
        json={**body, "quantity": "1.000", "notes": "admin-same-key"},
    )
    assert r_admin.status_code == 201, r_admin.text
    assert Decimal(r_admin.json()["inventory"]["current_stock"]) == Decimal("11.000")
