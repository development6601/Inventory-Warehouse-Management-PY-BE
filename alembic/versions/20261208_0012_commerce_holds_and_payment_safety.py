"""Commerce soft holds, cart version, payment needs_refund, webhook lease.

Revision ID: 20261208_0012
Revises: 20261207_0011
Create Date: 2026-12-08
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261208_0012"
down_revision: Union[str, Sequence[str], None] = "20261207_0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "inventories",
        sa.Column(
            "reserved_qty",
            sa.Numeric(14, 3),
            nullable=False,
            server_default="0",
        ),
    )
    op.create_check_constraint(
        "ck_inventories_reserved_qty_non_negative",
        "inventories",
        "reserved_qty >= 0",
    )
    op.create_check_constraint(
        "ck_inventories_reserved_lte_stock",
        "inventories",
        "reserved_qty <= current_stock",
    )

    op.add_column(
        "orders",
        sa.Column(
            "hold_expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.add_column(
        "orders",
        sa.Column(
            "hold_status",
            sa.String(32),
            nullable=False,
            server_default="NONE",
        ),
    )
    op.add_column(
        "orders",
        sa.Column(
            "cart_version",
            sa.Integer(),
            nullable=True,
        ),
    )
    op.add_column(
        "orders",
        sa.Column(
            "cart_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.create_index("ix_orders_hold_expires_at", "orders", ["hold_expires_at"])

    op.add_column(
        "carts",
        sa.Column(
            "version",
            sa.Integer(),
            nullable=False,
            server_default="1",
        ),
    )

    op.add_column(
        "payments",
        sa.Column(
            "needs_refund",
            sa.Boolean(),
            nullable=False,
            server_default="false",
        ),
    )
    op.add_column(
        "payments",
        sa.Column(
            "refund_status",
            sa.String(32),
            nullable=False,
            server_default="NONE",
        ),
    )

    op.add_column(
        "stripe_webhook_events",
        sa.Column(
            "processing_started_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.add_column(
        "stripe_webhook_events",
        sa.Column(
            "lease_owner",
            sa.String(64),
            nullable=True,
        ),
    )
    op.add_column(
        "stripe_webhook_events",
        sa.Column(
            "last_error",
            sa.Text(),
            nullable=True,
        ),
    )

    op.create_table(
        "order_hold_lines",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("inventory_id", sa.Uuid(), nullable=False),
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("qty", sa.Numeric(14, 3), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("qty > 0", name="ck_order_hold_lines_qty_positive"),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["inventory_id"], ["inventories.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["warehouse_id"], ["warehouses.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_order_hold_lines_order_id", "order_hold_lines", ["order_id"])
    op.create_index(
        "ix_order_hold_lines_inventory_status",
        "order_hold_lines",
        ["inventory_id", "status"],
    )
    op.create_index(
        "uq_order_hold_lines_active_order_inventory",
        "order_hold_lines",
        ["order_id", "inventory_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_order_hold_lines_active_order_inventory",
        table_name="order_hold_lines",
    )
    op.drop_index("ix_order_hold_lines_inventory_status", table_name="order_hold_lines")
    op.drop_index("ix_order_hold_lines_order_id", table_name="order_hold_lines")
    op.drop_table("order_hold_lines")

    op.drop_column("stripe_webhook_events", "last_error")
    op.drop_column("stripe_webhook_events", "lease_owner")
    op.drop_column("stripe_webhook_events", "processing_started_at")

    op.drop_column("payments", "refund_status")
    op.drop_column("payments", "needs_refund")

    op.drop_column("carts", "version")

    op.drop_index("ix_orders_hold_expires_at", table_name="orders")
    op.drop_column("orders", "cart_snapshot")
    op.drop_column("orders", "cart_version")
    op.drop_column("orders", "hold_status")
    op.drop_column("orders", "hold_expires_at")

    op.drop_constraint("ck_inventories_reserved_lte_stock", "inventories", type_="check")
    op.drop_constraint(
        "ck_inventories_reserved_qty_non_negative", "inventories", type_="check"
    )
    op.drop_column("inventories", "reserved_qty")
