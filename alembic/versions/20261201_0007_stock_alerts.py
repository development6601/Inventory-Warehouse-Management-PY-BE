"""module 6 stock_alerts table

Revision ID: 20261201_0007
Revises: 20261130_0006
Create Date: 2026-12-01
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261201_0007"
down_revision: Union[str, Sequence[str], None] = "20261130_0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "stock_alerts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("current_quantity", sa.Numeric(14, 3), nullable=False),
        sa.Column("minimum_stock_threshold", sa.Numeric(14, 3), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("triggered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'RESOLVED')",
            name="ck_stock_alerts_status",
        ),
        sa.CheckConstraint(
            "current_quantity >= 0",
            name="ck_stock_alerts_current_quantity_non_negative",
        ),
        sa.CheckConstraint(
            "minimum_stock_threshold >= 0",
            name="ck_stock_alerts_minimum_stock_threshold_non_negative",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["warehouse_id"],
            ["warehouses.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_stock_alerts_product_id",
        "stock_alerts",
        ["product_id"],
        unique=False,
    )
    op.create_index(
        "ix_stock_alerts_warehouse_id",
        "stock_alerts",
        ["warehouse_id"],
        unique=False,
    )
    op.create_index(
        "ix_stock_alerts_warehouse_status",
        "stock_alerts",
        ["warehouse_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_stock_alerts_status_triggered_at",
        "stock_alerts",
        ["status", "triggered_at"],
        unique=False,
    )
    op.create_index(
        "uq_stock_alerts_active_product_warehouse",
        "stock_alerts",
        ["product_id", "warehouse_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_stock_alerts_active_product_warehouse",
        table_name="stock_alerts",
    )
    op.drop_index("ix_stock_alerts_status_triggered_at", table_name="stock_alerts")
    op.drop_index("ix_stock_alerts_warehouse_status", table_name="stock_alerts")
    op.drop_index("ix_stock_alerts_warehouse_id", table_name="stock_alerts")
    op.drop_index("ix_stock_alerts_product_id", table_name="stock_alerts")
    op.drop_table("stock_alerts")
