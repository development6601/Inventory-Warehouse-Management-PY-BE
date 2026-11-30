"""module 4/5 inventory + transfer + transaction tables

Revision ID: 20261130_0005
Revises: 20261130_0004
Create Date: 2026-11-30
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261130_0005"
down_revision: Union[str, Sequence[str], None] = "20261130_0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "inventories",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column(
            "current_stock",
            sa.Numeric(14, 3),
            server_default="0",
            nullable=False,
        ),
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
            "current_stock >= 0",
            name="ck_inventories_current_stock_non_negative",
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
        sa.UniqueConstraint(
            "product_id",
            "warehouse_id",
            name="uq_inventories_product_warehouse",
        ),
    )
    op.create_index(
        "ix_inventories_product_id",
        "inventories",
        ["product_id"],
        unique=False,
    )
    op.create_index(
        "ix_inventories_warehouse_id",
        "inventories",
        ["warehouse_id"],
        unique=False,
    )

    op.create_table(
        "stock_transfers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reference_number", sa.String(length=100), nullable=False),
        sa.Column("source_warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("destination_warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("transferred_by_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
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
            "source_warehouse_id <> destination_warehouse_id",
            name="ck_stock_transfers_distinct_warehouses",
        ),
        sa.ForeignKeyConstraint(
            ["destination_warehouse_id"],
            ["warehouses.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["source_warehouse_id"],
            ["warehouses.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["transferred_by_id"],
            ["users.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("reference_number"),
    )
    op.create_index(
        "ix_stock_transfers_source_warehouse_id",
        "stock_transfers",
        ["source_warehouse_id"],
        unique=False,
    )
    op.create_index(
        "ix_stock_transfers_destination_warehouse_id",
        "stock_transfers",
        ["destination_warehouse_id"],
        unique=False,
    )
    op.create_index(
        "ix_stock_transfers_transferred_by_id",
        "stock_transfers",
        ["transferred_by_id"],
        unique=False,
    )

    op.create_table(
        "stock_transfer_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("transfer_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Numeric(14, 3), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "quantity > 0",
            name="ck_stock_transfer_items_quantity_positive",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["transfer_id"],
            ["stock_transfers.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "transfer_id",
            "product_id",
            name="uq_stock_transfer_items_transfer_product",
        ),
    )
    op.create_index(
        "ix_stock_transfer_items_transfer_id",
        "stock_transfer_items",
        ["transfer_id"],
        unique=False,
    )
    op.create_index(
        "ix_stock_transfer_items_product_id",
        "stock_transfer_items",
        ["product_id"],
        unique=False,
    )

    op.create_table(
        "inventory_transactions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("transaction_type", sa.String(length=30), nullable=False),
        sa.Column("quantity_before", sa.Numeric(14, 3), nullable=False),
        sa.Column("quantity_after", sa.Numeric(14, 3), nullable=False),
        sa.Column("quantity_delta", sa.Numeric(14, 3), nullable=False),
        sa.Column("reference_number", sa.String(length=100), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("transfer_id", sa.Uuid(), nullable=True),
        sa.Column("transfer_direction", sa.String(length=20), nullable=True),
        sa.Column("performed_by_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "transaction_type IN ('IN', 'OUT', 'ADJUSTMENT', 'TRANSFER')",
            name="ck_inventory_transactions_type",
        ),
        sa.CheckConstraint(
            "transfer_direction IS NULL OR transfer_direction IN ('OUT', 'IN')",
            name="ck_inventory_transactions_transfer_direction",
        ),
        sa.ForeignKeyConstraint(
            ["performed_by_id"],
            ["users.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["transfer_id"],
            ["stock_transfers.id"],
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
        "ix_inventory_transactions_warehouse_created",
        "inventory_transactions",
        ["warehouse_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_inventory_transactions_product_created",
        "inventory_transactions",
        ["product_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_inventory_transactions_reference_number",
        "inventory_transactions",
        ["reference_number"],
        unique=False,
    )
    op.create_index(
        "ix_inventory_transactions_transfer_id",
        "inventory_transactions",
        ["transfer_id"],
        unique=False,
    )
    op.create_index(
        "ix_inventory_transactions_type_created",
        "inventory_transactions",
        ["transaction_type", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_inventory_transactions_type_created",
        table_name="inventory_transactions",
    )
    op.drop_index(
        "ix_inventory_transactions_transfer_id",
        table_name="inventory_transactions",
    )
    op.drop_index(
        "ix_inventory_transactions_reference_number",
        table_name="inventory_transactions",
    )
    op.drop_index(
        "ix_inventory_transactions_product_created",
        table_name="inventory_transactions",
    )
    op.drop_index(
        "ix_inventory_transactions_warehouse_created",
        table_name="inventory_transactions",
    )
    op.drop_table("inventory_transactions")

    op.drop_index("ix_stock_transfer_items_product_id", table_name="stock_transfer_items")
    op.drop_index("ix_stock_transfer_items_transfer_id", table_name="stock_transfer_items")
    op.drop_table("stock_transfer_items")

    op.drop_index("ix_stock_transfers_transferred_by_id", table_name="stock_transfers")
    op.drop_index(
        "ix_stock_transfers_destination_warehouse_id",
        table_name="stock_transfers",
    )
    op.drop_index("ix_stock_transfers_source_warehouse_id", table_name="stock_transfers")
    op.drop_table("stock_transfers")

    op.drop_index("ix_inventories_warehouse_id", table_name="inventories")
    op.drop_index("ix_inventories_product_id", table_name="inventories")
    op.drop_table("inventories")
