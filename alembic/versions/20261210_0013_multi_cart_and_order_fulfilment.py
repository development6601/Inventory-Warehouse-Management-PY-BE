"""Multi-warehouse carts + order fulfilment timestamps.

Revision ID: 20261210_0013
Revises: 20261208_0012
Create Date: 2026-12-10
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261210_0013"
down_revision: Union[str, Sequence[str], None] = "20261208_0012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "customers",
        sa.Column("active_warehouse_id", sa.Uuid(), nullable=True),
    )
    op.create_index(
        "ix_customers_active_warehouse_id",
        "customers",
        ["active_warehouse_id"],
    )
    op.create_foreign_key(
        "fk_customers_active_warehouse_id_warehouses",
        "customers",
        "warehouses",
        ["active_warehouse_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # Point each customer at their existing single cart warehouse (if any).
    op.execute(
        """
        UPDATE customers AS c
        SET active_warehouse_id = carts.warehouse_id
        FROM carts
        WHERE carts.customer_id = c.id
          AND c.active_warehouse_id IS NULL
        """
    )

    # Drop one-cart-per-customer unique; allow one cart per warehouse.
    op.drop_constraint("carts_customer_id_key", "carts", type_="unique")
    op.create_index("ix_carts_customer_id", "carts", ["customer_id"])
    op.create_unique_constraint(
        "uq_carts_customer_warehouse",
        "carts",
        ["customer_id", "warehouse_id"],
    )

    op.add_column(
        "orders",
        sa.Column("prepared_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "orders",
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "orders",
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
    )

    # Legacy unused constant; map any rows if somehow present.
    op.execute(
        "UPDATE orders SET status = 'DELIVERED' WHERE status = 'FULFILLED'"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE orders SET status = 'FULFILLED' WHERE status = 'DELIVERED'"
    )
    op.drop_column("orders", "delivered_at")
    op.drop_column("orders", "dispatched_at")
    op.drop_column("orders", "prepared_at")

    op.drop_constraint("uq_carts_customer_warehouse", "carts", type_="unique")
    op.drop_index("ix_carts_customer_id", table_name="carts")
    # Downgrade assumes at most one cart per customer (Task 1 data).
    op.create_unique_constraint("carts_customer_id_key", "carts", ["customer_id"])

    op.drop_constraint(
        "fk_customers_active_warehouse_id_warehouses",
        "customers",
        type_="foreignkey",
    )
    op.drop_index("ix_customers_active_warehouse_id", table_name="customers")
    op.drop_column("customers", "active_warehouse_id")
